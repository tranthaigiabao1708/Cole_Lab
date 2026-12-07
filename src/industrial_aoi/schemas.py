"""Strict Pydantic v2 data contracts shared across Training, Evaluation, Video, and AOI Viewer."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class DatasetSourceMeta(BaseModel):
    name: str
    url: str
    license: str
    citation: str = ""
    split_manifest_sha256: str = ""


class CalibrationConfig(BaseModel):
    calibrated_on_split: str = "validation_only"
    threshold_policy: str = "val_recall_ge_98pct_cost_20_to_1"
    image_threshold_tau: float = 0.5
    pixel_threshold_tau: float = 0.5
    stage2_unknown_reject_tau: float = 0.55
    stage2_temperature: float = 1.0
    score_norm_min: float = 0.0
    score_norm_max: float = 1.0


class CheckpointMeta(BaseModel):
    run_id: str
    architecture: str
    paradigm: Literal[
        "open_set_anomaly_localization",
        "closed_set_supervised_segmentation",
        "closed_set_supervised_detection",
        "calibrated_roi_defect_classifier",
    ]
    checkpoint_file: str
    checkpoint_sha256: str
    trained_at_utc: str
    trained_on_device: str
    vram_total_mib: int = 0
    precision: str = "bf16"
    input_resolution: tuple[int, int]
    dataset_source: DatasetSourceMeta
    calibration: CalibrationConfig = Field(default_factory=CalibrationConfig)
    stage2_checkpoint_run_id: str | None = None
    extra_metrics: dict[str, Any] = Field(default_factory=dict)


class DefectGroundTruth(BaseModel):
    defect_type: str
    is_zero_day_unseen_class: bool = False
    area_ratio: float = 0.0
    size_bucket: Literal["MICRO", "SMALL", "MEDIUM", "LARGE"] = "MEDIUM"
    bbox_at_trigger_xywh: list[int] = Field(default_factory=list)
    mask_rle_at_trigger: str = ""


class ProductTimelineEntry(BaseModel):
    product_id: str
    board_family: str
    source_image_relpath: str
    source_image_sha256: str
    entry_frame: int
    dwell_start_frame: int
    trigger_frame: int
    dwell_end_frame: int
    exit_frame: int
    gt_result: Literal["PASS", "FAIL"]
    scenario_tag: Literal[
        "CLEAN_OK",
        "HARD_OK",
        "MACRO_KNOWN_NG",
        "E1_MICRO_KNOWN",
        "E2_ZERO_DAY_NG",
    ]
    gt_defects: list[DefectGroundTruth] = Field(default_factory=list)


class GroundTruthTimeline(BaseModel):
    video_id: str
    video_category: Literal[
        "CONTROLLED_CONVEYOR_HELD_OUT_REAL_TEST_IMAGES",
        "OOD_MULTI_VIEW_VIDEO_MMVIAD",
    ]
    source_attribution: str
    manifest_sha256: str
    fps: int
    resolution: tuple[int, int]
    total_frames: int
    station_roi_xywh: list[int] = Field(default_factory=list)
    products: list[ProductTimelineEntry] = Field(default_factory=list)


class DetectedDefect(BaseModel):
    defect_id: int
    defect_type: str
    bbox_xywh: list[int]
    contour_polygon: list[list[int]] = Field(default_factory=list)
    area_px: int = 0
    area_pct: float = 0.0
    confidence: float = 0.0


class ProcessingTimeBreakdown(BaseModel):
    preprocess_ms: float = 0.0
    gpu_forward_ms: float = 0.0
    postprocess_ms: float = 0.0
    total_ms: float = 0.0


class VerificationMatch(BaseModel):
    gt_loaded: bool = False
    gt_result: Literal["PASS", "FAIL"] | None = None
    match_status: Literal["TP", "TN", "FP", "FN"] | None = None


class FrameInferenceResult(BaseModel):
    frame_index: int
    product_id: str | None = None
    checkpoint_run_id: str
    checkpoint_sha256: str = ""
    device_active: str
    inspection_result: Literal["PASS", "FAIL", "TRANSIT"]
    anomaly_score: float = 0.0
    threshold_tau: float = 0.5
    confidence: float = 0.0
    processing_time_ms: ProcessingTimeBreakdown = Field(default_factory=ProcessingTimeBreakdown)
    defects: list[DetectedDefect] = Field(default_factory=list)
    verification: VerificationMatch = Field(default_factory=VerificationMatch)


class SplitSampleRecord(BaseModel):
    sample_id: str
    board_family: str
    image_relpath: str
    mask_relpath: str | None = None
    label: Literal["OK", "NG"]
    defect_type: str = "normal"
    is_zero_day_class: bool = False
    split: Literal[
        "train_ok",
        "train_known_ng",
        "val_ok",
        "val_known_ng",
        "locked_test_ok",
        "locked_test_known_ng",
        "locked_test_zeroday_ng",
    ]
    image_sha256: str
    phash_hex: str
    leakage_group_id: str
    width: int
    height: int
    mean_luminance: float = 0.0
    defect_area_ratio: float = 0.0
    size_bucket: Literal["NONE", "MICRO", "SMALL", "MEDIUM", "LARGE"] = "NONE"


class SplitManifest(BaseModel):
    manifest_version: str = "v1"
    created_at_utc: str
    seed: int = 42
    dataset_source: DatasetSourceMeta
    zero_day_defect_keywords: dict[str, list[str]]
    counts: dict[str, int]
    leakage_check_passed: bool
    manifest_sha256: str = ""
    samples: list[SplitSampleRecord]


class HardwareProfile(BaseModel):
    verified_at_utc: str
    hostname: str
    platform_str: str
    python_version: str
    torch_version: str
    torch_cuda_version: str | None = None
    cuda_available: bool
    gpu_name: str
    vram_total_mib: int
    vram_free_mib: int
    driver_version: str
    compute_capability: str
    power_limit_w: str
    bf16_supported: bool
    sdpa_sanity_passed: bool
    cpu_model: str
    cpu_physical_cores: int
    cpu_logical_cores: int
    ram_total_gib: float
    selected_profile: str
    gate_status: Literal["PASS", "WARN_FALLBACK", "ABORT_UNDER_SPEC", "CPU_ONLY"]
    disk_io_summary: dict[str, Any] = Field(default_factory=dict)
