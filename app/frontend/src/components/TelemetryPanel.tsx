import React, { useState } from 'react';
import type { DetectedDefect, FrameInferenceResult } from '../types';

interface TelemetryPanelProps {
  currentResult: FrameInferenceResult | null;
  historyByProduct: Record<string, FrameInferenceResult>;
  selectedDefectId: number | null;
  onSelectDefect: (defect: DetectedDefect) => void;
  onJumpToFrame: (frameIndex: number) => void;
}

export const TelemetryPanel: React.FC<TelemetryPanelProps> = ({
  currentResult,
  historyByProduct,
  selectedDefectId,
  onSelectDefect,
  onJumpToFrame,
}) => {
  const [logFilter, setLogFilter] = useState<'ALL' | 'FAIL' | 'FN'>('ALL');

  const records = Object.values(historyByProduct).sort((a, b) => a.frame_index - b.frame_index);
  const inspected = records.length;
  const passCount = records.filter((r) => r.inspection_result === 'PASS').length;
  const failCount = records.filter((r) => r.inspection_result === 'FAIL').length;
  const defectRate = inspected > 0 ? ((failCount / inspected) * 100).toFixed(1) : null;
  const avgMs =
    inspected > 0
      ? records.reduce((acc, r) => acc + r.processing_time_ms.total_ms, 0) / inspected
      : null;
  const throughputFps = avgMs && avgMs > 0 ? (1000 / avgMs).toFixed(1) : null;

  const gtRecords = records.filter((r) => r.verification.gt_loaded);
  const tp = gtRecords.filter((r) => r.verification.match_status === 'TP').length;
  const fn = gtRecords.filter((r) => r.verification.match_status === 'FN').length;
  const fp = gtRecords.filter((r) => r.verification.match_status === 'FP').length;
  const recallPct = tp + fn > 0 ? ((tp / (tp + fn)) * 100).toFixed(1) : null;

  const filteredLog = records.filter((r) => {
    if (logFilter === 'FAIL') return r.inspection_result === 'FAIL';
    if (logFilter === 'FN') return r.verification.match_status === 'FN';
    return true;
  });

  const resultBadgeClass = !currentResult
    ? 'badge badge-idle'
    : currentResult.inspection_result === 'PASS'
      ? 'badge badge-pass'
      : currentResult.inspection_result === 'FAIL'
        ? 'badge badge-fail'
        : 'badge badge-idle';

  return (
    <div className="telemetry-col">
      <div className="panel-section">
        <div className="section-title">
          <span>Current Unit Inspection</span>
          <span className={resultBadgeClass}>
            {currentResult ? currentResult.inspection_result : 'IDLE'}
          </span>
        </div>
        <div className="kv-grid mono">
          <div className="kv-item">
            <span className="kv-label">Product ID</span>
            <span className="kv-value">{currentResult?.product_id ?? '—'}</span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Confidence</span>
            <span className="kv-value">
              {currentResult && currentResult.inspection_result !== 'TRANSIT'
                ? currentResult.confidence.toFixed(3)
                : '—'}
            </span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Anomaly Score / Threshold</span>
            <span className="kv-value">
              {currentResult && currentResult.inspection_result !== 'TRANSIT'
                ? `${currentResult.anomaly_score.toFixed(4)} / ${currentResult.threshold_tau.toFixed(4)}`
                : '—'}
            </span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Processing Time</span>
            <span className="kv-value">
              {currentResult && currentResult.processing_time_ms.total_ms > 0
                ? `${currentResult.processing_time_ms.total_ms.toFixed(1)} ms`
                : '—'}
            </span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Ground Truth</span>
            <span className="kv-value">
              {currentResult?.verification.gt_loaded
                ? `${currentResult.verification.gt_result} (${currentResult.verification.match_status})`
                : 'N/A'}
            </span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Checkpoint SHA-256</span>
            <span className="kv-value">
              {currentResult?.checkpoint_sha256 ? currentResult.checkpoint_sha256.slice(0, 12) : '—'}
            </span>
          </div>
        </div>
      </div>

      <div className="panel-section">
        <div className="section-title">
          <span>Defect List (Current Unit)</span>
          <span className="mono">{currentResult ? currentResult.defects.length : '—'}</span>
        </div>
        <table className="data-table mono">
          <thead>
            <tr>
              <th>#</th>
              <th>Defect Type</th>
              <th>Defect Location</th>
              <th>Conf</th>
            </tr>
          </thead>
          <tbody>
            {currentResult && currentResult.defects.length > 0 ? (
              currentResult.defects.map((d) => (
                <tr
                  key={d.defect_id}
                  className={`clickable ${selectedDefectId === d.defect_id ? 'selected' : ''}`}
                  onClick={() => onSelectDefect(d)}
                >
                  <td>{d.defect_id}</td>
                  <td>
                    <span className={d.defect_type === 'UNKNOWN_DEFECT' ? 'badge badge-warn' : ''}>
                      {d.defect_type}
                    </span>
                  </td>
                  <td>{d.bbox_xywh.join(',')}</td>
                  <td>{d.confidence.toFixed(2)}</td>
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={4} style={{ color: 'var(--text-muted)' }}>
                  —
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="panel-section">
        <div className="section-title">
          <span>Session Metrics (Measured Only)</span>
        </div>
        <div className="kv-grid mono">
          <div className="kv-item">
            <span className="kv-label">Inspected (Pass / Fail)</span>
            <span className="kv-value">
              {inspected > 0 ? `${inspected} (${passCount} / ${failCount})` : '—'}
            </span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Defect Rate</span>
            <span className="kv-value">{defectRate !== null ? `${defectRate}%` : '—'}</span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Avg Processing Time</span>
            <span className="kv-value">{avgMs !== null ? `${avgMs.toFixed(1)} ms` : '—'}</span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Throughput</span>
            <span className="kv-value">{throughputFps !== null ? `${throughputFps} FPS` : '—'}</span>
          </div>
          <div className="kv-item">
            <span className="kv-label">Recall (GT)</span>
            <span className="kv-value">{recallPct !== null ? `${recallPct}%` : '—'}</span>
          </div>
          <div className="kv-item">
            <span className="kv-label">False Negatives / False Positives</span>
            <span className="kv-value">{gtRecords.length > 0 ? `${fn} / ${fp}` : '—'}</span>
          </div>
        </div>
      </div>

      <div className="panel-section" style={{ flex: 1 }}>
        <div className="section-title">
          <span>Inspection Log</span>
          <div style={{ display: 'flex', gap: 4 }}>
            {(['ALL', 'FAIL', 'FN'] as const).map((f) => (
              <button
                key={f}
                className={`btn ${logFilter === f ? 'btn-active' : ''}`}
                style={{ padding: '2px 6px', fontSize: 11 }}
                onClick={() => setLogFilter(f)}
              >
                {f}
              </button>
            ))}
          </div>
        </div>
        <table className="data-table mono">
          <thead>
            <tr>
              <th>Product ID</th>
              <th>Result</th>
              <th>Defect Type</th>
              <th>GT</th>
            </tr>
          </thead>
          <tbody>
            {filteredLog.length > 0 ? (
              filteredLog.map((r) => (
                <tr
                  key={`${r.product_id}_${r.frame_index}`}
                  className="clickable"
                  onClick={() => onJumpToFrame(r.frame_index)}
                >
                  <td>{r.product_id ?? `F-${r.frame_index}`}</td>
                  <td>
                    <span className={r.inspection_result === 'PASS' ? 'badge badge-pass' : 'badge badge-fail'}>
                      {r.inspection_result}
                    </span>
                  </td>
                  <td>{r.defects.length > 0 ? r.defects[0].defect_type : '—'}</td>
                  <td>{r.verification.match_status ?? 'N/A'}</td>
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={4} style={{ color: 'var(--text-muted)' }}>
                  — No inspection records yet
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
