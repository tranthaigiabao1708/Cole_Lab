"""CLI for NB05 — Single-Pass Locked Test Evaluation, E1/E2 Proof Matrices, and Error Analysis."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.data.audit import load_manifest
from industrial_aoi.data.datasets import VisAOpenSetDataset
from industrial_aoi.evaluation.error_analysis import (
    build_e1_size_sliced_metrics,
    build_e2_known_vs_zeroday_metrics,
    export_error_analysis_panels,
)
from industrial_aoi.evaluation.metrics import (
    compute_image_level_metrics,
    compute_object_map_from_masks,
    compute_pixel_level_metrics,
)
from industrial_aoi.models.factory import load_checkpoint_bundle
from industrial_aoi.training.engine import collect_localization_outputs


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate frozen checkpoint bundle once on Locked Independent Test Set.")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--visa-root", default="datasets/VisA")
    parser.add_argument("--manifest", default="artifacts/manifests/visa_pcb_split_v1.json")
    parser.add_argument("--output-dir", default="artifacts/reports/locked_test_eval")
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, meta = load_checkpoint_bundle(args.run_dir, device=device, verify_sha256=True)
    manifest = load_manifest(args.manifest)
    crop = meta.input_resolution[0]
    resize = int(round(crop * 1.08)) if meta.architecture.startswith("dinomaly") else crop

    ds_test = VisAOpenSetDataset(
        args.visa_root,
        manifest,
        splits=("locked_test_ok", "locked_test_known_ng", "locked_test_zeroday_ng"),
        resize_size=resize,
        crop_size=crop,
    )
    dl_test = DataLoader(ds_test, batch_size=args.batch_size, shuffle=False, num_workers=4, pin_memory=(device.type == "cuda"))
    out = collect_localization_outputs(model, dl_test, device=device, precision=meta.precision)

    cal = meta.calibration
    img_metrics = compute_image_level_metrics(out["labels"], out["scores"], threshold=cal.image_threshold_tau)
    px_metrics = compute_pixel_level_metrics(out["gt_masks"], out["anomaly_maps"], pixel_threshold=cal.pixel_threshold_tau)
    obj_metrics = compute_object_map_from_masks(out["gt_masks"], out["anomaly_maps"], pixel_threshold=cal.pixel_threshold_tau)
    e1_matrix = build_e1_size_sliced_metrics(out["meta"], out["scores"], out["gt_masks"], out["anomaly_maps"], cal.image_threshold_tau)
    e2_matrix = build_e2_known_vs_zeroday_metrics(out["meta"], out["scores"], out["gt_masks"], out["anomaly_maps"], cal.image_threshold_tau)

    out_dir = Path(args.output_dir) / meta.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_imgs = [np.array(Image.open(Path(args.visa_root) / s.image_relpath).convert("RGB")) for s in ds_test.samples]
    err_summary = export_error_analysis_panels(
        out_dir / "error_analysis",
        out["meta"],
        raw_imgs,
        out["gt_masks"],
        out["anomaly_maps"],
        out["scores"],
        cal.image_threshold_tau,
        cal.pixel_threshold_tau,
    )

    report = {
        "checkpoint_meta": meta.model_dump(),
        "locked_test_sample_count": len(ds_test),
        "image_level_metrics": img_metrics,
        "pixel_level_metrics": px_metrics,
        "object_level_metrics": obj_metrics,
        "e1_resolution_size_slice": e1_matrix,
        "e2_known_vs_zeroday": e2_matrix,
        "error_analysis_counts": {
            "false_negatives": err_summary["total_false_negatives"],
            "false_positives": err_summary["total_false_positives"],
        },
    }
    report_path = out_dir / "eval_locked_test.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\n[EVALUATION COMPLETE] Saved to {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
