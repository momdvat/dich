#!/usr/bin/env bash
# Tu dong dich tren server Linux co GPU lon (vd AMD Instinct MI300X 192 GB, ROCm) bang vLLM.
# Dat file nay trong thu muc AI_DICH (canh cong_cu/, phan_can_dich/, SKILL_dich-gta6-viet-hoa/).
#   bash chay_tren_server.sh --gioi-han 10     # thu 10 phan de do toc do
#   bash chay_tren_server.sh                   # dich het (chay lai = tiep tuc)
#   MODEL=Qwen/Qwen3.5-27B bash chay_tren_server.sh   # doi model
set -e
cd "$(dirname "$0")"
MODEL="${MODEL:-Qwen/Qwen3.5-122B-A10B-FP8}"
PORT="${PORT:-8000}"
SONG_SONG="${SONG_SONG:-128}"

if ! curl -s "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
  if ! command -v vllm >/dev/null 2>&1; then
    echo "[LOI] Chua co vLLM. Kiem tra: python3 -c 'import vllm; print(vllm.__version__)'"
    echo "      Tren GPU AMD can ban vLLM cho ROCm (vd container rocm/vllm cua AMD)."
    exit 1
  fi
  export VLLM_ROCM_USE_AITER=1
  echo "Khoi dong vLLM voi $MODEL (lan dau phai tai model ve, 122B-FP8 ~125 GB) -> xem vllm.log"
  nohup vllm serve "$MODEL" --port "$PORT" --max-model-len 16384 \
        --gpu-memory-utilization 0.92 --max-num-seqs 256 --enable-prefix-caching > vllm.log 2>&1 &
  until curl -s "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; do
    sleep 15; echo "  ...dang nap model ($(tail -c 150 vllm.log | tr '\n' ' '))"
  done
fi
echo "vLLM san sang. Bat dau dich."
python3 cong_cu/tu_dong_dich.py --url "http://127.0.0.1:$PORT/v1" --model "$MODEL" \
        --song-song "$SONG_SONG" --tat-suy-nghi "$@"
echo
echo "Nen ket qua de tai ve:  cd $(pwd) && zip -qr ket_qua_ai.zip ket_qua_ai"
