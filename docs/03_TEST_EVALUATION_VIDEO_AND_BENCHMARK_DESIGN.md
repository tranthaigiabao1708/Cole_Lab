# 03 — TEST, EVALUATION, VIDEO PIPELINE, 3-TIER BENCHMARK & INDUSTRIAL VIEWER DESIGN

**Parent Architecture:** [01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md](./01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md)  
**Upstream Dependency:** [02_TRAINING_SYSTEM_DESIGN.md](./02_TRAINING_SYSTEM_DESIGN.md)  
**Key Constraints:** Không có video do người dùng cung cấp (100% nguồn công khai & Controlled Test Video từ Locked Test Set); ghi rõ nguồn dataset; 3 tầng so sánh phần cứng công bằng; giao diện trạm AOI công nghiệp tối giản không chữ AI trang trí.  
**Status:** Design Specification Only — No Code Implemented Yet

---

## 1. Hệ Thống Đánh Giá Một Lần Trên Locked Test Set (`NB05`)

**Nguyên tắc bất biến (Single-Pass Lock):** Toàn bộ trọng số mô hình và ngưỡng quyết định ($\tau_{\text{PASS/FAIL}}$, $\tau_{\text{pixel}}$, $\tau_{\text{cls}}$) đã được đóng băng trong `checkpoint_meta.json` ở cuối quá trình Validation. Hệ thống Test chỉ đọc `Locked Test Set` (`~560–600` bo mạch VisA chưa từng xuất hiện trong Train/Val) để báo cáo kết quả thật — tuyệt đối không chỉnh lại ngưỡng sau khi nhìn thấy kết quả Test.

### 1.1 Bộ Chỉ Số 3 Cấp Bắt Buộc (Không đánh giá chỉ bằng Accuracy)

| Cấp độ | Chỉ số đo đạc | Công thức / Định nghĩa | Vai trò trong báo cáo kỹ thuật & khóa học |
|---|---|---|---|
| **Cấp 1: Image-Level** *(PASS / FAIL bo mạch)* | • **False Negative Rate (FNR / Escape Rate)**<br>• **Recall (TPR)**<br>• **False Positive Rate (FPR / Overkill Rate)**<br>• **Precision & F1-Score**<br>• **Image-AUROC & Image-AP**<br>• **FPR @ Recall ≥ 99%** & **Recall @ FPR ≤ 2%**<br>• **Asymmetric Inspection Cost** ($20 \cdot \text{FN} + 1 \cdot \text{FP}$) | $\text{FNR} = \frac{FN}{TP + FN}$<br>$\text{FPR} = \frac{FP}{FP + TN}$ | **FNR (Escape Rate)** là chỉ số sống còn (bỏ sót bo mạch lỗi gây thiệt hại lớn gấp nhiều lần báo giả). Bắt buộc báo cáo song song **FPR** để chứng minh mô hình không gian lận bằng cách hạ ngưỡng thật thấp! |
| **Cấp 2: Object / Defect-Instance Level** | • **Per-Class Precision / Recall / F1** & **Macro-F1**<br>• **mAP@50 & mAP@50-95** *(chuyển connected components của mask thành bbox)*<br>• **Confusion Matrix** *(gồm `OK`, các lớp Known, và `UNKNOWN_DEFECT`)*<br>• **ECE (Expected Calibration Error)** | So khớp IoU ≥ 0.50 (và 0.50:0.05:0.95) giữa các thành phần lỗi dự đoán và GT. | Kiểm chứng năng lực định danh loại lỗi phục vụ truy nguyên công đoạn (SPC) và kiểm chứng `Confidence` có ý nghĩa xác suất thực. |
| **Cấp 3: Pixel / Region Level** *(Định vị chính xác)* | • **AUPRO@0.30** & **AUPRO@0.05**<br>• **Pixel-AUROC**<br>• **Pixel F1-Max (Dice)** & **mIoU** | Per-Region Overlap tính trung bình theo từng vùng lỗi rời rạc (trọng số bằng nhau cho lỗi siêu nhỏ và lỗi lớn). | **AUPRO** là thước đo quyết định của thí nghiệm **E1** (khắc phục điểm yếu của Pixel-AUROC vốn bị thiên lệch bởi lỗi diện tích lớn). |

