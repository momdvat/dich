"""TU DONG DICH tat ca cac phan (phan_can_dich\\*.txt) bang 1 AI co API kieu OpenAI:
  - vLLM / SGLang / Ollama / llama.cpp tu chay (vd Qwen3.5-122B tren MI300X)
  - DeepSeek API, Gemini API (cong OpenAI), OpenRouter ...

Chay doc lap (chi can Python 3.8+, khong can cai them gi). Can 3 thu muc/file canh nhau:
    AI_DICH/cong_cu/tu_dong_dich.py
    AI_DICH/SKILL_dich-gta6-viet-hoa/SKILL.md      (luat dich, gui lam system prompt)
    AI_DICH/phan_can_dich/...                       (cac phan do 1_CHIA_NHO.bat tao)
Ket qua: AI_DICH/ket_qua_ai/tu_dong/<goi>/<phan>_ban_dich.tsv  -> chay 2_GHEP_LAI.bat nhu binh thuong.
Tat giua chung -> chay lai lenh cu, phan nao xong roi se bo qua.

Vi du:
  python3 tu_dong_dich.py --url http://127.0.0.1:8000/v1 --model Qwen/Qwen3.5-122B-A10B-FP8 --song-song 128 --tat-suy-nghi
  python tu_dong_dich.py --url https://api.deepseek.com --model deepseek-flash --key sk-... --song-song 32
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

AI_DIR = Path(__file__).resolve().parent.parent

# ---- kiem ma game: giong core/texttable.py ----
_TILDE_RE = re.compile(r"~[^~\s]{1,40}~")
_PRINTF_RE = re.compile(r"%(?:[0-9]+\$)?[-+#0]*[0-9]*(?:\.[0-9]+)?[hlLzjt]*[sdifuxXeEgGcpo%]")
_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_TAB_RE = re.compile(r"^\s*(\d{1,7})\t(.*)$")
_SPACE_RE = re.compile(r"^\s*(\d{1,7})[.:)]?[ \u00a0\u3000]+(.*)$")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")


def tokens(s: str):
    return Counter(_TILDE_RE.findall(s)), Counter(_PRINTF_RE.findall(_TILDE_RE.sub(" ", s)))


def tsv_esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")


def tsv_unesc(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append({"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def parse_line(line: str):
    s = line.replace("\ufeff", "").rstrip("\r\n")
    t = s.strip()
    if not t or t.startswith("#") or t.startswith("```"):
        return None
    if t.startswith("|"):
        parts = [p.strip() for p in t.strip("|").split("|")]
        if len(parts) >= 2 and parts[0].isdigit():
            return int(parts[0]), "|".join(parts[1:]).strip()
        return None
    m = _TAB_RE.match(s) or _SPACE_RE.match(s)
    return (int(m.group(1)), m.group(2).strip()) if m else None


def check(en_esc: str, vi_esc: str):
    """-> ban dich (da escape) neu hop le, None neu sai ma / rong / con chu Trung."""
    vi = tsv_unesc(vi_esc).strip()
    en = tsv_unesc(en_esc)
    if not vi or (_CJK_RE.search(vi) and not _CJK_RE.search(en)):
        return None
    if tokens(en) != tokens(vi):
        return None
    return tsv_esc(vi)


# ---- doc phan ----

def read_part(p: Path):
    """-> list (id, en_escaped, nhom)"""
    items, grp = [], ""
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("# --- nhom"):
            grp = line
            continue
        if line.startswith("#") or "\t" not in line:
            continue
        i, en = line.split("\t", 1)
        if i.isdigit():
            items.append((int(i), en, grp))
    return items


def load_system_prompt(path: Path) -> str:
    s = path.read_text(encoding="utf-8-sig")
    if s.startswith("---"):
        s = s.split("---", 2)[2]
    return s.strip() + (
        "\n\n## Che do API (quan trong)\n"
        "Ban dang chay tu dong qua API. Chi tra ve cac dong `id<TAB>ban dich`, moi dong 1 cau, "
        "KHONG khoi code, KHONG tao file, KHONG giai thich, KHONG suy nghi thanh tieng.")


# ---- goi API ----

class Api:
    def __init__(self, a):
        u = a.url.rstrip("/")
        if not u.endswith("/chat/completions"):
            u += "/chat/completions"
        self.url = u
        self.a = a
        self.lock = threading.Lock()
        self.tok_in = self.tok_out = 0

    def chat(self, system: str, user: str) -> str:
        body = {"model": self.a.model, "temperature": self.a.nhiet_do, "max_tokens": self.a.max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.a.tat_suy_nghi:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        if self.a.extra:
            body.update(json.loads(self.a.extra))
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.a.key:
            headers["Authorization"] = f"Bearer {self.a.key}"
        delay = 5
        for attempt in range(8):
            try:
                req = urllib.request.Request(self.url, data=data, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=self.a.timeout) as r:
                    res = json.loads(r.read().decode("utf-8"))
                u = res.get("usage") or {}
                with self.lock:
                    self.tok_in += u.get("prompt_tokens", 0)
                    self.tok_out += u.get("completion_tokens", 0)
                msg = res["choices"][0]["message"]
                return _THINK_RE.sub("", msg.get("content") or "")
            except urllib.error.HTTPError as e:
                txt = e.read().decode("utf-8", "replace")[:300]
                if e.code in (400, 401, 403, 404):
                    raise RuntimeError(f"HTTP {e.code}: {txt}")
                err = f"HTTP {e.code}: {txt}"
            except Exception as e:  # mang, timeout, JSON hong
                err = str(e)
            if attempt >= 2:
                print(f"    [thu lai {attempt + 1}] {err[:160]}", flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 120)
        raise RuntimeError(f"API loi lien tuc: {err}")


def make_user_msg(name: str, items) -> str:
    out = [f"Phan {name}. Dich {len(items)} dong duoi day. Tra ve dung {len(items)} dong `id<TAB>ban dich`.", ""]
    last = None
    for i, en, grp in items:
        if grp and grp != last:
            out.append(grp)
            last = grp
        out.append(f"{i}\t{en}")
    return "\n".join(out)


def translate_items(api: Api, system: str, name: str, items, rounds: int):
    done = {}
    todo = list(items)
    size = None
    for r in range(rounds + 1):
        if not todo:
            break
        if r > 0:
            size = max(5, (size or len(todo)) // 2)
        step = size or len(todo)
        for k in range(0, len(todo), step):
            batch = todo[k:k + step]
            want = {i: en for i, en, _ in batch}
            text = api.chat(system, make_user_msg(name, batch))
            for line in text.splitlines():
                p = parse_line(line)
                if not p or p[0] not in want or p[0] in done:
                    continue
                ok = check(want[p[0]], p[1])
                if ok is not None:
                    done[p[0]] = ok
        todo = [x for x in todo if x[0] not in done]
    return done, [x[0] for x in todo]


def main() -> None:
    ap = argparse.ArgumentParser(description="Tu dong dich cac phan GTA VI bang API kieu OpenAI")
    ap.add_argument("--url", required=True, help="vd http://127.0.0.1:8000/v1  |  https://api.deepseek.com")
    ap.add_argument("--model", required=True)
    ap.add_argument("--key", default=os.environ.get("API_KEY", ""), help="API key (hoac bien moi truong API_KEY)")
    ap.add_argument("--song-song", type=int, default=32, help="so yeu cau gui cung luc")
    ap.add_argument("--dong-moi-lan", type=int, default=60, help="so dong moi yeu cau (it -> it bo dong)")
    ap.add_argument("--thu-lai", type=int, default=2, help="so vong dich lai dong bi thieu / sai ma")
    ap.add_argument("--thu-muc", default="phan_can_dich", help="phan_can_dich hoac phan_con_thieu")
    ap.add_argument("--chi", default="", help="chi dich phan co ten bat dau bang chuoi nay (vd minigame, story)")
    ap.add_argument("--gioi-han", type=int, default=0, help="chi dich N phan dau (de thu toc do)")
    ap.add_argument("--ra", default="ket_qua_ai/tu_dong")
    ap.add_argument("--skill", default="SKILL_dich-gta6-viet-hoa/SKILL.md")
    ap.add_argument("--tat-suy-nghi", action="store_true", help="tat che do thinking (Qwen3/3.5 tren vLLM/SGLang)")
    ap.add_argument("--nhiet-do", type=float, default=0.3)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--extra", default="", help='JSON them vao body, vd {"top_p":0.8}')
    a = ap.parse_args()

    src = (AI_DIR / a.thu_muc)
    out_root = AI_DIR / a.ra
    system = load_system_prompt(AI_DIR / a.skill)
    parts = sorted(p for p in src.rglob("*.txt") if p.name.startswith(a.chi) or p.stem.split("_", 1)[-1].startswith(a.chi))
    todo = []
    for p in parts:
        out = out_root / p.parent.name / f"{p.stem}_ban_dich.tsv"
        if not out.is_file():
            todo.append((p, out))
    if a.gioi_han:
        todo = todo[:a.gioi_han]
    print(f"{len(parts)} phan, can dich {len(todo)} phan "
          f"| {a.model} @ {a.url} | song song {a.song_song}", flush=True)
    if not todo:
        return

    api = Api(a)
    t0 = time.time()
    stat = {"xong": 0, "dong": 0, "thieu": 0}
    lock = threading.Lock()
    log_path = out_root / "nhat_ky.txt"
    out_root.mkdir(parents=True, exist_ok=True)

    # moi phan lam tuan tu cac lo cua no; nhieu phan chay song song -> du so yeu cau cung luc
    a_lines = a.dong_moi_lan

    def work_split(p, out):
        items = read_part(p)
        done, miss = {}, []
        for k in range(0, len(items), a_lines):
            d, m = translate_items(api, system, p.stem, items[k:k + a_lines], a.thu_lai)
            done.update(d)
            miss += m
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"# {p.stem} | {a.model} | {len(done)}/{len(items)} dong\n")
            for i, _, _ in items:
                if i in done:
                    f.write(f"{i}\t{done[i]}\n")
        os.replace(tmp, out)
        return p.stem, len(items), len(done), miss

    with ThreadPoolExecutor(max_workers=a.song_song) as ex:
        futs = {ex.submit(work_split, p, out): p for p, out in todo}
        for fu in as_completed(futs):
            try:
                name, n, ok, miss = fu.result()
            except Exception as e:
                print(f"  [LOI] {futs[fu].stem}: {e}", flush=True)
                if "HTTP 4" in str(e):
                    print("Sai URL / model / key -> dung lai.", flush=True)
                    ex.shutdown(wait=False, cancel_futures=True)
                    sys.exit(1)
                continue
            with lock:
                stat["xong"] += 1
                stat["dong"] += ok
                stat["thieu"] += len(miss)
                el = time.time() - t0
                rate = stat["xong"] / el
                left = (len(todo) - stat["xong"]) / rate if rate else 0
                tps = api.tok_out / el if el else 0
                print(f"[{stat['xong']}/{len(todo)}] {name}: {ok}/{n} dong | {tps:,.0f} token ra/giay | "
                      f"con ~{left / 60:,.0f} phut", flush=True)
                with open(log_path, "a", encoding="utf-8") as f:
                    if miss:
                        f.write(f"{name}\tthieu {len(miss)}: {' '.join(map(str, miss[:50]))}\n")
    el = time.time() - t0
    print(f"\nXong {stat['xong']} phan, {stat['dong']:,} dong trong {el / 60:,.1f} phut. "
          f"Thieu / sai ma: {stat['thieu']:,} dong (chay 1_CHIA_NHO chon 4 roi dich bu).", flush=True)
    print(f"Token: vao {api.tok_in:,} | ra {api.tok_out:,}", flush=True)
    print(f"Ket qua: {out_root}  -> chep ve may, bo vao AI_DICH\\ket_qua_ai\\ roi chay 2_GHEP_LAI.bat", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nDa dung. Chay lai lenh cu de tiep tuc.")
