"""CLI for downloading VisA PCBA (CC BY 4.0) and cloning MMVIAD OOD metadata (CC BY 4.0)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.data.download import download_visa_pcba, fetch_mmviad_repo


def main() -> int:
    parser = argparse.ArgumentParser(description="Download official VisA PCBA dataset and MMVIAD metadata.")
    parser.add_argument("--visa-dir", default="datasets/VisA")
    parser.add_argument("--mmviad-dir", default="datasets/MMVIAD")
    parser.add_argument("--extract-all-visa", action="store_true")
    parser.add_argument("--skip-visa", action="store_true")
    parser.add_argument("--fetch-mmviad", action="store_true")
    args = parser.parse_args()

    summary = {}
    if not args.skip_visa:
        summary["visa"] = download_visa_pcba(dest_dir=args.visa_dir, extract_all=args.extract_all_visa)
    if args.fetch_mmviad:
        summary["mmviad"] = fetch_mmviad_repo(dest_dir=args.mmviad_dir)

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
