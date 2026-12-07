"""MMVIAD Multi-View OOD Video Stress Test Loader (Transparent CC BY 4.0 Attribution, No Fake Pixel GT)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv"}


def discover_mmviad_clips(mmviad_root: str | Path = "datasets/MMVIAD", max_clips: int = 12) -> dict[str, Any]:
    """Scan local MMVIAD checkout for available 2-second multi-view industrial OOD clips."""
    root = Path(mmviad_root)
    clips: list[dict[str, Any]] = []
    if root.exists():
        for vp in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS)[:max_clips]:
            cap = cv2.VideoCapture(str(vp))
            fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            cap.release()
            clips.append(
                {
                    "clip_id": vp.stem,
                    "relpath": vp.relative_to(root).as_posix(),
                    "abs_path": str(vp.resolve()),
                    "fps": round(float(fps), 2),
                    "total_frames": n_frames,
                    "resolution": [w, h],
                }
            )
    return {
        "video_category": "OOD_MULTI_VIEW_VIDEO_MMVIAD",
        "source_attribution": "MMVIAD (Zhao et al., arXiv:2605.10833, CC BY 4.0) — Simulated 3D Multi-View 120-deg Industrial Clips",
        "official_repo": "https://github.com/Georgekeepmoving/MMVIAD",
        "ground_truth_scope": "clip_level_and_temporal_only_no_pixel_mask",
        "clips_found": len(clips),
        "clips": clips,
    }


def save_mmviad_index(mmviad_root: str | Path, output_json: str | Path) -> dict[str, Any]:
    meta = discover_mmviad_clips(mmviad_root)
    out = Path(output_json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta
