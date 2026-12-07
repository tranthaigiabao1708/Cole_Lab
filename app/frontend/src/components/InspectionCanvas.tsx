import React, { useEffect, useRef } from 'react';
import type { FrameInferenceResult, LayerOptions, ProductTimelineEntry } from '../types';

interface InspectionCanvasProps {
  imageUrl: string | null;
  result: FrameInferenceResult | null;
  heatmapB64: string | null;
  layers: LayerOptions;
  gtProduct: ProductTimelineEntry | null;
  selectedDefectId: number | null;
  onImageLoaded?: (img: HTMLImageElement) => void;
}

export const InspectionCanvas: React.FC<InspectionCanvasProps> = ({
  imageUrl,
  result,
  heatmapB64,
  layers,
  gtProduct,
  selectedDefectId,
  onImageLoaded,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    if (!imageUrl) return;
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      imgRef.current = img;
      if (onImageLoaded) onImageLoaded(img);
      renderOverlay(img);
    };
    img.src = imageUrl;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [imageUrl]);

  useEffect(() => {
    if (imgRef.current) {
      renderOverlay(imgRef.current);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result, heatmapB64, layers, gtProduct, selectedDefectId]);

  const renderOverlay = (img: HTMLImageElement) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0);

    const drawVectorLayers = () => {
      // Optional Ground Truth outline (green dashed, non-occluding)
      if (layers.showGroundTruth && gtProduct) {
        ctx.save();
        ctx.strokeStyle = '#16a34a';
        ctx.lineWidth = 2;
        ctx.setLineDash([6, 4]);
        for (const gt of gtProduct.gt_defects) {
          const [gx, gy, gw, gh] = gt.bbox_at_trigger_xywh;
          ctx.strokeRect(gx - 3, gy - 3, gw + 6, gh + 6);
        }
        ctx.restore();
      }

      if (!result) return;
      for (const defect of result.defects) {
        const isUnknown = defect.defect_type === 'UNKNOWN_DEFECT';
        const isSelected = selectedDefectId === defect.defect_id;
        const strokeCol = isUnknown ? '#d97706' : '#dc2626';

        // Outer pixel contour (2px stroke, strictly hollow so defect pixels stay 100% visible)
        if (layers.showContour && defect.contour_polygon.length >= 3) {
          ctx.save();
          ctx.strokeStyle = strokeCol;
          ctx.lineWidth = isSelected ? 3 : 2;
          ctx.beginPath();
          ctx.moveTo(defect.contour_polygon[0][0], defect.contour_polygon[0][1]);
          for (let i = 1; i < defect.contour_polygon.length; i++) {
            ctx.lineTo(defect.contour_polygon[i][0], defect.contour_polygon[i][1]);
          }
          ctx.closePath();
          ctx.stroke();
          ctx.restore();
        }

        // Outer margin-padded bounding box & non-occluding top label
        if (layers.showBBox) {
          const [x, y, w, h] = defect.bbox_xywh;
          ctx.save();
          ctx.strokeStyle = strokeCol;
          ctx.lineWidth = isSelected ? 2.5 : 1.5;
          ctx.strokeRect(x, y, w, h);

          const label = `#${defect.defect_id} ${defect.defect_type} (${defect.confidence.toFixed(2)})`;
          ctx.font = '600 14px ui-monospace, monospace';
          const tw = ctx.measureText(label).width;
          const ly = Math.max(22, y - 6);
          ctx.fillStyle = 'rgba(15, 20, 26, 0.85)';
          ctx.fillRect(x, ly - 15, tw + 8, 18);
          ctx.fillStyle = strokeCol;
          ctx.fillText(label, x + 4, ly - 1);
          ctx.restore();
        }
      }
    };

    if (layers.showHeatmap && heatmapB64 && layers.heatmapOpacity > 0) {
      const hImg = new Image();
      hImg.onload = () => {
        ctx.save();
        ctx.globalAlpha = Math.min(0.4, Math.max(0, layers.heatmapOpacity));
        ctx.drawImage(hImg, 0, 0, canvas.width, canvas.height);
        ctx.restore();
        drawVectorLayers();
      };
      hImg.src = `data:image/png;base64,${heatmapB64}`;
    } else {
      drawVectorLayers();
    }
  };

  if (!imageUrl) {
    return (
      <div className="empty-state">
        <div className="mono" style={{ fontSize: 14, fontWeight: 700, marginBottom: 6 }}>
          READY — NO INSPECTION DATA LOADED
        </div>
        <div>Select a verified Jupyter checkpoint and test video source in the top control bar.</div>
      </div>
    );
  }

  return (
    <canvas
      ref={canvasRef}
      style={{ maxWidth: '100%', maxHeight: '100%', objectFit: 'contain', display: 'block' }}
    />
  );
};
