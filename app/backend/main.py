"""FastAPI Industrial AOI Inference & Video Frame Server (Layer 2 Connected to Web Lab Jupyter)."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from industrial_aoi.schemas import CheckpointMeta, FrameInferenceResult, GroundTruthTimeline
from industrial_aoi.video.inference_engine import AOIVideoInferenceEngine


def get_artifacts_root() -> Path:
    return Path(os.environ.get("AOI_ARTIFACTS_DIR", str(REPO_ROOT / "artifacts")))


class _RuntimeRegistry:
    """In-memory cache of loaded real PyTorch engines & video captures (no fake fallback data)."""

    def __init__(self) -> None:
        self.engines: dict[str, AOIVideoInferenceEngine] = {}
        self.frame_cache: dict[tuple[str, str, int, float | None], dict[str, Any]] = {}
        self.timelines: dict[str, GroundTruthTimeline] = {}

    def get_or_load_engine(self, run_id: str, stage2_run_id: str | None = None) -> AOIVideoInferenceEngine:
        key = f"{run_id}::{stage2_run_id or ''}"
        if key not in self.engines:
            ckpt_root = get_artifacts_root() / "checkpoints"
            run_dir = ckpt_root / run_id
            if not (run_dir / "checkpoint_meta.json").exists():
                raise HTTPException(status_code=404, detail=f"Checkpoint run not found: {run_id}")
            s2_dir = (ckpt_root / stage2_run_id) if stage2_run_id else None
            self.engines[key] = AOIVideoInferenceEngine(run_dir, stage2_run_dir=s2_dir, verify_sha256=True)
        return self.engines[key]

    def resolve_video(self, video_id: str) -> tuple[Path, GroundTruthTimeline | None]:
        vid_root = get_artifacts_root() / "videos"
        # Check direct .mp4 inside artifacts/videos/
        direct = vid_root / f"{video_id}.mp4"
        if direct.exists():
            gt = self._load_timeline_if_matches(vid_root, video_id)
            return direct, gt
        # Check MMVIAD OOD index
        mm_idx = vid_root / "mmviad_ood_index.json"
        if mm_idx.exists():
            mm_data = json.loads(mm_idx.read_text(encoding="utf-8"))
            for clip in mm_data.get("clips", []):
                if clip["clip_id"] == video_id and Path(clip["abs_path"]).exists():
                    return Path(clip["abs_path"]), None
        raise HTTPException(status_code=404, detail=f"Video not found: {video_id}")

    def _load_timeline_if_matches(self, vid_root: Path, video_id: str) -> GroundTruthTimeline | None:
        for cand in (vid_root / f"{video_id}_gt.json", vid_root / "ground_truth_timeline.json"):
            if cand.exists():
                tl = GroundTruthTimeline.model_validate_json(cand.read_text(encoding="utf-8"))
                if tl.video_id == video_id or cand.name == "ground_truth_timeline.json":
                    self.timelines[video_id] = tl
                    return tl
        return None


registry = _RuntimeRegistry()

app = FastAPI(
    title="Industrial AOI Inspection Viewer API",
    version="1.0.0",
    description="Real PyTorch AOI checkpoint verification and video frame inspection API.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class InferFrameRequest(BaseModel):
    run_id: str
    stage2_run_id: str | None = None
    video_id: str
    frame_index: int
    threshold_override: float | None = None
    include_heatmap: bool = False


class CompareFrameRequest(BaseModel):
    left_run_id: str
    right_run_id: str
    right_stage2_run_id: str | None = None
    video_id: str
    frame_index: int
    left_threshold_override: float | None = None
    right_threshold_override: float | None = None


class ExportVideoRequest(BaseModel):
    run_id: str
    stage2_run_id: str | None = None
    video_id: str
    threshold_override: float | None = None


def _read_video_frame_rgb(video_path: Path, frame_index: int) -> tuple[np.ndarray, int, float]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise HTTPException(status_code=500, detail=f"Cannot open video file: {video_path}")
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    if frame_index < 0 or frame_index >= total_frames:
        cap.release()
        raise HTTPException(status_code=400, detail=f"frame_index {frame_index} out of range [0, {total_frames - 1}]")
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
    ok, bgr = cap.read()
    cap.release()
    if not ok or bgr is None:
        raise HTTPException(status_code=500, detail=f"Failed reading frame {frame_index}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), total_frames, fps


def _encode_heatmap_png_b64(heatmap: np.ndarray) -> str:
    lo, hi = float(heatmap.min()), float(heatmap.max())
    norm = ((heatmap - lo) / max(1e-6, hi - lo) * 255.0).astype(np.uint8)
    color_bgr = cv2.applyColorMap(norm, cv2.COLORMAP_INFERNO)
    ok, buf = cv2.imencode(".png", color_bgr)
    if not ok:
        return ""
    return base64.b64encode(buf.tobytes()).decode("ascii")


@app.get("/api/health")
def health() -> dict[str, Any]:
    cuda_ok = torch.cuda.is_available()
    return {
        "status": "READY",
        "device_active": torch.cuda.get_device_name(0) if cuda_ok else "CPU",
        "cuda_available": cuda_ok,
        "vram_total_mib": int(torch.cuda.get_device_properties(0).total_memory // (1024 * 1024)) if cuda_ok else 0,
        "torch_version": str(torch.__version__),
        "artifacts_root": str(get_artifacts_root().resolve()),
    }


@app.get("/api/checkpoints")
def list_checkpoints() -> list[dict[str, Any]]:
    ckpt_root = get_artifacts_root() / "checkpoints"
    if not ckpt_root.exists():
        return []
    out = []
    for meta_file in sorted(ckpt_root.glob("*/checkpoint_meta.json")):
        try:
            meta = CheckpointMeta.model_validate_json(meta_file.read_text(encoding="utf-8"))
            out.append(meta.model_dump())
        except Exception:
            continue
    return out


@app.get("/api/videos")
def list_videos() -> list[dict[str, Any]]:
    vid_root = get_artifacts_root() / "videos"
    if not vid_root.exists():
        return []
    videos: list[dict[str, Any]] = []
    for mp4 in sorted(vid_root.glob("*.mp4")):
        cap = cv2.VideoCapture(str(mp4))
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cap.release()
        tl = registry._load_timeline_if_matches(vid_root, mp4.stem)
        videos.append(
            {
                "video_id": mp4.stem,
                "video_category": tl.video_category if tl else "CONTROLLED_CONVEYOR_HELD_OUT_REAL_TEST_IMAGES",
                "source_attribution": tl.source_attribution if tl else "Local Video File (No Ground Truth Loaded)",
                "fps": round(fps, 2),
                "total_frames": total_f,
                "resolution": [w, h],
                "has_ground_truth": tl is not None,
                "timeline": tl.model_dump() if tl else None,
            }
        )

    mm_idx = vid_root / "mmviad_ood_index.json"
    if mm_idx.exists():
        mm = json.loads(mm_idx.read_text(encoding="utf-8"))
        for clip in mm.get("clips", []):
            videos.append(
                {
                    "video_id": clip["clip_id"],
                    "video_category": "OOD_MULTI_VIEW_VIDEO_MMVIAD",
                    "source_attribution": mm.get("source_attribution", "MMVIAD (CC BY 4.0)"),
                    "fps": clip["fps"],
                    "total_frames": clip["total_frames"],
                    "resolution": clip["resolution"],
                    "has_ground_truth": False,
                    "timeline": None,
                }
            )
    return videos


@app.get("/api/video/{video_id}/frame/{frame_index}")
def get_video_frame_jpeg(video_id: str, frame_index: int, quality: int = Query(default=90, ge=50, le=100)) -> Response:
    video_path, _ = registry.resolve_video(video_id)
    rgb, _, _ = _read_video_frame_rgb(video_path, frame_index)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise HTTPException(status_code=500, detail="JPEG encoding failed")
    return Response(content=buf.tobytes(), media_type="image/jpeg")


def _find_product_for_frame(timeline: GroundTruthTimeline | None, frame_index: int):
    if timeline is None:
        return None
    for p in timeline.products:
        if p.dwell_start_frame <= frame_index <= p.dwell_end_frame:
            return p
    return None


@app.post("/api/infer/frame")
def infer_single_frame(req: InferFrameRequest) -> dict[str, Any]:
    engine = registry.get_or_load_engine(req.run_id, req.stage2_run_id)
    video_path, timeline = registry.resolve_video(req.video_id)
    rgb, _, _ = _read_video_frame_rgb(video_path, req.frame_index)
    station_roi = tuple(timeline.station_roi_xywh) if (timeline and len(timeline.station_roi_xywh) == 4) else None
    prod = _find_product_for_frame(timeline, req.frame_index)

    if timeline is not None and prod is None:
        res = FrameInferenceResult(
            frame_index=req.frame_index,
            product_id=None,
            checkpoint_run_id=engine.stage1_meta.run_id,
            checkpoint_sha256=engine.stage1_meta.checkpoint_sha256,
            device_active=engine.active_device_label,
            inspection_result="TRANSIT",
        )
        return {"result": res.model_dump(), "heatmap_png_b64": None, "checkpoint_meta": engine.stage1_meta.model_dump()}

    res, hmap = engine.infer_frame(
        rgb,
        frame_index=req.frame_index,
        station_roi_xywh=station_roi,
        product_entry=prod,
        threshold_override=req.threshold_override,
        return_heatmap=req.include_heatmap,
    )
    return {
        "result": res.model_dump(),
        "heatmap_png_b64": _encode_heatmap_png_b64(hmap) if (req.include_heatmap and hmap is not None) else None,
        "checkpoint_meta": engine.stage1_meta.model_dump(),
    }


@app.post("/api/infer/compare")
def compare_two_checkpoints(req: CompareFrameRequest) -> dict[str, Any]:
    """Side-by-Side Checkpoint Compare View for E1 (224px vs 518px) and E2 (Closed-Set vs Open-Set)."""
    left_eng = registry.get_or_load_engine(req.left_run_id)
    right_eng = registry.get_or_load_engine(req.right_run_id, req.right_stage2_run_id)
    video_path, timeline = registry.resolve_video(req.video_id)
    rgb, _, _ = _read_video_frame_rgb(video_path, req.frame_index)
    station_roi = tuple(timeline.station_roi_xywh) if (timeline and len(timeline.station_roi_xywh) == 4) else None
    prod = _find_product_for_frame(timeline, req.frame_index)

    if timeline is not None and prod is None:
        empty_l = FrameInferenceResult(
            frame_index=req.frame_index, checkpoint_run_id=left_eng.stage1_meta.run_id,
            checkpoint_sha256=left_eng.stage1_meta.checkpoint_sha256, device_active=left_eng.active_device_label,
            inspection_result="TRANSIT",
        )
        empty_r = FrameInferenceResult(
            frame_index=req.frame_index, checkpoint_run_id=right_eng.stage1_meta.run_id,
            checkpoint_sha256=right_eng.stage1_meta.checkpoint_sha256, device_active=right_eng.active_device_label,
            inspection_result="TRANSIT",
        )
        return {
            "left": {"result": empty_l.model_dump(), "checkpoint_meta": left_eng.stage1_meta.model_dump()},
            "right": {"result": empty_r.model_dump(), "checkpoint_meta": right_eng.stage1_meta.model_dump()},
        }

    l_res, _ = left_eng.infer_frame(rgb, req.frame_index, station_roi, prod, req.left_threshold_override)
    r_res, _ = right_eng.infer_frame(rgb, req.frame_index, station_roi, prod, req.right_threshold_override)
    return {
        "left": {"result": l_res.model_dump(), "checkpoint_meta": left_eng.stage1_meta.model_dump()},
        "right": {"result": r_res.model_dump(), "checkpoint_meta": right_eng.stage1_meta.model_dump()},
    }


@app.post("/api/export")
def export_full_video_run(req: ExportVideoRequest) -> dict[str, Any]:
    engine = registry.get_or_load_engine(req.run_id, req.stage2_run_id)
    video_path, timeline = registry.resolve_video(req.video_id)
    export_id = f"{req.video_id}__{req.run_id}"
    export_dir = get_artifacts_root() / "exports" / export_id
    results = engine.run_on_video(video_path, timeline=timeline, threshold_override=req.threshold_override, export_dir=export_dir)
    return {
        "export_id": export_id,
        "frames_processed": len(results),
        "files": {
            "csv": f"api/export/{export_id}/inspection_report.csv",
            "json": f"api/export/{export_id}/inspection_log.json",
            "video": f"api/export/{export_id}/annotated_inspection.mp4",
        },
    }


@app.get("/api/export/{export_id}/{filename}")
def download_export_file(export_id: str, filename: str) -> FileResponse:
    if filename not in {"inspection_report.csv", "inspection_log.json", "annotated_inspection.mp4"}:
        raise HTTPException(status_code=400, detail="Unsupported export filename")
    path = get_artifacts_root() / "exports" / export_id / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Export artifact not found")
    return FileResponse(path, filename=filename)


# Serve pre-built minimalist Industrial AOI Viewer SPA directly from FastAPI (zero Node.js required on Web Lab!)
_STATIC_UI_DIR = Path(__file__).resolve().parent / "static"
if _STATIC_UI_DIR.exists() and (_STATIC_UI_DIR / "index.html").exists():
    app.mount("/", StaticFiles(directory=str(_STATIC_UI_DIR), html=True), name="aoi_viewer_ui")
