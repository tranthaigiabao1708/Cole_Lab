import React from 'react';
import type { CheckpointMeta, CompareFrameResponse, LayerOptions, ProductTimelineEntry } from '../types';
import { InspectionCanvas } from './InspectionCanvas';

interface CompareViewProps {
  checkpoints: CheckpointMeta[];
  leftRunId: string;
  rightRunId: string;
  onSelectLeft: (id: string) => void;
  onSelectRight: (id: string) => void;
  imageUrl: string | null;
  compareData: CompareFrameResponse | null;
  layers: LayerOptions;
  gtProduct: ProductTimelineEntry | null;
}

export const CompareView: React.FC<CompareViewProps> = ({
  checkpoints,
  leftRunId,
  rightRunId,
  onSelectLeft,
  onSelectRight,
  imageUrl,
  compareData,
  layers,
  gtProduct,
}) => {
  const renderPane = (
    title: string,
    selectedId: string,
    onChange: (v: string) => void,
    sideData: { result: CompareFrameResponse['left']['result']; checkpoint_meta: CheckpointMeta } | null
  ) => (
    <div className="compare-pane">
      <div className="layer-toolbar">
        <div className="top-group">
          <span style={{ fontWeight: 700 }}>{title}</span>
          <select className="control-select mono" value={selectedId} onChange={(e) => onChange(e.target.value)}>
            <option value="">Select Checkpoint</option>
            {checkpoints.map((c) => (
              <option key={c.run_id} value={c.run_id}>
                {c.run_id} ({c.input_resolution[0]}px)
              </option>
            ))}
          </select>
        </div>
        {sideData ? (
          <div className="top-group mono">
            <span
              className={
                sideData.result.inspection_result === 'PASS'
                  ? 'badge badge-pass'
                  : sideData.result.inspection_result === 'FAIL'
                    ? 'badge badge-fail'
                    : 'badge badge-idle'
              }
            >
              {sideData.result.inspection_result}
            </span>
            <span>Score: {sideData.result.anomaly_score.toFixed(3)}</span>
            <span>GT: {sideData.result.verification.match_status ?? 'N/A'}</span>
            <span>{sideData.result.processing_time_ms.total_ms.toFixed(1)} ms</span>
          </div>
        ) : (
          <span className="mono" style={{ color: 'var(--text-muted)' }}>
            —
          </span>
        )}
      </div>
      <div className="canvas-stage">
        <InspectionCanvas
          imageUrl={imageUrl}
          result={sideData?.result ?? null}
          heatmapB64={null}
          layers={layers}
          gtProduct={gtProduct}
          selectedDefectId={null}
        />
      </div>
    </div>
  );

  return (
    <div className="compare-grid">
      {renderPane('Left Checkpoint (Baseline / Low-Res / Closed-Set)', leftRunId, onSelectLeft, compareData?.left ?? null)}
      {renderPane('Right Checkpoint (Web Lab High-Res / Open-Set)', rightRunId, onSelectRight, compareData?.right ?? null)}
    </div>
  );
};
