"""Unified model factory and SHA-256 verified checkpoint bundle serialization."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import torch
import torch.nn as nn

from industrial_aoi.models.dinomaly import DinomalyModel
from industrial_aoi.models.efficientad import EfficientADModel
from industrial_aoi.models.patchcore import PatchCoreModel
from industrial_aoi.models.stage2_classifier import Stage2ROIClassifier
from industrial_aoi.models.unetpp import UNetPlusPlusModel
from industrial_aoi.schemas import CalibrationConfig, CheckpointMeta, DatasetSourceMeta
from industrial_aoi.utils.reproducibility import sha256_file, utc_now_iso


def build_model(architecture: str, kwargs: dict[str, Any] | None = None) -> nn.Module:
    kw = dict(kwargs or {})
    arch = architecture.lower()
    if arch in {"patchcore", "patchcore_wrn50_2"}:
        return PatchCoreModel(**kw)
    if arch in {"dinomaly", "dinomaly_dinov2_vitb14_unified"}:
        return DinomalyModel(**kw)
    if arch in {"efficientad", "efficientad_m"}:
        return EfficientADModel(**kw)
    if arch in {"unetpp", "unetpp_convnext_small"}:
        return UNetPlusPlusModel(**kw)
    if arch in {"stage2", "convnext_small_multiscale_roi"}:
        return Stage2ROIClassifier(**kw)
    raise ValueError(f"Unsupported architecture: {architecture}")


def save_checkpoint_bundle(
    model: nn.Module,
    run_dir: str | Path,
    run_id: str,
    architecture: str,
    paradigm: str,
    input_resolution: tuple[int, int],
    dataset_source: DatasetSourceMeta,
    calibration: CalibrationConfig,
    precision: str = "bf16",
    filename: str = "best_safety.pt",
    model_kwargs: dict[str, Any] | None = None,
    stage2_checkpoint_run_id: str | None = None,
    extra_metrics: dict[str, Any] | None = None,
) -> tuple[Path, CheckpointMeta]:
    out_dir = Path(run_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = out_dir / filename

    payload = {
        "architecture": architecture,
        "model_kwargs": model_kwargs or {},
        "state_dict": model.state_dict(),
        "input_resolution": list(input_resolution),
    }
    if isinstance(model, Stage2ROIClassifier):
        payload["class_names"] = model.class_names
    torch.save(payload, ckpt_path)
    ckpt_sha = sha256_file(ckpt_path)

    device_str = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
    vram_mib = int(torch.cuda.get_device_properties(0).total_memory // (1024 * 1024)) if torch.cuda.is_available() else 0

    meta = CheckpointMeta(
        run_id=run_id,
        architecture=architecture,
        paradigm=paradigm,  # type: ignore[arg-type]
        checkpoint_file=filename,
        checkpoint_sha256=ckpt_sha,
        trained_at_utc=utc_now_iso(),
        trained_on_device=device_str,
        vram_total_mib=vram_mib,
        precision=precision,
        input_resolution=input_resolution,
        dataset_source=dataset_source,
        calibration=calibration,
        stage2_checkpoint_run_id=stage2_checkpoint_run_id,
        extra_metrics=extra_metrics or {},
    )
    meta_path = out_dir / "checkpoint_meta.json"
    meta_path.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
    return ckpt_path, meta


def load_checkpoint_bundle(
    run_dir: str | Path,
    device: str | torch.device = "cpu",
    verify_sha256: bool = True,
) -> tuple[nn.Module, CheckpointMeta]:
    rdir = Path(run_dir)
    meta = CheckpointMeta.model_validate_json((rdir / "checkpoint_meta.json").read_text(encoding="utf-8"))
    ckpt_path = rdir / meta.checkpoint_file
    if verify_sha256:
        actual_sha = sha256_file(ckpt_path)
        if actual_sha != meta.checkpoint_sha256:
            raise ValueError(
                f"Checkpoint SHA-256 mismatch for {ckpt_path}: expected {meta.checkpoint_sha256}, got {actual_sha}"
            )
    payload = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    kw = dict(payload.get("model_kwargs", {}))
    # Never trigger remote downloads when loading a saved checkpoint
    if "pretrained" in kw or meta.architecture in {
        "patchcore_wrn50_2",
        "dinomaly_dinov2_vitb14_unified",
        "unetpp_convnext_small",
        "convnext_small_multiscale_roi",
    }:
        kw["pretrained"] = False
    # Auto-detect exact saved encoder backend from state_dict keys so checkpoints never break across timm/torchvision
    sd_keys = set(payload["state_dict"].keys())
    if meta.architecture in {"unetpp", "unetpp_convnext_small"}:
        if any(k.startswith("encoder.timm_enc.") for k in sd_keys):
            kw["backend_preference"] = "timm"
        elif "encoder.s0.0.0.weight" in sd_keys:
            kw["backend_preference"] = "torchvision"
        else:
            kw["backend_preference"] = "fallback"
    elif meta.architecture in {"dinomaly", "dinomaly_dinov2_vitb14_unified"}:
        kw["backend_preference"] = "timm" if any(k.startswith("encoder.vit.") for k in sd_keys) else "fallback"
    elif meta.architecture in {"patchcore", "patchcore_wrn50_2"}:
        if any(k.startswith("_timm_enc.") for k in sd_keys):
            kw["backend_preference"] = "timm"
        elif any(k.startswith("stem.") for k in sd_keys):
            kw["backend_preference"] = "torchvision"
        else:
            kw["backend_preference"] = "fallback"
    elif meta.architecture in {"stage2", "convnext_small_multiscale_roi"}:
        if any(k.startswith("net.features.") for k in sd_keys):
            kw["backend_preference"] = "torchvision"
        elif any(k.startswith("net.stem.") for k in sd_keys):
            kw["backend_preference"] = "timm"
        else:
            kw["backend_preference"] = "fallback"

    model = build_model(meta.architecture, kw)
    model.load_state_dict(payload["state_dict"], strict=True)
    model.to(device).eval()
    if isinstance(model, PatchCoreModel):
        model._build_faiss_index()
    return model, meta