### 1.2 Hai Ma Trận Chứng Minh Trung Tâm (E1 & E2 Proof Tables)

Hệ thống đánh giá tự động sinh 2 bảng đối chứng khoa học (tất cả giá trị chỉ điền từ lần chạy thật):

#### Bảng E1 — Ma trận Điểm mù Độ phân giải (Resolution × Defect Size Bucket trên Locked Test)
| Mô hình & Độ phân giải | Peak VRAM Train | Micro (`<0.1%`) Recall / AUPRO | Small (`0.1–0.5%`) Recall / AUPRO | Medium (`0.5–2%`) Recall / AUPRO | Large (`≥2%`) Recall / AUPRO | Overall FNR (Escapes) | Overall FPR (Overkill) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dinomaly `224×224` (L1) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Dinomaly `392×392` (L2) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Dinomaly `518×518` (L3) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Dinomaly `784×784` (L4) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |

#### Bảng E2 — Ma trận Cạm bẫy Lỗi Chưa Từng Thấy (Known Defects vs Zero-Day Held-Out Classes)
| Mô hình | Hướng tiếp cận | **Known Defects** (Unseen Boards) Recall / AUPRO | **Zero-Day Unseen Classes** Recall / AUPRO | **Zero-Day Escape Count (FN)** | **Normal OK Boards** FPR (Overkill) | Phân loại `UNKNOWN_DEFECT` Recall |
|---|---|---:|---:|---:|---:|---:|
| **PatchCore** (`512px`) | Open-Set Baseline | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | N/A (Binary NG) |
| **Dinomaly** (`518px`) + Stage 2 | Open-Set Hybrid Core | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| **EfficientAD-M** (`512px`) | Fast Open-Set (Tùy chọn) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | N/A |
| **U-Net++ ConvNeXt-S** (`512px`) | Closed-Set Supervised | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `0%` (Closed-Set) |
| **RT-DETR-L** *(Tùy chọn)* | Closed-Set Detector | `[TBD]` (mAP50) | `[TBD]` (mAP50) | `[TBD]` | `[TBD]` | `0%` (Closed-Set) |

### 1.3 Module Phân Tích Lỗi Tự Động (Automated Error Analysis)
* Xuất tự động 100% ca **False Negative (Escapes)** và **Top-10 False Positive** kèm lưới ảnh 4 cột `[Ảnh gốc | GT Mask | Anomaly Heatmap | Đường viền dự đoán]` và thẻ nguyên nhân sơ bộ (`Micro Area`, `Edge Boundary`, `Specular Reflection`, `Low Contrast`, `Zero-Day Class`).
* Phục vụ trực tiếp cho bài học "Kỹ sư AI đọc lỗi mô hình như thế nào" trong khóa học và khẳng định tính trung thực (không giấu lỗi mô hình!).

---

## 2. Thiết Kế Hệ Thống Video Kiểm Thử (100% Nguồn Công Khai & Kiểm Soát GT)

Vì **không có video do người dùng cung cấp**, hệ thống Video Test được thiết kế gồm **2 tuyến rõ ràng, tách biệt tuyệt đối về nhãn hiển thị và phạm vi kết luận**:

### 2.1 Tuyến A (Chính thức Định lượng) — Controlled Conveyor-Line Test Video (Từ 100% Locked Test Set)

* **Nguyên tắc chống rò rỉ tuyệt đối:** Script tạo video chỉ đọc từ tệp `manifests/visa_pcb_split_v1.json` nhánh `locked_test`. Trước khi sinh khung hình, hệ thống kiểm tra chéo SHA-256 của toàn bộ 24 ảnh đầu vào để khẳng định `0%` trùng lặp với `Train` và `Val`.
* **Nhãn minh bạch bắt buộc hiển thị trên Video & UI:** `CONTROLLED CONVEYOR TEST VIDEO — GENERATED FROM HELD-OUT REAL TEST IMAGES (SOURCE: VisA PCBA, CC BY 4.0)`. Tuyệt đối không ghi là "video quay từ dây chuyền nhà máy thật".
* **Thông số kỹ thuật khung hình:**
  * Độ phân giải: `1920 × 1080` (16:9 Full HD), `30 FPS`, mã hóa H.264 High Profile (`CRF 16`, `yuv420p`) giữ sắc nét tối đa các vết xước siêu nhỏ.
  * Thời lượng: **72 giây = 2,160 frames**, chạy tuần tự **24 bo mạch PCBA** (`3.0 giây = 90 frames / bo mạch`, tương ứng nhịp dây chuyền `20 sản phẩm/phút`).
