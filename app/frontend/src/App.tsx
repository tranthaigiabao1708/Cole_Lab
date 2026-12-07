import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  compareFrame,
  exportVideoReport,
  fetchCheckpoints,
  fetchHealth,
  fetchVideos,
  frameImageUrl,
  inferFrame,
} from './api';
import { CompareView } from './components/CompareView';
import { InspectionCanvas } from './components/InspectionCanvas';
import { RoiMagnifier } from './components/RoiMagnifier';
import { TelemetryPanel } from './components/TelemetryPanel';
import { TransportBar } from './components/TransportBar';
import type {
  CheckpointMeta,
  CompareFrameResponse,
  DetectedDefect,
  FrameInferenceResult,
  HealthStatus,
  LayerOptions,
  VideoEntry,
} from './types';

export const App: React.FC = () => {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [checkpoints, setCheckpoints] = useState<CheckpointMeta[]>([]);
  const [videos, setVideos] = useState<VideoEntry[]>([]);
  const [mode, setMode] = useState<'INSPECT' | 'COMPARE'>('INSPECT');

  const [selectedRunId, setSelectedRunId] = useState<string>('');
  const [selectedStage2Id, setSelectedStage2Id] = useState<string>('');
  const [leftCompareId, setLeftCompareId] = useState<string>('');
  const [rightCompareId, setRightCompareId] = useState<string>('');
  const [selectedVideoId, setSelectedVideoId] = useState<string>('');
  const [thresholdInput, setThresholdInput] = useState<string>('');

  const [frameIndex, setFrameIndex] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [speed, setSpeed] = useState<number>(1);
  const [currentResult, setCurrentResult] = useState<FrameInferenceResult | null>(null);
  const [heatmapB64, setHeatmapB64] = useState<string | null>(null);
  const [compareData, setCompareData] = useState<CompareFrameResponse | null>(null);
  const [historyByProduct, setHistoryByProduct] = useState<Record<string, FrameInferenceResult>>({});
  const [selectedDefect, setSelectedDefect] = useState<DetectedDefect | null>(null);
  const [loadedImage, setLoadedImage] = useState<HTMLImageElement | null>(null);
  const [exporting, setExporting] = useState<boolean>(false);
  const [exportLinks, setExportLinks] = useState<{ csv: string; json: string; video: string } | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [layers, setLayers] = useState<LayerOptions>({
    showContour: true,
    showBBox: true,
    showHeatmap: false,
    heatmapOpacity: 0.3,
    showGroundTruth: false,
  });

  const busyRef = useRef<boolean>(false);

  useEffect(() => {
    Promise.all([fetchHealth(), fetchCheckpoints(), fetchVideos()])
      .then(([h, ckpts, vids]) => {
        setHealth(h);
        setCheckpoints(ckpts);
        setVideos(vids);
      })
      .catch((err) => setErrorMsg(String(err)));
  }, []);

  const stage1Checkpoints = useMemo(
    () => checkpoints.filter((c) => c.paradigm !== 'calibrated_roi_defect_classifier'),
    [checkpoints]
  );
  const stage2Checkpoints = useMemo(
    () => checkpoints.filter((c) => c.paradigm === 'calibrated_roi_defect_classifier'),
    [checkpoints]
  );
  const activeVideo = useMemo(
    () => videos.find((v) => v.video_id === selectedVideoId) ?? null,
    [videos, selectedVideoId]
  );
  const activeCheckpoint = useMemo(
    () => checkpoints.find((c) => c.run_id === selectedRunId) ?? null,
    [checkpoints, selectedRunId]
  );

  const activeGtProduct = useMemo(() => {
    if (!activeVideo?.timeline) return null;
    return (
      activeVideo.timeline.products.find(
        (p) => frameIndex >= p.dwell_start_frame && frameIndex <= p.dwell_end_frame
      ) ?? null
    );
  }, [activeVideo, frameIndex]);

  // Execute real inference whenever frame, video, or checkpoint changes
  useEffect(() => {
    if (!selectedVideoId) return;
    if (mode === 'INSPECT' && !selectedRunId) return;
    if (mode === 'COMPARE' && (!leftCompareId || !rightCompareId)) return;

    let cancelled = false;
    busyRef.current = true;
    setErrorMsg(null);

    const parsedTau = thresholdInput.trim() !== '' && !Number.isNaN(Number(thresholdInput)) ? Number(thresholdInput) : null;

    const run = async () => {
      try {
        if (mode === 'INSPECT') {
          const resp = await inferFrame({
            run_id: selectedRunId,
            stage2_run_id: selectedStage2Id || null,
            video_id: selectedVideoId,
            frame_index: frameIndex,
            threshold_override: parsedTau,
            include_heatmap: layers.showHeatmap,
          });
          if (cancelled) return;
          setCurrentResult(resp.result);
          setHeatmapB64(resp.heatmap_png_b64);
          setSelectedDefect(resp.result.defects[0] ?? null);
          if (resp.result.inspection_result !== 'TRANSIT') {
            const key = resp.result.product_id ?? `F-${resp.result.frame_index}`;
            setHistoryByProduct((prev) => ({ ...prev, [key]: resp.result }));
          }
        } else {
          const resp = await compareFrame({
            left_run_id: leftCompareId,
            right_run_id: rightCompareId,
            right_stage2_run_id: selectedStage2Id || null,
            video_id: selectedVideoId,
            frame_index: frameIndex,
          });
          if (cancelled) return;
          setCompareData(resp);
        }
      } catch (err) {
        if (!cancelled) setErrorMsg(String(err));
      } finally {
        busyRef.current = false;
      }
    };
    run();
    return () => {
      cancelled = true;
    };
  }, [
    mode,
    selectedRunId,
    selectedStage2Id,
    leftCompareId,
    rightCompareId,
    selectedVideoId,
    frameIndex,
    thresholdInput,
    layers.showHeatmap,
  ]);

  // Playback loop advancing frames cleanly without overlapping requests
  useEffect(() => {
    if (!isPlaying || !activeVideo) return;
    const intervalMs = Math.max(33, Math.round((1000 / (activeVideo.fps || 30)) / speed));
    const timer = window.setInterval(() => {
      if (busyRef.current) return;
      setFrameIndex((prev) => {
        if (prev + 1 >= activeVideo.total_frames) {
          setIsPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [isPlaying, activeVideo, speed]);

  const handleSelectVideo = (vidId: string) => {
    setSelectedVideoId(vidId);
    setFrameIndex(0);
    setIsPlaying(false);
    setHistoryByProduct({});
    setCurrentResult(null);
    setCompareData(null);
    setExportLinks(null);
  };

  const handleSelectCheckpoint = (runId: string) => {
    setSelectedRunId(runId);
    const meta = checkpoints.find((c) => c.run_id === runId);
    setThresholdInput(meta ? String(meta.calibration.image_threshold_tau) : '');
    setHistoryByProduct({});
    setCurrentResult(null);
    setExportLinks(null);
  };

  const handleExport = async () => {
    if (!selectedRunId || !selectedVideoId) return;
    setExporting(true);
    setErrorMsg(null);
    try {
      const parsedTau = thresholdInput.trim() !== '' && !Number.isNaN(Number(thresholdInput)) ? Number(thresholdInput) : null;
      const resp = await exportVideoReport({
        run_id: selectedRunId,
        stage2_run_id: selectedStage2Id || null,
        video_id: selectedVideoId,
        threshold_override: parsedTau,
      });
      setExportLinks(resp.files);
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setExporting(false);
    }
  };

  const imgUrl = selectedVideoId ? frameImageUrl(selectedVideoId, frameIndex) : null;

  return (
    <div className="app-shell">
      <header className="top-bar">
        <div className="top-group">
          <span className="station-tag mono">AOI-PCBA-01</span>
          <button
            className={`btn ${mode === 'INSPECT' ? 'btn-active' : ''}`}
            onClick={() => setMode('INSPECT')}
          >
            Primary Inspection
          </button>
          <button
            className={`btn ${mode === 'COMPARE' ? 'btn-active' : ''}`}
            onClick={() => setMode('COMPARE')}
          >
            Checkpoint Compare (E1/E2)
          </button>

          <select
            className="control-select mono"
            value={selectedVideoId}
            onChange={(e) => handleSelectVideo(e.target.value)}
          >
            <option value="">Load Test Video...</option>
            {videos.map((v) => (
              <option key={v.video_id} value={v.video_id}>
                {v.video_id} [{v.has_ground_truth ? 'GT' : 'OOD'}]
              </option>
            ))}
          </select>

          {mode === 'INSPECT' && (
            <>
              <select
                className="control-select mono"
                value={selectedRunId}
                onChange={(e) => handleSelectCheckpoint(e.target.value)}
              >
                <option value="">Load Checkpoint...</option>
                {stage1Checkpoints.map((c) => (
                  <option key={c.run_id} value={c.run_id}>
                    {c.run_id} ({c.input_resolution[0]}px)
                  </option>
                ))}
              </select>

              <select
                className="control-select mono"
                value={selectedStage2Id}
                onChange={(e) => setSelectedStage2Id(e.target.value)}
              >
                <option value="">Stage-2 Classifier: None</option>
                {stage2Checkpoints.map((c) => (
                  <option key={c.run_id} value={c.run_id}>
                    Stage-2: {c.run_id}
                  </option>
                ))}
              </select>

              <label className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                Threshold:
                <input
                  className="control-input mono"
                  style={{ width: 72, marginLeft: 4 }}
                  value={thresholdInput}
                  placeholder="auto"
                  onChange={(e) => setThresholdInput(e.target.value)}
                />
              </label>
            </>
          )}
        </div>

        <div className="top-group mono">
          <span style={{ color: 'var(--text-muted)', fontSize: 11 }}>
            Device: <strong style={{ color: 'var(--text-primary)' }}>{health?.device_active ?? '—'}</strong>
          </span>
          <span className={isPlaying ? 'badge badge-pass' : 'badge badge-idle'}>
            {isPlaying ? 'RUNNING' : selectedVideoId && (selectedRunId || leftCompareId) ? 'PAUSED' : 'IDLE'}
          </span>
        </div>
      </header>

      {errorMsg && (
        <div style={{ background: '#450a0a', color: '#fecaca', padding: '4px 14px', fontSize: 12 }} className="mono">
          {errorMsg}
        </div>
      )}

      {mode === 'INSPECT' ? (
        <main className="main-grid">
          <section className="viewport-col">
            <div className="layer-toolbar">
              <div className="layer-toggles">
                <label>
                  <input
                    type="checkbox"
                    checked={layers.showContour}
                    onChange={(e) => setLayers((l) => ({ ...l, showContour: e.target.checked }))}
                  />
                  Contour
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={layers.showBBox}
                    onChange={(e) => setLayers((l) => ({ ...l, showBBox: e.target.checked }))}
                  />
                  Bounding Box
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={layers.showHeatmap}
                    onChange={(e) => setLayers((l) => ({ ...l, showHeatmap: e.target.checked }))}
                  />
                  Heatmap ({Math.round(layers.heatmapOpacity * 100)}%)
                </label>
                {layers.showHeatmap && (
                  <input
                    type="range"
                    min={0}
                    max={0.4}
                    step={0.05}
                    value={layers.heatmapOpacity}
                    onChange={(e) => setLayers((l) => ({ ...l, heatmapOpacity: Number(e.target.value) }))}
                  />
                )}
                <label>
                  <input
                    type="checkbox"
                    disabled={!activeVideo?.has_ground_truth}
                    checked={layers.showGroundTruth}
                    onChange={(e) => setLayers((l) => ({ ...l, showGroundTruth: e.target.checked }))}
                  />
                  Ground Truth Overlay
                </label>
              </div>
              <span className="mono" style={{ color: 'var(--text-muted)', fontSize: 11 }}>
                {activeVideo ? activeVideo.video_category : 'NO VIDEO SOURCE'}
              </span>
            </div>

            <div className="canvas-stage">
              <InspectionCanvas
                imageUrl={imgUrl}
                result={currentResult}
                heatmapB64={heatmapB64}
                layers={layers}
                gtProduct={activeGtProduct}
                selectedDefectId={selectedDefect?.defect_id ?? null}
                onImageLoaded={setLoadedImage}
              />
            </div>

            <RoiMagnifier sourceImage={loadedImage} defect={selectedDefect} />
          </section>

          <TelemetryPanel
            currentResult={currentResult}
            historyByProduct={historyByProduct}
            selectedDefectId={selectedDefect?.defect_id ?? null}
            onSelectDefect={setSelectedDefect}
            onJumpToFrame={(f) => {
              setIsPlaying(false);
              setFrameIndex(f);
            }}
          />
        </main>
      ) : (
        <CompareView
          checkpoints={stage1Checkpoints}
          leftRunId={leftCompareId}
          rightRunId={rightCompareId}
          onSelectLeft={setLeftCompareId}
          onSelectRight={setRightCompareId}
          imageUrl={imgUrl}
          compareData={compareData}
          layers={layers}
          gtProduct={activeGtProduct}
        />
      )}

      <TransportBar
        frameIndex={frameIndex}
        totalFrames={activeVideo?.total_frames ?? 0}
        isPlaying={isPlaying}
        speed={speed}
        products={activeVideo?.timeline?.products ?? []}
        canExport={Boolean(selectedRunId && selectedVideoId && mode === 'INSPECT')}
        exporting={exporting}
        onTogglePlay={() => setIsPlaying((p) => !p)}
        onStep={(delta) => {
          setIsPlaying(false);
          setFrameIndex((prev) => Math.max(0, Math.min((activeVideo?.total_frames ?? 1) - 1, prev + delta)));
        }}
        onSeek={(f) => {
          setIsPlaying(false);
          setFrameIndex(f);
        }}
        onSpeedChange={setSpeed}
        onExport={handleExport}
        exportLinks={exportLinks}
      />

      <footer className="footer-bar mono">
        <span>
          Source Attribution:{' '}
          {activeVideo?.source_attribution ??
            activeCheckpoint?.dataset_source.name ??
            'VisA PCBA (Amazon Science, CC BY 4.0) | MMVIAD OOD (CC BY 4.0)'}
        </span>
        <span>
          Model: {activeCheckpoint ? `${activeCheckpoint.architecture} [${activeCheckpoint.trained_on_device}]` : '—'}
        </span>
      </footer>
    </div>
  );
};

export default App;
