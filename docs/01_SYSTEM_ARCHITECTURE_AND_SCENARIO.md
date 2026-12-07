# 01 — SYSTEM ARCHITECTURE, APPROVED SCENARIOS & INTERFACE CONTRACTS

**Project:** Industrial Visual Defect Detection × Web Lab (AI Engineer Course Platform)  
**Document Scope:** Master System Architecture, Locked Decisions (D1–D6), Source Attribution Policy, Unified Experiment Runbook & Cross-Module Artifact Contracts  
**Execution Target:** Trực tiếp trên máy chủ **Web Lab** (JupyterLab + GPU thuê dự kiến NVIDIA RTX 4000 Pro — xác minh thực tế bằng `nvidia-smi` ở bước đầu tiên)  
**Status:** System Design Documentation (Chưa viết mã nguồn triển khai)

---

## 1. Bảng Quyết Định Chiến Lược Đã Thống Nhất (Locked Decisions D1–D6)

Tài liệu thiết kế hệ thống Train & Test tuân thủ tuyệt đối các quyết định và điều chỉnh đã chốt:

| Mã | Hạng mục | Phương án đã thống nhất | Điều chỉnh & Ràng buộc thực thi bắt buộc |
|---|---|---|---|
| **D1** | **Kịch bản Thực nghiệm Trụ cột** | **PA1 — Unified E1 + E2 trên 1 dòng PCBA:** Kết hợp *Điểm mù Độ phân giải & Bức tường VRAM (E1)* + *Cạm bẫy Lỗi Chưa Từng Thấy (E2)* chạy xuyên suốt từ Jupyter Web Lab đến Video kiểm định. | Toàn bộ quy trình cài đặt môi trường, tải dữ liệu, huấn luyện và đánh giá chạy **trực tiếp trên Web Lab**. Không có video do người dùng tự cung cấp. |
| **D2** | **Chiến lược Bộ dữ liệu & Ghi nguồn** | **PA1 (điều chỉnh) — VisA PCBA (`pcb1`–`pcb4`, 4,416 ảnh RGB)** làm bộ dữ liệu chính thức. | **Không cần tách cứng / cách ly thư mục bản quyền** cho MVTec AD / Real-IAD; thay vào đó **ghi rõ nguồn chính thức, URL, bài báo gốc và license** của từng dataset trong toàn bộ tài liệu, Notebook và giao diện báo cáo. |
| **D3** | **Chiến lược Video Kiểm thử** | **PA1 (điều chỉnh) — 100% Nguồn công khai & Dữ liệu kiểm soát:** (A) *Controlled Conveyor Test Video* dựng 100% từ **Locked Test Set** (có Ground Truth từng frame/sản phẩm) + (B) Clip **Real OOD Stress Test** từ **MMVIAD** (`CC BY 4.0`). | Loại bỏ phương án quay bàn vật lý thủ công (không có video người dùng cung cấp). Minh bạch tuyệt đối: gắn nhãn phân biệt rõ Video Loại A (Held-Out Conveyor Simulation) với Video Loại B (MMVIAD Multi-View OOD). |
| **D4** | **Bộ 3 Kiến trúc AI** | **PA1:** (1) **PatchCore** (Baseline nhập môn) + (2) **Dinomaly (`DINOv2-ViT-B/14`)** *(kèm tùy chọn đối chứng tốc độ **EfficientAD-M**)* làm lõi Open-Set độ phân giải cao + (3) **1 mô hình Closed-Set đối chứng (`U-Net++` hoặc `RT-DETR`)**. | Không mặc định chọn YOLO. Mỗi kiến trúc phục vụ 1 mục tiêu kiểm chứng rõ ràng trong E1/E2 và 1 cấp độ bài tập trong khóa học. |
| **D5** | **So sánh Phần cứng 3 Tầng** | **PA1:** So sánh công bằng **3 tầng**: (1) Laptop/PC **CPU-only** (full physical cores), (2) Laptop **GPU phổ thông 6–8 GB VRAM** (lộ tường OOM), (3) **Web Lab NVIDIA RTX 4000 Pro** (xác minh model & VRAM thật trước tiên). | Tuyệt đối không bịa số benchmark, không ép CPU chạy 1 luồng; công khai mọi confounders. |
| **D6** | **Trình diễn 2 Lớp Nối liền** | **PA1:** (a) Toàn bộ Audit, Training, Benchmark, Error Analysis chạy thật trong **JupyterLab (Web Lab)** + (b) **Industrial Inspection Viewer** tối giản, chuyên biệt đọc trực tiếp checkpoint vừa xuất từ Jupyter. | Cấm tuyệt đối câu chữ AI trang trí, số liệu giả, hoặc overlay che khuất lỗi. |