* **Cơ chế mô phỏng vật lý dây chuyền kiểm soát toán học (Exact Geometry Mapping):**
  * Nền băng chuyền tĩnh điện mờ (`#1A1E24`) trượt ngang đồng tốc từ trái sang phải; trung tâm khung hình có khung quang học cố định (`Inspection Station ROI`: kích thước chuẩn chứa trọn bo mạch PCBA, ví dụ `960 × 720` căn giữa).
  * Chu kỳ 90 frames của mỗi bo mạch `i`:
    * `Frame 0–26` (0.9s): Bo mạch trượt êm vào vùng kiểm định trung tâm.
    * `Frame 27–62` (1.2s — **Dwell / Trigger Window**): Dừng ổn định tại cảm biến quang học (`trigger_frame = 45`) để camera AOI chụp & suy luận không nhòe chuyển động; áp dụng nhiễu nhẹ có seed cố định (`seed=2026`): xoay cố định góc đặt bo $\pm 2.0^\circ$, biến thiên sáng nhẹ $\pm 3\%$, rung cảm biến $\pm 1\text{ px}$ giữa các frame để kiểm chứng tính ổn định thời gian (không nhấp nháy `PASS/FAIL`).
    * `Frame 63–89` (0.9s): Bo mạch trượt ra cạnh phải, bo kế tiếp đi vào.
  * **Ánh xạ Ground Truth chính xác từng pixel:** Mọi phép biến đổi hình học (scale, xoay, dịch chuyển theo khung hình) tác động lên ảnh gốc đều được áp dụng **y hệt** (nearest-neighbor interpolation) lên Ground Truth Binary Mask của VisA → sinh chính xác `bbox_at_trigger_xywh` và `mask_rle_at_trigger` trong `ground_truth_timeline.json`!
* **Phân bổ kịch bản 24 bo mạch (Thiết kế riêng cho E1 + E2):**

| Nhóm mẫu trong 24 bo mạch | SL | Chọn từ phân vùng Locked Test | Vai trò trực tiếp trên màn hình Demo |
|---|---:|---|---|
| **1. Clean Normal (OK chuẩn)** | 8 | `Locked_Test_OK` (`pcb1`–`pcb4`, 2/họ) | Chứng minh trạng thái `PASS` ổn định, tốc độ xử lý đều. |
| **2. Hard Normal (OK phản quang / lệch nhẹ)** | 3 | `Locked_Test_OK` có độ sáng phản quang cao | Thử thách Overkill Rate (FPR) — chứng minh không báo giả tràn lan. |
| **3. Macro Known Defects (Lỗi lớn đã biết)** | 4 | `Locked_Test_Known_NG` (`area > 1%`) | Cả mô hình Low-Res, Closed-Set và High-Res Open-Set đều bắt được — làm mốc đối chứng công bằng. |
| **4. Micro Known Defects (Lỗi siêu nhỏ `<0.15%`)** | **5** | `Locked_Test_Known_NG` (`MICRO` & `SMALL` chọn lọc) | **Cao trào E1:** Bản `224×224` bỏ sót (`FN` -> `PASS`), bản `518×518` Web Lab bắt trúng + phóng đại 4× rõ mồn một! |
| **5. Zero-Day Unseen-Class Defects (Lỗi mới hoàn toàn)** | **4** | `Locked_Test_ZeroDay_NG` (`melt`, `burnt`, `extra`) | **Cao trào E2:** Bản Closed-Set (`U-Net++`) bỏ sót (`FN` -> `PASS`), bản Open-Set (`Dinomaly` + Stage 2) bắt trúng và gắn nhãn `FAIL — UNKNOWN_DEFECT`! |

### 2.2 Tuyến B (Kiểm thử Độ bền Video Thực tế Ngoài Phân Phối) — MMVIAD Multi-View OOD Clips

