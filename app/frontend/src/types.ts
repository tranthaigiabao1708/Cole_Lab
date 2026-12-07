export interface HealthStatus {
  status: string;
  device_active: string;
  cuda_available: boolean;
  vram_total_mib: number;
  torch_version: string;
  artifacts_root: string;
}

export interface DatasetSourceMeta {
  name: string;
  url: string;
  license: string;
  citation: string;
  split_manifest_sha256: string;
}

export interface CalibrationConfig {
  calibrated_on_split: string;
  threshold_policy: string;
  image_threshold_tau: number;
  pixel_threshold_tau: number;
  stage2_unknown_reject_tau: number;
  stage2_temperature: number;
}

export interface CheckpointMeta {
  run_id: string;
  architecture: string;
  paradigm: string;
  checkpoint_file: string;
  checkpoint_sha256: string;
  trained_at_utc: string;
  trained_on_device: string;
  vram_total_mib: number;
  precision: string;
  input_resolution: [number, number];
  dataset_source: DatasetSourceMeta;
  calibration: CalibrationConfig;
}

export interface DefectGroundTruth {
  defect_type: string;
  is_zero_day_unseen_class: boolean;
  area_ratio: number;
  size_bucket: string;
  bbox_at_trigger_xywh: [number, number, number, number];
  mask_rle_at_trigger: string;
}

export interface ProductTimelineEntry {
  product_id: string;
  board_family: string;
  source_image_relpath: string;
  source_image_sha256: string;
  entry_frame: number;
  dwell_start_frame: number;
  trigger_frame: number;
  dwell_end_frame: number;
  exit_frame: number;
  gt_result: 'PASS' | 'FAIL';
  scenario_tag: string;
  gt_defects: DefectGroundTruth[];
}

export interface GroundTruthTimeline {
  video_id: string;
  video_category: string;
  source_attribution: string;
  manifest_sha256: string;
  fps: number;
  resolution: [number, number];
  total_frames: number;
  station_roi_xywh: number[];
  products: ProductTimelineEntry[];
}

export interface VideoEntry {
  video_id: string;
  video_category: string;
  source_attribution: string;
  fps: number;
  total_frames: number;
  resolution: [number, number];
  has_ground_truth: boolean;
  timeline: GroundTruthTimeline | null;
}

export interface DetectedDefect {
  defect_id: number;
  defect_type: string;
  bbox_xywh: [number, number, number, number];
  contour_polygon: [number, number][];
  area_px: number;
  area_pct: number;
  confidence: number;
}

export interface FrameInferenceResult {
  frame_index: number;
  product_id: string | null;
  checkpoint_run_id: string;
  checkpoint_sha256: string;
  device_active: string;
  inspection_result: 'PASS' | 'FAIL' | 'TRANSIT';
  anomaly_score: number;
  threshold_tau: number;
  confidence: number;
  processing_time_ms: {
    preprocess_ms: number;
    gpu_forward_ms: number;
    postprocess_ms: number;
    total_ms: number;
  };
  defects: DetectedDefect[];
  verification: {
    gt_loaded: boolean;
    gt_result: 'PASS' | 'FAIL' | null;
    match_status: 'TP' | 'TN' | 'FP' | 'FN' | null;
  };
}

export interface InferFrameResponse {
  result: FrameInferenceResult;
  heatmap_png_b64: string | null;
  checkpoint_meta: CheckpointMeta;
}

export interface CompareFrameResponse {
  left: { result: FrameInferenceResult; checkpoint_meta: CheckpointMeta };
  right: { result: FrameInferenceResult; checkpoint_meta: CheckpointMeta };
}

export interface LayerOptions {
  showContour: boolean;
  showBBox: boolean;
  showHeatmap: boolean;
  heatmapOpacity: number;
  showGroundTruth: boolean;
}
