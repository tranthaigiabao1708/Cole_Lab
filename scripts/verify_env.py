"""CLI for NB00 — Web Lab Pre-Flight Hardware, CUDA/BF16/SDPA, and Disk I/O Gate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.utils.hardware import verify_hardware_environment


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Web Lab Pre-Flight Hardware & I/O Gate (NB00).")
    parser.add_argument("--output", default="artifacts/env/weblab_hardware_profile.json")
    parser.add_argument("--dataset-dir", default="datasets/VisA")
    args = parser.parse_args()

    profile = verify_hardware_environment(output_json=args.output, dataset_dir=args.dataset_dir)
    print(json.dumps(profile.model_dump(), indent=2))
    print(f"\n[PRE-FLIGHT GATE] Selected Profile: {profile.selected_profile} | Status: {profile.gate_status}")
    if profile.gate_status == "ABORT_UNDER_SPEC":
        print("WARNING: Detected GPU has < 14 GB VRAM (under-spec vs target RTX 4000 Pro 20-24 GB).", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