* **Nguồn chính thức:** `Georgekeepmoving/MMVIAD` (`arXiv:2605.10833`, **CC BY 4.0**).
* **Sự thật kỹ thuật & Cách dùng trung thực:** MMVIAD gồm các clip 2 giây quét camera 120° quanh 48 vật thể công nghiệp trong 14 môi trường mô phỏng 3D (6 lỗi cấu trúc: `crack`, `scratch`, `concavity`, `bulge`, `broken`, `hole`) — khác miền ảnh so với PCBA đỉnh đầu của VisA.
* **Kịch bản sử dụng đúng chuẩn khoa học:**
  1. Tuyển chọn `6–10` clip công nghiệp tiêu biểu từ MMVIAD (ưu tiên linh kiện/vật thể kim loại hoặc điện tử có trong danh sách 48 lớp sau khi kiểm tra JSON metadata của repo MMVIAD; gồm cả clip `Normal` và clip có lỗi rõ theo khung thời gian).
  2. Chạy suy luận từng frame theo thời gian thực trên GPU Web Lab để đo **tính ổn định luồng video liên tục (continuous camera motion FPS, temporal score profile)** và kiểm chứng **khả năng thích ứng nhanh (Quick Adaptation Lab)** khi học viên nạp clip bình thường của vật thể mới từ MMVIAD vào Web Lab để kiểm tra lỗi trên chính chuỗi video chuyển động 120° đó!
  3. **Gắn nhãn minh bạch trên UI:** `OOD MULTI-VIEW VIDEO TEST (SOURCE: MMVIAD, CC BY 4.0)` — chỉ đánh giá trên các nhãn có thật trong MMVIAD (cấp clip & khoảng thời gian hiển thị lỗi), **tuyệt đối không tự bịa mask pixel** cho MMVIAD.

---

## 3. Thiết Kế Hệ Thống Benchmark Phần Cứng 3 Tầng Công Bằng (D5: PA1)

### 3.1 Bộ 3 Tầng Phần Cứng & Kịch Bản Đo Lường Chuẩn Hóa

Một script benchmark độc lập duy nhất (`scripts/run_benchmarks.py` gọi từ `NB04`) được đóng gói đồng nhất để chạy trên cả 3 tầng phần cứng với cùng phiên bản PyTorch, cùng bộ ảnh VisA PCBA và cùng trọng số:

| Tầng | Thiết bị mục tiêu | Mục đích chứng minh | Yêu cầu cấu hình công bằng bắt buộc |
|---|---|---|---|
| **Tầng 1 — CPU-Only** | Laptop / PC văn phòng không GPU (Intel Core i5/i7 hoặc Ryzen đa nhân, 16–32 GB RAM) | Đại diện phần đông người mới học AI | Bật **đủ toàn bộ lõi vật lý** (`torch.set_num_threads(physical_cores)`), bật oneDNN/MKL. Nếu 1 full epoch vượt 30 phút -> đo chính xác trên `N = 200` ảnh cố định và **ghi nhãn rõ là giá trị ngoại suy tuyến tính** (`extrapolated_from_200_imgs`). |
| **Tầng 2 — Consumer GPU (6–8 GB VRAM)** | Laptop gaming / PC phổ thông có GPU **6 GB hoặc 8 GB VRAM** (VD: RTX 3050 / RTX 4060 Laptop 8 GB) | Đại diện học viên đã có máy GPU nhưng gặp **Tường VRAM** ở bài toán độ phân giải cao | Đo thực tế trên máy 6–8 GB thật: ghi chính xác `Max Batch Size` và điểm xảy ra `CUDA Out of Memory` ở `518px / 784px` (`Dinomaly` / `U-Net++`). *(Ghi chú dự phòng: Nếu tại thời điểm quay chưa mượn được laptop 8 GB thật, chỉ được dùng chế độ `VRAM Ceiling Test` bằng `set_per_process_memory_fraction` và phải gắn nhãn rõ "Mô phỏng giới hạn VRAM 8 GB — không đại diện tốc độ xung nhịp laptop").* |
| **Tầng 3 — Web Lab Server GPU** | **NVIDIA RTX 4000 Pro** *(tự động ghi model & VRAM thật từ `nvidia-smi`)* | Chứng minh lợi thế toàn diện: không OOM, tốc độ học lặp cao, chạy độ phân giải lớn + video mượt | Đo đầy đủ `FP32` lẫn `BF16 AMP`, xác nhận **Validation Metrics tương đương (`ΔAUPRO ≤ 0.5%`)** để chứng minh AMP không giảm chất lượng. |

