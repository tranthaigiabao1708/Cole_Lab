"""CLI for NB01 — 3-Tier Anti-Leakage Dataset Audit and Frozen E1+E2 Split Manifest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.data.audit import audit_and_build_visa_split
from industrial_aoi.utils.config import load_yaml


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit VisA PCBA dataset and freeze anti-leakage E1+E2 split.")
    parser.add_argument("--config", default="configs/base.yaml")
    parser.add_argument("--visa-root", default=None)
    parser.add_argument("--manifest-out", default="artifacts/manifests/visa_pcb_split_v1.json")
    parser.add_argument("--report-out", default="artifacts/reports/data_audit_report.json")
    parser.add_argument("--use-dinov2", action="store_true", help="Enable Tier-3 frozen DINOv2 cosine dedup on GPU.")
    args = parser.parse_args()

    cfg = load_yaml(args.config)
    visa_root = args.visa_root or cfg["paths"]["visa_root"]
    sp = cfg["split_policy"]
    manifest, report = audit_and_build_visa_split(
        visa_root=visa_root,
        output_manifest_path=args.manifest_out,
        output_audit_report_path=args.report_out,
        categories=cfg["sources"]["visa"]["categories"],
        zero_day_keywords=sp["zero_day_defect_keywords"],
        val_ok_per_board=sp["val_ok_per_board"],
        locked_test_ok_per_board=sp["locked_test_ok_per_board"],
        known_ng_ratios=(sp["known_ng_train_ratio"], sp["known_ng_val_ratio"], sp["known_ng_test_ratio"]),
        phash_hamming_threshold=sp["phash_hamming_threshold"],
        embedding_cosine_threshold=sp["embedding_cosine_threshold"],
        seed=cfg["project"]["seed"],
        use_dinov2_embeddings=args.use_dinov2,
    )
    print(json.dumps(report, indent=2))
    print(f"\n[MANIFEST FROZEN] {args.manifest_out} | SHA-256: {manifest.manifest_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
