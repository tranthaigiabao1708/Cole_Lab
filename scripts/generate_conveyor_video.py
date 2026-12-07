"""CLI for NB05 — Synthesize Controlled Conveyor Test Video (100% Locked Held-Out Real Test Images)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.data.audit import load_manifest
from industrial_aoi.utils.config import load_yaml
from industrial_aoi.video.conveyor_generator import generate_controlled_conveyor_video
from industrial_aoi.video.mmviad_ood import save_mmviad_index


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Controlled Conveyor Test Video from Locked Test Set.")
    parser.add_argument("--config", default="configs/experiments/video_conveyor_24units.yaml")
    parser.add_argument("--visa-root", default="datasets/VisA")
    parser.add_argument("--manifest", default="artifacts/manifests/visa_pcb_split_v1.json")
    parser.add_argument("--video-out", default="artifacts/videos/controlled_conveyor_24units.mp4")
    parser.add_argument("--gt-out", default="artifacts/videos/ground_truth_timeline.json")
    parser.add_argument("--mmviad-root", default="datasets/MMVIAD")
    parser.add_argument("--mmviad-out", default="artifacts/videos/mmviad_ood_index.json")
    args = parser.parse_args()

    cfg = load_yaml(args.config)
    manifest = load_manifest(args.manifest)

    # If Closed-Set U-Net++ error analysis already exists from Locked Test eval, prioritize its real Zero-Day FN escapes
    # (still 100% strictly from locked_test_zeroday_ng — zero leakage, zero cherry-picking outside locked test!)
    priority_zd: set[str] | None = None
    err_json = Path("artifacts/reports/locked_test_eval/unetpp_closedset_512/error_analysis/error_analysis_summary.json")
    if err_json.exists():
        import json

        err_data = json.loads(err_json.read_text(encoding="utf-8"))
        priority_zd = {
            x["sample_id"]
            for x in err_data.get("false_negatives", [])
            if x.get("is_zero_day")
        }

    timeline = generate_controlled_conveyor_video(
        visa_root=args.visa_root,
        manifest=manifest,
        output_video_path=args.video_out,
        output_gt_json_path=args.gt_out,
        video_id=cfg["video_id"],
        resolution=tuple(cfg["resolution"]),
        fps=int(cfg["fps"]),
        frames_per_product=int(cfg["frames_per_product"]),
        dwell_start_offset=int(cfg["dwell_start_offset"]),
        trigger_offset=int(cfg["trigger_offset"]),
        dwell_end_offset=int(cfg["dwell_end_offset"]),
        station_roi_size=tuple(cfg["station_roi_size"]),
        composition=cfg["composition"],
        max_rotation_deg=float(cfg["perturbations"]["max_rotation_deg"]),
        max_brightness_delta=float(cfg["perturbations"]["max_brightness_delta"]),
        max_vibration_px=float(cfg["perturbations"]["max_vibration_px"]),
        seed=int(cfg["seed"]),
        priority_zeroday_ids=priority_zd,
    )
    print(f"[CONTROLLED VIDEO CREATED] {args.video_out} ({timeline.total_frames} frames, {len(timeline.products)} products)")
    print(f"[GROUND TRUTH SAVED] {args.gt_out}")

    mm_meta = save_mmviad_index(args.mmviad_root, args.mmviad_out)
    print(f"[MMVIAD OOD INDEX] {args.mmviad_out} ({mm_meta['clips_found']} clips found)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
