import React, { useEffect, useRef } from 'react';
import type { DetectedDefect } from '../types';

interface RoiMagnifierProps {
  sourceImage: HTMLImageElement | null;
  defect: DetectedDefect | null;
}

export const RoiMagnifier: React.FC<RoiMagnifierProps> = ({ sourceImage, defect }) => {
  const rawRef = useRef<HTMLCanvasElement | null>(null);
  const maskRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const cRaw = rawRef.current;
    const cMask = maskRef.current;
    if (!cRaw || !cMask) return;
    const ctxR = cRaw.getContext('2d');
    const ctxM = cMask.getContext('2d');
    if (!ctxR || !ctxM) return;

    const size = 112;
    cRaw.width = size;
    cRaw.height = size;
    cMask.width = size;
    cMask.height = size;
    ctxR.fillStyle = '#090d11';
    ctxR.fillRect(0, 0, size, size);
    ctxM.fillStyle = '#090d11';
    ctxM.fillRect(0, 0, size, size);

    if (!sourceImage || !defect) return;

    const [x, y, w, h] = defect.bbox_xywh;
    const side = Math.max(48, Math.max(w, h) * 1.8);
    const cx = x + w / 2;
    const cy = y + h / 2;
    const sx = Math.max(0, Math.min(sourceImage.naturalWidth - side, cx - side / 2));
    const sy = Math.max(0, Math.min(sourceImage.naturalHeight - side, cy - side / 2));
    const sw = Math.min(side, sourceImage.naturalWidth - sx);
    const sh = Math.min(side, sourceImage.naturalHeight - sy);

    ctxR.imageSmoothingEnabled = false;
    ctxR.drawImage(sourceImage, sx, sy, sw, sh, 0, 0, size, size);

    ctxM.imageSmoothingEnabled = false;
    ctxM.drawImage(sourceImage, sx, sy, sw, sh, 0, 0, size, size);

    // Draw zoomed contour outline cleanly on mask canvas
    if (defect.contour_polygon.length >= 3) {
      ctxM.strokeStyle = defect.defect_type === 'UNKNOWN_DEFECT' ? '#d97706' : '#dc2626';
      ctxM.lineWidth = 2;
      ctxM.beginPath();
      const mapX = (px: number) => ((px - sx) / sw) * size;
      const mapY = (py: number) => ((py - sy) / sh) * size;
      ctxM.moveTo(mapX(defect.contour_polygon[0][0]), mapY(defect.contour_polygon[0][1]));
      for (let i = 1; i < defect.contour_polygon.length; i++) {
        ctxM.lineTo(mapX(defect.contour_polygon[i][0]), mapY(defect.contour_polygon[i][1]));
      }
      ctxM.closePath();
      ctxM.stroke();
    }
  }, [sourceImage, defect]);

  return (
    <div className="roi-strip">
      <div className="roi-box">
        <span className="kv-label">ROI 4x — Raw Unmodified Crop</span>
        <canvas ref={rawRef} width={112} height={112} />
      </div>
      <div className="roi-box">
        <span className="kv-label">ROI 4x — Localized Defect Contour</span>
        <canvas ref={maskRef} width={112} height={112} />
      </div>
      <div style={{ flex: 1 }}>
        <div className="section-title" style={{ marginBottom: 4 }}>
          <span>Selected Defect Region</span>
        </div>
        {defect ? (
          <div className="kv-grid mono">
            <div className="kv-item">
              <span className="kv-label">Defect Type</span>
              <span className="kv-value">{defect.defect_type}</span>
            </div>
            <div className="kv-item">
              <span className="kv-label">Confidence</span>
              <span className="kv-value">{defect.confidence.toFixed(3)}</span>
            </div>
            <div className="kv-item">
              <span className="kv-label">Defect Location (x,y,w,h)</span>
              <span className="kv-value">{defect.bbox_xywh.join(', ')}</span>
            </div>
            <div className="kv-item">
              <span className="kv-label">Defect Area</span>
              <span className="kv-value">
                {defect.area_px} px ({defect.area_pct.toFixed(3)}%)
              </span>
            </div>
          </div>
        ) : (
          <div className="mono" style={{ color: 'var(--text-muted)' }}>
            — No defect region detected on current frame
          </div>
        )}
      </div>
    </div>
  );
};
