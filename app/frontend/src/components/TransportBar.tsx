import React from 'react';
import type { ProductTimelineEntry } from '../types';

interface TransportBarProps {
  frameIndex: number;
  totalFrames: number;
  isPlaying: boolean;
  speed: number;
  products: ProductTimelineEntry[];
  canExport: boolean;
  exporting: boolean;
  onTogglePlay: () => void;
  onStep: (delta: number) => void;
  onSeek: (frame: number) => void;
  onSpeedChange: (speed: number) => void;
  onExport: () => void;
  exportLinks: { csv: string; json: string; video: string } | null;
}

export const TransportBar: React.FC<TransportBarProps> = ({
  frameIndex,
  totalFrames,
  isPlaying,
  speed,
  products,
  canExport,
  exporting,
  onTogglePlay,
  onStep,
  onSeek,
  onSpeedChange,
  onExport,
  exportLinks,
}) => {
  const maxFrame = Math.max(0, totalFrames - 1);

  return (
    <div className="transport-bar">
      <div className="timeline-track">
        <input
          type="range"
          min={0}
          max={maxFrame}
          value={Math.min(frameIndex, maxFrame)}
          disabled={totalFrames === 0}
          onChange={(e) => onSeek(Number(e.target.value))}
        />
      </div>

      {products.length > 0 && totalFrames > 0 && (
        <div className="timeline-ticks" title="Product Trigger Frame Markers (Green: GT PASS, Red: GT FAIL)">
          {products.map((p) => {
            const leftPct = (p.trigger_frame / Math.max(1, maxFrame)) * 100;
            const color = p.gt_result === 'FAIL' ? '#dc2626' : '#16a34a';
            return (
              <div
                key={p.product_id}
                className="tick-marker"
                style={{ left: `${leftPct}%`, background: color }}
                title={`${p.product_id} [${p.scenario_tag}] — Frame ${p.trigger_frame}`}
                onClick={() => onSeek(p.trigger_frame)}
              />
            );
          })}
        </div>
      )}

      <div className="transport-row">
        <div className="top-group">
          <button className="btn" disabled={totalFrames === 0} onClick={() => onStep(-1)}>
            -1f
          </button>
          <button className="btn" disabled={totalFrames === 0} onClick={onTogglePlay}>
            {isPlaying ? 'Pause' : 'Play'}
          </button>
          <button className="btn" disabled={totalFrames === 0} onClick={() => onStep(1)}>
            +1f
          </button>
          <select
            className="control-select mono"
            value={speed}
            onChange={(e) => onSpeedChange(Number(e.target.value))}
          >
            <option value={0.25}>0.25x</option>
            <option value={0.5}>0.5x</option>
            <option value={1}>1.0x</option>
          </select>
          <span className="mono" style={{ color: 'var(--text-muted)' }}>
            Frame {totalFrames > 0 ? `${frameIndex} / ${maxFrame}` : '—'}
          </span>
        </div>

        <div className="top-group">
          <button className="btn" disabled={!canExport || exporting} onClick={onExport}>
            {exporting ? 'Exporting...' : 'Run Full Video Export (CSV / JSON / MP4)'}
          </button>
          {exportLinks && (
            <>
              <a className="btn" href={exportLinks.csv} download>
                CSV
              </a>
              <a className="btn" href={exportLinks.json} download>
                JSON
              </a>
              <a className="btn" href={exportLinks.video} download>
                MP4
              </a>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
