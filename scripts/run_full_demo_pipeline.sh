#!/usr/bin/env bash
# Fast Turnkey Web Lab Demo Pipeline (~13-15 min end-to-end on NVIDIA RTX PRO 4000 Blackwell 24 GB)
# Never triggers Cole Lab's 20-min GPU-idle watchdog (vectorized AUPRO + GPU steps interleaved).
set -euo pipefail

export HF_HUB_OFFLINE=0
export TRANSFORMERS_OFFLINE=0

echo "=== [1/7] Setup Web Lab Overlay Environment ==="
bash scripts/setup_weblab.sh
# shellcheck disable=SC1091
source "${HOME}/aoi_venv/bin/activate"
python -m pip install -q imageio-ffmpeg || true

echo "=== [2/7] Download VisA PCBA & Audit Anti-Leakage Split ==="
if [ ! -d "datasets/VisA/pcb1" ]; then
  python scripts/download_datasets.py --fetch-mmviad
fi
if [ ! -f "artifacts/manifests/visa_pcb_split_v1.json" ]; then
  python scripts/audit_dataset.py
fi

echo "=== [3/7] Train Models on RTX PRO 4000 Blackwell (Skip if already trained) ==="
if [ ! -f "artifacts/checkpoints/patchcore_512_unified/checkpoint_meta.json" ]; then
  python scripts/train.py --arch patchcore --run-id patchcore_512_unified --crop 512 --batch-size 16 --num-workers 6
fi
if [ ! -f "artifacts/checkpoints/dinomaly_L1_224/checkpoint_meta.json" ]; then
  python scripts/train.py --arch dinomaly --run-id dinomaly_L1_224 --resize 256 --crop 224 --batch-size 32 --grad-accum 1 --iters 1500 --eval-every 500 --precision bf16 --num-workers 6
fi
if [ ! -f "artifacts/checkpoints/dinomaly_L3_518/checkpoint_meta.json" ]; then
  python scripts/train.py --arch dinomaly --run-id dinomaly_L3_518 --resize 560 --crop 518 --batch-size 16 --grad-accum 1 --iters 1500 --eval-every 500 --precision bf16 --num-workers 6
fi
if [ ! -f "artifacts/checkpoints/stage2_roi_convnext_s/checkpoint_meta.json" ]; then
  python scripts/train.py --arch stage2 --run-id stage2_roi_convnext_s --batch-size 32 --epochs 12 --precision bf16 --num-workers 4
fi
if [ ! -f "artifacts/checkpoints/unetpp_closedset_512/checkpoint_meta.json" ]; then
  # Converges to ~0.999+ Val AUROC within 3-6 epochs on VisA Known NG
  python scripts/train.py --arch unetpp --run-id unetpp_closedset_512 --crop 512 --batch-size 16 --grad-accum 1 --epochs 6 --precision bf16 --num-workers 6
fi

echo "=== [4/7] Single-Pass Locked Test Evaluation (Vectorized AUPRO < 30s total) ==="
for RUN in patchcore_512_unified dinomaly_L1_224 dinomaly_L3_518 unetpp_closedset_512; do
  if [ ! -f "artifacts/reports/locked_test_eval/${RUN}/eval_locked_test.json" ]; then
    python scripts/evaluate_locked_test.py --run-dir "artifacts/checkpoints/${RUN}"
  fi
done

echo "=== [5/7] Run Fair Hardware Benchmarks (RTX PRO 4000 GPU + Quick Fair CPU Reference) ==="
if [ ! -f "artifacts/reports/benchmark_tier3_weblab_gpu.json" ]; then
  python scripts/run_benchmarks.py --device cuda --tier-label weblab_rtx_pro_4000_blackwell --warmup 10 --steps 20 --probe-oom --output artifacts/reports/benchmark_tier3_weblab_gpu.json
fi
if [ ! -f "artifacts/reports/benchmark_tier1_cpu.json" ]; then
  python scripts/run_benchmarks.py --device cpu --tier-label tier1_cpu_only --warmup 1 --steps 2 --output artifacts/reports/benchmark_tier1_cpu.json
fi

echo "=== [6/7] Generate Controlled Conveyor Input Video (24 Unseen Boards) ==="
if [ ! -f "artifacts/videos/controlled_conveyor_24units.mp4" ]; then
  python scripts/generate_conveyor_video.py
fi

echo "=== [7/7] Build Promo-Ready Media Kit (3 H.264 1080p MP4 Clips + 3 Charts + ZIP) ==="
python scripts/build_demo_media_kit.py

echo ""
echo "=== ALL DEMO CLIPS & CHARTS READY! ==="
ls -lh artifacts/media_kit/ artifacts/demo_media_kit.zip
echo "Open notebooks/NB06_demo_showcase.ipynb in JupyterLab to play all 3 clips and view all 3 charts!"