---

## 2. Sổ Đăng Ký Nguồn Dữ Liệu & Ghi Nhận Bản Quyền Minh Bạch (Source Attribution Registry)

Thay vì tách luồng bản quyền phức tạp, hệ thống áp dụng chuẩn **Mandatory Source Attribution** — mọi Notebook, tệp manifest, báo cáo đánh giá và màn hình Inspection Viewer đều hiển thị metadata nguồn của tập dữ liệu đang sử dụng:

| Vai trò | Dataset | Nguồn chính thức & URL | Quy mô đã xác minh | Ghi nhận License & Trích dẫn bắt buộc |
|---|---|---|---|---|
| **Chính thức (Train / Val / Locked Test / Controlled Video)** | **VisA — PCBA Subset (`pcb1`–`pcb4`)** | GitHub: [amazon-science/spot-diff](https://github.com/amazon-science/spot-diff)<br>AWS S3 (~1.92 GB): `https://amazon-visual-anomaly.s3.us-west-2.amazonaws.com/VisA_20220922.tar` | **4,416 ảnh RGB** (~1280px+): **4,016 OK + 400 NG** (`pcb1`: 1,004/100; `pcb2`: 1,001/100; `pcb3`: 1,006/100; `pcb4`: 1,005/100). Pixel binary masks + `image_anno.csv`. | **CC BY 4.0** (AWS Open Data Registry). Trích dẫn: *Zou et al., "SPot-the-Difference Self-Supervised Pre-training for Anomaly Detection and Segmentation", ECCV 2022.* |
| **Video OOD Stress Test (Công khai)** | **MMVIAD** | GitHub: [Georgekeepmoving/MMVIAD](https://github.com/Georgekeepmoving/MMVIAD)<br>Paper: `arXiv:2605.10833` | **4,000+ clip 2 giây** quét đa góc 120°, 48 vật thể công nghiệp trong 14 môi trường mô phỏng 3D, 6 loại lỗi cấu trúc (`crack`, `scratch`, `concavity`, `bulge`, `broken`, `hole`). | **CC BY 4.0**. Trích dẫn: *Zhao et al., "MMVIAD: Multi-view Multi-task Video Understanding for Industrial Anomaly Detection", 2026.* *(Ghi chú trung thực: clip mô phỏng công nghiệp đa góc 3D, không phải video nhà máy PCB thật).* |
| **Mở rộng / Phụ trợ (Tùy chọn trong khóa học & Stage-2 / Cross-Benchmark)** | **Real-IAD** (`pcb` + linh kiện điện tử) | Site: [realiad4ad.github.io/Real-IAD](https://realiad4ad.github.io/Real-IAD/)<br>HF: [Real-IAD/Real-IAD](https://huggingface.co/datasets/Real-IAD/Real-IAD) | Toàn bộ **~150K–151K ảnh** (30 lớp, 5 góc camera `C1`–`C5`, 8 mã lỗi `AK`–`ZW`, pixel mask). Tải riêng danh mục `pcb` (~1024px) khi cần mở rộng. | **CC BY-NC-SA 4.0**. Trích dẫn: *Wang et al., "Real-IAD: A Real-World Multi-View Dataset for Benchmarking Versatile Industrial Anomaly Detection", CVPR 2024.* |
| **Đối chứng Học thuật (Tùy chọn bài tập khóa học)** | **MVTec AD / MVTec AD 2** | [mvtec.com/company/research/datasets/mvtec-ad](https://www.mvtec.com/company/research/datasets/mvtec-ad)<br>[mvtec.com/company/research/datasets/mvtec-ad-2](https://www.mvtec.com/company/research/datasets/mvtec-ad-2) | MVTec AD: **5,354 ảnh** (15 lớp). MVTec AD 2: **8,004 ảnh** (8 lớp, 2.6–5 MP, biến thiên ánh sáng). | **CC BY-NC-SA 4.0**. Trích dẫn: *Bergmann et al. (CVPR 2019) / Heckler-Kram et al. (2025).* |

---

## 3. Kiến Trúc Tổng Thể Hệ Thống 2 Lớp (End-to-End Architecture)

Hệ thống được thiết kế xoay quanh một nguyên tắc kiến trúc cốt lõi: **JupyterLab trên Web Lab là nơi sản sinh toàn bộ tri thức và trọng số (Single Source of Truth)**; **Industrial Inspection Viewer** chỉ là tầng tiêu thụ thuần túy (stateless consumer) nạp đúng gói artifact (`.pt` + `checkpoint_meta.json` + `video.mp4` + `ground_truth_timeline.json`) vừa xuất ra từ Jupyter.

```mermaid
flowchart TB
    subgraph L1["LAYER 1: WEB LAB JUPYTERLAB (GPU SERVER — RTX 4000 PRO)"]
        NB0["NB00: Hardware & I/O Gate (nvidia-smi, PyTorch CUDA, BF16, Disk Speed)"]
        NB1["NB01: Dataset Download, Source Attribution, Anti-Leakage Audit & Locked Split"]
        NB2["NB02: Baseline & Open-Set Training (PatchCore / Dinomaly Resolution Ladder / EfficientAD)"]
        NB3["NB03: Closed-Set Comparator Training (U-Net++ ConvNeXt-S / RT-DETR on Known Defects Only)"]
        NB4["NB04: 3-Tier Fair Hardware Benchmark (CPU vs 6-8GB GPU vs Web Lab RTX 4000 Pro)"]
        NB5["NB05: Single-Pass Locked Test Eval, Error Analysis & Test Video Synthesis"]
        NB0 --> NB1 --> NB2 --> NB5
        NB1 --> NB3 --> NB5
        NB2 --> NB4
        NB3 --> NB4
    end

    subgraph ART["SHARED VERSIONED ARTIFACT STORE (READ-ONLY TO VIEWER)"]
        M1["manifests/visa_pcb_split_v1.json (SHA-256 Frozen)"]
        C1["checkpoints/<run_id>/model.pt + checkpoint_meta.json"]
        V1["videos/controlled_conveyor_24units.mp4 + ground_truth_timeline.json"]
        V2["videos/ood_mmviad_clips/ + mmviad_meta.json"]
        R1["reports/eval_locked_test.json + benchmark_3tier.json"]
    end

    subgraph L2["LAYER 2: MINIMALIST INDUSTRIAL AOI INSPECTION VIEWER"]
        API["FastAPI Inference & Video Frame Service (PyTorch GPU Runtime)"]
        UI["React + TypeScript HTML5 Canvas Workstation (1 Primary Screen + 1 Compare View)"]
        EXP["Export Engine (annotated.mp4, inspection_report.csv, inspection_log.json)"]
        API <--> UI
        API --> EXP
    end

    NB1 --> M1
    NB2 --> C1
    NB3 --> C1
    NB4 --> R1
    NB5 --> V1
    NB5 --> V2
    NB5 --> R1

    M1 --> API
    C1 --> API
    V1 --> API
    V2 --> API
```

---

## 4. Kịch Bản Chạy Thử Thống Nhất (Unified Experiment Runbook: E1 + E2 + 3-Tier Benchmark)

Toàn bộ bài chạy thử trên Web Lab được tổ chức thành **6 Jupyter Notebooks chuẩn hóa (`NB00` → `NB05`)** vừa phục vụ quay kịch bản truyền thông thuyết phục, vừa làm giáo trình thực hành trực tiếp cho học viên 3 cấp độ:

| Notebook | Mục tiêu thực nghiệm | Kịch bản E1 / E2 / Benchmark tương ứng | Đầu ra kiểm chứng được (Artifacts) |
|---|---|---|---|
| **`NB00_env_hardware_gate.ipynb`** | Xác minh GPU thật trên Web Lab (`nvidia-smi`), VRAM, Driver, CUDA, PyTorch BF16/SDPA, tốc độ đọc SSD NVMe và kiểm tra không có nút thắt I/O. | **Pre-Flight Gate (D5):** Xác định chính xác biến thể RTX 4000 Pro (20 GB Ada hay 24 GB Blackwell hay 16 GB A4000) → tự chọn profile cấu hình. | `artifacts/env/weblab_hardware_profile.json` |
| **`NB01_data_audit_and_split.ipynb`** | Tải VisA (`pcb1`–`pcb4`), ghi nhận nguồn & license, kiểm tra toàn vẹn ảnh/mask, lọc trùng lặp 3 tầng (SHA-256 + pHash + DINOv2 cosine), phân tầng diện tích lỗi (`Micro/Small/Medium/Large`) và khóa cứng chia tập hỗ trợ đồng thời E1 & E2. | **Anti-Leakage Governance:** Công khai bằng chứng `Train ∩ Val = ∅`, `Train ∩ Test = ∅`, `Val ∩ Test = ∅` và danh sách **Zero-Day Held-Out Defect Classes**. | `artifacts/manifests/visa_pcb_split_v1.json` + `data_audit_report.json` |
| **`NB02_train_openset_resolution_ladder.ipynb`** | Huấn luyện: (1) **PatchCore** (baseline nhập môn), (2) **Dinomaly (`DINOv2-ViT-B/14` Unified)** tại **4 bậc độ phân giải (`224 → 392 → 518 → 784px`)** với AMP BF16, (3) tùy chọn **EfficientAD-M** (tốc độ cao) và **Stage-2 ROI Classifier (`ConvNeXt-Small`)** trên Known Defects + Temperature Scaling. | **Trọng tâm E1 (Resolution Blindspot & VRAM Wall):** Chứng minh trực tiếp tăng độ phân giải tăng `Peak VRAM` nhưng mở khóa `Micro-Defect AUPRO` & giảm `FNR` trên Val. | `checkpoints/patchcore_baseline/`, `checkpoints/dinomaly_{224,392,518,784}/`, `checkpoints/stage2_roi_cls/` |
| **`NB03_train_closedset_comparator.ipynb`** | Huấn luyện công bằng mô hình **Closed-Set (`U-Net++ ConvNeXt-Small` với Focal+Dice Loss)** *(và tùy chọn đối chứng `RT-DETR-L`)* trên tập `Train_OK + Train_Known_NG` (tuyệt đối không có mặt các lớp lỗi Zero-Day). | **Trọng tâm E2 (Zero-Day Defect Trap):** Tạo đối thủ Supervised công bằng (hoạt động tốt trên Known Defects!) để đối chiếu trực diện với Open-Set trên lỗi chưa từng thấy. | `checkpoints/unetpp_closedset_512/` *(và tùy chọn `checkpoints/rtdetr_closedset/`)* |
| **`NB04_benchmark_3tier_gpu_vs_cpu.ipynb`** | Chạy bộ kịch bản đo lường công bằng cùng mã nguồn trên 3 tầng: CPU-only (full physical cores) vs Laptop GPU 6–8 GB VRAM vs Web Lab RTX 4000 Pro; đo cả `FP32 vs BF16`, `Max Batch Size (OOM Wall)`, `DataLoader bottleneck`, và `Video FPS`. | **Trọng tâm D5 (Hardware Proof):** Cho thấy số liệu đo thật không cắt ghép: CPU quá chậm cho vòng lặp học tập, GPU 6–8 GB chạm tường OOM ở độ phân giải cao, Web Lab chạy mượt + bảo toàn chất lượng Validation. | `artifacts/reports/benchmark_3tier_summary.json` + bảng so sánh |
| **`NB05_locked_test_eval_and_video_gen.ipynb`** | Mở khóa **1 lần duy nhất** `Locked Test Set`: chấm đủ 3 cấp metric (Image / Object / Pixel), xuất ma trận E1 (Resolution × Size) & E2 (Known vs Zero-Day), sinh Error Analysis (100% FN + Top-10 FP), sinh **Controlled Conveyor Test Video (72s, 24 bo mạch từ Locked Test)** + nạp clip **MMVIAD OOD**. | **Cầu nối sang Layer 2 Viewer:** Xuất đầy đủ video + GT timeline + gói checkpoint đã chốt ngưỡng $\tau^*$ sẵn sàng chạy trên Industrial Inspection Viewer. | `eval_locked_test.json`, `error_analysis/`, `controlled_conveyor_24units.mp4`, `ground_truth_timeline.json` |

---

## 5. Hợp Đồng Dữ Liệu Giữa Train & Test (Artifact & Interface Contracts)

Để hệ thống Train (Jupyter) và Test/Viewer (FastAPI + Canvas) tuyệt đối không sai lệch cấu hình, ngưỡng hay tọa độ, mọi giao tiếp đi qua **3 chuẩn JSON bất biến**:

### 5.1 `checkpoint_meta.json` (Chứng minh nguồn gốc thật từ Jupyter)
Mọi checkpoint lưu sau khi train bắt buộc có tệp siêu dữ liệu đi kèm:
```json
{
  "run_id": "dinomaly_vitb14_r518_bf16_2026xxxx",
  "architecture": "dinomaly_dinov2_vitb14_unified",
  "paradigm": "open_set_anomaly_localization",
  "checkpoint_file": "best_safety.pt",
  "checkpoint_sha256": "<64-char-hex>",
  "trained_at_utc": "<ISO-8601>",
  "trained_on_device": "<exact string from torch.cuda.get_device_name(0)>",
  "vram_total_mib": 0,
  "precision": "bf16",
  "input_resolution": [518, 518],
  "dataset_source": {
    "name": "VisA (pcb1, pcb2, pcb3, pcb4)",
    "url": "https://github.com/amazon-science/spot-diff",
    "license": "CC BY 4.0",
    "split_manifest_sha256": "<64-char-hex>"
  },
  "calibration": {
    "calibrated_on_split": "validation_only",
    "threshold_policy": "val_recall_ge_98pct_cost_20_to_1",
    "image_threshold_tau": 0.0,
    "pixel_threshold_tau": 0.0,
    "stage2_unknown_reject_tau": 0.0
  }
}
```

### 5.2 `ground_truth_timeline.json` (Hợp đồng đối chiếu Video Kiểm thử)
```json
{
  "video_id": "controlled_conveyor_24units_v1",
  "video_category": "CONTROLLED_CONVEYOR_HELD_OUT_REAL_TEST_IMAGES",
  "source_attribution": "VisA PCBA Locked Test Set (Amazon Science, CC BY 4.0) — 0% Train/Val Overlap Verified",
  "manifest_sha256": "<64-char-hex>",
  "fps": 30,
  "resolution": [1920, 1080],
  "total_frames": 2160,
  "products": [
    {
      "product_id": "PCB-TEST-0001",
      "board_family": "pcb1",
      "source_image_relpath": "pcb1/Data/Images/Anomaly/xxx.JPG",
      "source_image_sha256": "<64-char-hex>",
      "entry_frame": 0,
      "dwell_start_frame": 27,
      "trigger_frame": 45,
      "dwell_end_frame": 63,
      "exit_frame": 89,
      "gt_result": "FAIL",
      "scenario_tag": "E1_MICRO_KNOWN",
      "gt_defects": [
        {
          "defect_type": "scratch",
          "is_zero_day_unseen_class": false,
          "area_ratio": 0.0008,
          "size_bucket": "MICRO",
          "bbox_at_trigger_xywh": [912, 488, 24, 18],
          "mask_rle_at_trigger": "<RLE>"
        }
      ]
    }
  ]
}
```

### 5.3 `frame_inference_result.json` (Đầu ra Suy luận Thực cho Viewer & Export)
```json
{
  "frame_index": 45,
  "product_id": "PCB-TEST-0001",
  "checkpoint_run_id": "dinomaly_vitb14_r518_bf16_2026xxxx",
  "device_active": "<verified torch device>",
  "inspection_result": "FAIL",
  "anomaly_score": 0.782,
  "threshold_tau": 0.420,
  "confidence": 0.941,
  "processing_time_ms": {
    "preprocess_ms": 1.8,
    "gpu_forward_ms": 11.4,
    "postprocess_ms": 2.1,
    "total_ms": 15.3
  },
  "defects": [
    {
      "defect_id": 1,
      "defect_type": "scratch",
      "bbox_xywh": [910, 486, 28, 22],
      "contour_polygon": [[912, 488], [936, 490], [935, 505], [911, 504]],
      "area_px": 412,
      "area_pct": 0.082,
      "confidence": 0.91
    }
  ],
  "verification": {
    "gt_loaded": true,
    "gt_result": "FAIL",
    "match_status": "TP"
  }
}
```

---

## 6. Bộ Tài Liệu Thiết Kế Chi Tiết Liên Kết

* **[02_TRAINING_SYSTEM_DESIGN.md](./02_TRAINING_SYSTEM_DESIGN.md):** Thiết kế chi tiết hệ thống Huấn luyện trực tiếp trên Web Lab (Pre-Flight GPU Gate, phân chia dữ liệu chống rò rỉ phục vụ đồng thời E1 & E2, thiết kế huấn luyện cho PatchCore, Dinomaly Resolution Ladder, EfficientAD-M, Stage-2 ROI Classifier và Closed-Set U-Net++ / RT-DETR, AMP BF16, checkpointing & logging).
* **[03_TEST_EVALUATION_VIDEO_AND_BENCHMARK_DESIGN.md](./03_TEST_EVALUATION_VIDEO_AND_BENCHMARK_DESIGN.md):** Thiết kế chi tiết hệ thống Kiểm thử & Đánh giá (chỉ số 3 cấp, ma trận đối chứng E1 & E2, Error Analysis, quy trình dựng Controlled Conveyor Test Video 24 bo mạch từ Locked Test Set + tích hợp MMVIAD OOD, thiết kế benchmark công bằng 3 tầng phần cứng, và đặc tả chi tiết Industrial AOI Inspection Viewer 2 lớp nối liền Jupyter).
