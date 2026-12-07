"""CLI for NB04 — Fair 3-Tier Hardware Benchmark (CPU-only vs Consumer GPU vs Web Lab RTX 4000 Pro)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "0"
os.environ["TRANSFORMERS_OFFLINE"] = "0"

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.benchmark.runner import (
    benchmark_inference_latency,
    benchmark_training_step,
    find_max_batch_size_before_oom,
    save_benchmark_report,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run fair hardware benchmarks on active host (CPU or GPU).")
    parser.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--tier-label", default="weblab_rtx_4000_pro")
    parser.add_argument("--output", default="artifacts/reports/benchmark_host.json")
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--probe-oom", action="store_true")
    parser.add_argument("--no-pretrained", action="store_true")
    args = parser.parse_args()

    dev_str = ("cuda" if torch.cuda.is_available() else "cpu") if args.device == "auto" else args.device
    device = torch.device(dev_str)
    kw = {"pretrained": not args.no_pretrained}

    report: dict[str, object] = {"tier_label": args.tier_label, "training": [], "inference": [], "oom_probes": []}
    precisions = ["fp32"] if device.type == "cpu" else ["fp32", "bf16"]
    resolutions = [224, 518] if device.type == "cpu" else [224, 392, 518, 784]

    for res in resolutions:
        for prec in precisions:
            if device.type == "cuda" and res in {224, 392, 784} and prec == "fp32":
                continue  # Compare FP32 vs BF16 cleanly at primary 518px resolution
            bs = 8 if (device.type == "cpu" or res >= 784) else 16
            try:
                tr = benchmark_training_step(
                    "dinomaly_dinov2_vitb14_unified",
                    resolution=res,
                    batch_size=bs,
                    device=device,
                    precision=prec,
                    warmup_steps=args.warmup,
                    measured_steps=args.steps,
                    model_kwargs=kw,
                )
                report["training"].append(tr)  # type: ignore[union-attr]
            except torch.cuda.OutOfMemoryError:
                report["training"].append(  # type: ignore[union-attr]
                    {"architecture": "dinomaly_dinov2_vitb14_unified", "resolution": res, "precision": prec, "batch_size": bs, "status": "CUDA_OOM"}
                )

    for prec in (["fp32"] if device.type == "cpu" else ["bf16"]):
        inf = benchmark_inference_latency(
            "dinomaly_dinov2_vitb14_unified",
            resolution=518,
            device=device,
            precision=prec,
            batch_sizes=(1, 8),
            warmup_iters=args.warmup,
            measured_iters=args.steps,
            model_kwargs=kw,
        )
        report["inference"].extend(inf)  # type: ignore[union-attr]

    if args.probe_oom and device.type == "cuda":
        for res in (518, 784):
            report["oom_probes"].append(  # type: ignore[union-attr]
                find_max_batch_size_before_oom("dinomaly_dinov2_vitb14_unified", res, device, precision="bf16", model_kwargs=kw)
            )

    out_path = save_benchmark_report(report, args.output)
    print(f"[BENCHMARK SAVED] {out_path}")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