### 3.2 Quy Trình Chống Sai Lệch Benchmark (Anti-Bias Controls)
1. **Warmup cố định:** Bỏ qua `20` bước đầu tiên trước khi bấm giờ để loại trừ chi phí biên dịch CUDA/cuDNN và tải ổ đĩa lần đầu.
2. **Đồng bộ bắt buộc:** Gọi `torch.cuda.synchronize()` trước `t0` và trước `t1` cho mọi bước đo trên GPU.
3. **Bóc tách 4 phần thời gian (End-to-End Video & Training Profiling):**
   * Training step: `data_load_ms` | `h2d_transfer_ms` | `forward_backward_ms` | `optimizer_step_ms`.
   * Video frame: `video_decode_ms` | `preprocess_ms` | `gpu_forward_ms` | `postprocess_contours_ms`.
4. **Giám sát phần cứng tần số cao (`200 ms`):** Lấy mẫu song song bằng `pynvml` (`GPU Util %`, `Peak VRAM MiB`, `Power W`, `Temp °C`) và `psutil` (`CPU Util %`, `Peak RSS RAM GiB`).
5. **Chứng minh vai trò tối ưu I/O (Giáo dục kỹ sư AI):** Có riêng 1 cell nhỏ trong `NB04` đo `num_workers=0` (GPU Util thấp do CPU nạp ảnh chậm) vs `num_workers=4, pin_memory=True` (GPU Util vọt lên cao) — thể hiện trung thực cách kỹ sư giải quyết nút thắt I/O thay vì thần thánh hóa GPU.

### 3.3 Mẫu Bảng Tổng Hợp Kết Quả 3 Tầng *(Chỉ điền sau khi đo thật — Nghiêm cấm điền số giả)*

#### Bảng 3.1 — Training & VRAM Wall Benchmark (`Dinomaly DINOv2-ViT-B/14` & `U-Net++ ConvNeXt-S`)

| Tầng Phần cứng | Model & Resolution | Precision | Max Batch (trước OOM) | Epoch Time (s) | Throughput (img/s) | Peak VRAM (MiB) | Peak RAM (GiB) | Avg GPU Util (%) | Val AUPRO | Trạng thái |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| Tier 1: `[Verified CPU]` | Dinomaly `224px` | FP32 | `[TBD]` | `[TBD]` | `[TBD]` | N/A | `[TBD]` | N/A | `[TBD]` | `[TBD]` |
| Tier 1: `[Verified CPU]` | Dinomaly `518px` | FP32 | `[TBD]` | `[TBD]` | `[TBD]` | N/A | `[TBD]` | N/A | `[TBD]` | `[TBD]` |
| Tier 2: `[Consumer 6–8GB GPU]` | Dinomaly `518px` | BF16/FP16 | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD / OOM]` |
| Tier 2: `[Consumer 6–8GB GPU]` | Dinomaly `784px` | BF16/FP16 | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD / OOM]` |
| Tier 3: `[Web Lab RTX 4000 Pro]` | Dinomaly `518px` | FP32 | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Tier 3: `[Web Lab RTX 4000 Pro]` | Dinomaly `518px` | BF16 AMP | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Tier 3: `[Web Lab RTX 4000 Pro]` | Dinomaly `784px` | BF16 AMP | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Tier 3: `[Web Lab RTX 4000 Pro]` | U-Net++ `512px` / `1024px` | BF16 AMP | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |

#### Bảng 3.2 — Video Inference Latency & Throughput (`Controlled Conveyor Video 1080p @ 30 FPS`)

| Tầng Phần cứng | Pipeline (Stage 1 + Stage 2) | Precision | P50 Latency (ms) | P95 Latency (ms) | P99 Latency (ms) | Batch=1 FPS | Batch=8 FPS | CPU Decode (ms) | GPU Forward (ms) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Tier 1: `[Verified CPU]` | Dinomaly `518px` + Stage 2 | FP32 | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Tier 2: `[Consumer GPU]` | Dinomaly `518px` + Stage 2 | FP16/BF16 | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Tier 3: `[Web Lab RTX 4000 Pro]` | Dinomaly `518px` + Stage 2 | BF16 AMP | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| Tier 3: `[Web Lab RTX 4000 Pro]` | EfficientAD-M `512px` + Stage 2 | BF16 AMP | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |

