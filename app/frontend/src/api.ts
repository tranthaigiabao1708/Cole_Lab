import type {
  CheckpointMeta,
  CompareFrameResponse,
  HealthStatus,
  InferFrameResponse,
  VideoEntry,
} from './types';

// Use relative URLs (no leading slash) so UI works on both localhost:8000/ and Jupyter Server Proxy /proxy/8000/
export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch('api/health');
  if (!res.ok) throw new Error(`Health check failed: ${res.status}`);
  return res.json();
}

export async function fetchCheckpoints(): Promise<CheckpointMeta[]> {
  const res = await fetch('api/checkpoints');
  if (!res.ok) throw new Error(`Failed loading checkpoints: ${res.status}`);
  return res.json();
}

export async function fetchVideos(): Promise<VideoEntry[]> {
  const res = await fetch('api/videos');
  if (!res.ok) throw new Error(`Failed loading videos: ${res.status}`);
  return res.json();
}

export function frameImageUrl(videoId: string, frameIndex: number): string {
  return `api/video/${encodeURIComponent(videoId)}/frame/${frameIndex}`;
}

export async function inferFrame(payload: {
  run_id: string;
  stage2_run_id?: string | null;
  video_id: string;
  frame_index: number;
  threshold_override?: number | null;
  include_heatmap?: boolean;
}): Promise<InferFrameResponse> {
  const res = await fetch('api/infer/frame', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`Inference failed: ${res.status}`);
  return res.json();
}

export async function compareFrame(payload: {
  left_run_id: string;
  right_run_id: string;
  right_stage2_run_id?: string | null;
  video_id: string;
  frame_index: number;
}): Promise<CompareFrameResponse> {
  const res = await fetch('api/infer/compare', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`Compare failed: ${res.status}`);
  return res.json();
}

export async function exportVideoReport(payload: {
  run_id: string;
  stage2_run_id?: string | null;
  video_id: string;
  threshold_override?: number | null;
}): Promise<{ export_id: string; frames_processed: number; files: { csv: string; json: string; video: string } }> {
  const res = await fetch('api/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`Export failed: ${res.status}`);
  return res.json();
}