---

## 4. Đặc Tả Trình Xem Kiểm Định Công Nghiệp Tối Giản (D6: PA1 — Layer 2 Connected to Jupyter)

Trình xem kiểm định (**Industrial AOI Inspection Viewer**) được thiết kế tối giản tuyệt đối để **bổ trợ trực quan cho Web Lab Jupyter** mà không biến dự án thành một ứng dụng web cồng kềnh.

### 4.1 Kiến trúc Kỹ thuật Gọn nhẹ
* **Backend (`FastAPI` + `PyTorch` Runtime trên chính máy Web Lab):**
  * Endpoint nạp checkpoint trực tiếp từ thư mục `artifacts/checkpoints/<run_id>/` (đọc và xác thực `checkpoint_meta.json` + SHA-256).
  * Endpoint mở video (`controlled_conveyor_24units.mp4` hoặc clip `MMVIAD`) và tùy chọn `ground_truth_timeline.json`.
  * Suy luận trực tiếp theo `frame_index` (hoặc chạy batch toàn video lưu cache kết quả suy luận thật theo từng `checkpoint_sha256` để hỗ trợ Play/Pause/Seek/Step tức thì ở 30 FPS mà không phải chạy lại từng frame khi tua ngược!).
  * Endpoint Export xuất trực tiếp từ kết quả suy luận thật: `annotated_inspection.mp4`, `inspection_report.csv`, `inspection_log.json`, và ảnh cắt vùng lỗi độ phân giải gốc (`defect_snapshots/*.png`).
* **Frontend (`React + TypeScript + HTML5 Canvas` — chỉ gồm đúng 2 Chế độ Xem):**
  1. **Chế độ 1 — Primary AOI Inspection View:**
     * *Top Status Bar (48px):* `Station: AOI-PCBA-01` | `Video Source & Category Badge` | `Checkpoint ID + SHA-256 (từ Jupyter)` | `Active Device (từ PyTorch)` | `Threshold` | `Status (IDLE / RUNNING / PAUSED)`.
     * *Center Inspection Canvas (~66%):* Khung hình PCBA nguyên vẹn độ phân giải cao. Lớp vẽ vector tách rời (HTML5 Canvas) chỉ vẽ **đường bao mảnh `2px` ngoài mép vùng lỗi** (nhãn chữ đặt cách ngoài vùng lỗi, tuyệt đối không che pixel lỗi). Các nút bật/tắt độc lập: `Contour`, `BBox`, `Heatmap (thanh độ mờ 0–40%, mặc định tắt)`, `Ground Truth Overlay`.
     * *ROI 4× Magnifier Strip:* Khi có lỗi (hoặc click 1 dòng trong Defect List), hiện song song 2 ô phóng đại 4×: `[Raw Unmodified Crop]` kế bên `[Localized Defect Mask]` — vũ khí trực quan số 1 cho kịch bản **E1**!
     * *Right Telemetry Panel (~34%):*
       * Thẻ đơn vị hiện tại: `Product ID`, `Inspection Result` (`PASS` / `FAIL`), `Confidence`, `Anomaly Score / Threshold`, `Processing Time (ms)`, `Ground Truth` (`TP / TN / FP / FN` nếu nạp tệp GT; hiện `N/A` nếu không có GT).
       * Bảng `Defect List` cho bo mạch hiện tại: `#`, `Defect Type` (kể cả `UNKNOWN_DEFECT`), `Defect Location (x, y, w, h)`, `Area (px / %)`, `Confidence`.
       * Dải thống kê phiên thực đo: `Inspected`, `Pass`, `Fail`, `Defect Rate (%)`, `Avg Processing Time`, `Throughput (FPS)`, và (khi có GT) `Recall`, `False Negatives`, `False Positives`.
       * Nhật ký `Inspection Log` lọc theo `All / Fail Only / False Negatives` — click vào bất kỳ `Product ID` nào lập tức nhảy đúng `trigger_frame` của sản phẩm đó!
     * *Bottom Transport Bar:* `Play/Pause`, `Step -1f / +1f`, `Speed (0.25× / 0.5× / 1×)`, thanh Seek có vạch sự kiện màu `PASS` / `FAIL` theo 24 sản phẩm, nút `Export CSV / JSON / Annotated MP4`.
     * *Footer Attribution Strip (nhỏ gọn 24px):* Tự động đọc và hiển thị nguồn dữ liệu + license từ `checkpoint_meta.json` và `ground_truth_timeline.json` (VD: `Dataset: VisA PCBA (Amazon Science, CC BY 4.0) | Controlled Held-Out Test Video`).
  2. **Chế độ 2 — Side-by-Side Checkpoint Compare View (Phục vụ trực tiếp cao trào E1 & E2):**
     * Chọn 2 checkpoint thật vừa huấn luyện trong Jupyter đặt song song trên **cùng 1 `frame_index` đồng bộ tuyệt đối**:
       * *Kịch bản E1 Compare:* Trái = `dinomaly_224px` (`PASS — FN` bỏ sót lỗi nhỏ) | Phải = `dinomaly_518px` (`FAIL — TP` khoanh trúng + phóng đại 4×).
       * *Kịch bản E2 Compare:* Trái = `unetpp_closedset_512px` (`PASS — FN` bỏ sót lỗi Zero-Day) | Phải = `dinomaly_518px + Stage 2` (`FAIL — UNKNOWN_DEFECT — TP`).

### 4.2 Bộ Kiểm Duyệt Bắt Buộc Cho UI/UX (Industrial QC QA Gate)
* **Danh sách từ ngữ cấm tuyệt đối (CI String Lint):** Không tồn tại bất kỳ chuỗi nào trong tập `["AI is thinking", "AI magic", "Smart AI", "Powered by AI", "AI analyzing", "Welcome to AI", "Intelligence detected", "Neural Engine", "Deep Learning Magic"]`.
* **Kiểm thử Trạng thái Trống (Empty State Check):** Khi mới mở Viewer và chưa load video/checkpoint, 100% ô chỉ số hiển thị `—` và trạng thái `IDLE — LOAD CHECKPOINT AND TEST VIDEO`; **0 số liệu mẫu, 0 biểu đồ giả**.
* **Kiểm thử Non-Occlusion:** Xác nhận nhãn chữ và đường bao không che đè lên bất kỳ pixel nào thuộc vùng mask lỗi thật.
* **Hệ nhãn kỹ thuật duy nhất được phép:** `Product ID`, `Inspection Result`, `Defect Type`, `Defect Location`, `Defect Area`, `Confidence`, `Anomaly Score`, `Threshold`, `Processing Time`, `Throughput`, `Pass`, `Fail`, `Defect Rate`, `Ground Truth`, `Match Status`, `Model Checkpoint`, `Device`, `Source Attribution`.

---

## 5. Cổng Nghiệm Thu Hệ Thống Test, Video & Viewer (Test Exit Gates)

1. **`Gate V1 — Single-Pass Integrity`:** `eval_locked_test.json` được tính 1 lần duy nhất bằng ngưỡng cố định từ Validation, kèm bảng ma trận E1, E2 và báo cáo Error Analysis đầy đủ 100% FN.
2. **`Gate V2 — Video GT Exactness`:** Video băng chuyền 72s (24 bo mạch) xác minh 0% trùng lặp với Train/Val; vẽ thử GT mask từ `ground_truth_timeline.json` lên đúng `trigger_frame` của cả 24 bo mạch khớp tuyệt đối không lệch pixel.
3. **`Gate V3 — OOD Video Honesty`:** Clip MMVIAD chạy trơn tru và hiển thị đúng nhãn `OOD MULTI-VIEW VIDEO TEST (MMVIAD, CC BY 4.0)` mà không bịa pixel GT.
4. **`Gate V4 — Fair 3-Tier Benchmark`:** Đầy đủ dữ liệu đo thật trên CPU-only, Consumer GPU (hoặc ghi chú rõ VRAM Ceiling nếu chưa có máy 8 GB), và Web Lab RTX 4000 Pro với báo cáo kiểm soát anti-bias.
5. **`Gate V5 — Industrial UI Audit`:** Pass 100% kiểm tra cấm chữ AI trang trí, kiểm tra Empty State, kiểm tra liên kết SHA-256 thật từ checkpoint Jupyter, và kiểm tra chức năng Play/Pause/Seek/Step/Compare/Export.
