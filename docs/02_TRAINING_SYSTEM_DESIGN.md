# 02 — TRAINING SYSTEM DESIGN SPECIFICATION (WEB LAB DIRECT EXECUTION)

**Parent Architecture:** [01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md](./01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md)  
**Target Execution Environment:** Máy chủ **Web Lab** (Linux / JupyterLab + GPU NVIDIA RTX 4000 Pro — tự động phát hiện & xác minh cấu hình thực tại thời điểm chạy)  
**Supported Scenarios:** E1 (*Resolution Blindspot & VRAM Wall*) + E2 (*Zero-Day Unseen Defect Trap*) + D4 (*3 Architecture Families*)  
**Status:** Design Specification Only — No Code Implemented Yet

---

## 1. Pre-Flight Web Lab Hardware & Environment Gate (`NB00`)

Vì tên gọi *"NVIDIA RTX 4000 Pro"* có thể tương ứng với nhiều biến thể thực tế khi thuê máy chủ, mọi phiên huấn luyện trên Web Lab bắt buộc khởi đầu bằng cổng kiểm tra tự động `NB00_env_hardware_gate.ipynb` (không chạy train nếu cổng này thất bại):

### 1.1 Quy tắc tự động nhận diện GPU & Chọn Profile VRAM
| Biến thể GPU có thể gặp trên Web Lab | VRAM dự kiến | Kiến trúc / Tensor Core | Profile tự động nạp | Cấu hình `Dinomaly` @ `518px` | Cấu hình `Dinomaly` @ `784px` (Stress E1) |
|---|---|---|---|---|---|
| **NVIDIA RTX PRO 4000 Blackwell** *(FH / SFF)* | **24 GB GDDR7 ECC** | Blackwell (`sm_120`, BF16/FP8/FP4) | `profile_24gb.yaml` | `batch=16`, `accum=1`, `bf16` | `batch=8`, `accum=2`, `bf16` |
| **NVIDIA RTX 4000 Ada Generation** | **20 GB GDDR6** | Ada (`sm_89`, BF16/FP8) | `profile_20gb.yaml` | `batch=16`, `accum=1`, `bf16` | `batch=4`, `accum=4`, `bf16` |
| **NVIDIA RTX A4000** *(cảnh báo nếu nhà cung cấp giao bản này)* | **16 GB GDDR6** | Ampere (`sm_86`, BF16/TF32) | `profile_16gb.yaml` | `batch=8`, `accum=2`, `bf16` | `batch=2`, `accum=8`, `bf16` + grad ckpt |
| **Quadro RTX 4000** *(Turing 8 GB — DỪNG & BÁO LỖI)* | **8 GB GDDR6** | Turing (`sm_75`, không hỗ trợ native BF16) | **ABORT — Sai hạng phần cứng** | Không đủ đạt mục tiêu VRAM Wall so với laptop 8 GB | Không khuyến nghị tiếp tục kịch bản D5 |

### 1.2 Các kiểm tra bắt buộc tại `NB00`
1. **GPU & Driver Verification:** Thực thi `nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version,compute_cap,power.limit --format=csv` và ghi nhận `torch.__version__`, `torch.version.cuda`, `torch.cuda.is_available()`.
2. **Kernel & Precision Sanity Test:** Chạy 1 phép nhân ma trận `BF16` + 1 phép `F.scaled_dot_product_attention` (SDPA/FlashAttention) trên CUDA để đảm bảo không gặp lỗi thiếu binary kernel (`sm_120` hoặc `sm_89`) trước khi tải dữ liệu.
3. **Storage & DataLoader I/O Sanity Check:** Đo tốc độ đọc ngẫu nhiên 200 ảnh PNG/JPG tại thư mục mount dữ liệu trên Web Lab (`MB/s` và `images/sec` với `num_workers = 0, 2, 4, 8`) để phát hiện sớm nút thắt ổ mạng NFS trước khi benchmark.
4. **System RAM & CPU Core Count:** Ghi rõ số lõi CPU vật lý (`logical=False`) và tổng RAM hệ thống vào `artifacts/env/weblab_hardware_profile.json`.

---

## 2. Thiết Kế Dữ Liệu Huấn Luyện & Chia Tập Chống Rò Rỉ (`NB01`)

### 2.1 Cấu trúc Nguồn Dữ liệu Chính: VisA PCBA (`pcb1`–`pcb4`)
* **Nguồn chính thức:** Amazon Science `spot-diff` ([github.com/amazon-science/spot-diff](https://github.com/amazon-science/spot-diff)), gói `VisA_20220922.tar` (~1.92 GB, **CC BY 4.0**).
* **Tổng số mẫu đã xác minh:** **4,416 ảnh RGB** độ phân giải gốc ~1280px+ gồm **4,016 ảnh đạt chuẩn (Normal/OK)** và **400 ảnh lỗi (Anomalous/NG)** có mask pixel nhị phân (`.png`) và nhãn loại lỗi trong `image_anno.csv`:
  * `pcb1`: `1,004 OK` | `100 NG` (`bent`, `melt`, `scratch`, `missing`)
  * `pcb2`: `1,001 OK` | `100 NG` (`bent`, `melt`, `scratch`, `missing`)
  * `pcb3`: `1,006 OK` | `100 NG` (`bent`, `melt`, `scratch`, `missing`)
  * `pcb4`: `1,005 OK` | `100 NG` (`burnt`, `scratch`, `missing`, `damage`, `extra`, `wrong place`, `dirt`)

### 2.2 Quy trình Kiểm toán & Chống Rò Rỉ 3 Tầng (Thực thi tự động trước khi chia tập)
1. **Kiểm tra toàn vẹn ảnh & mask:** Xác minh đọc thành công 100% ảnh, không file hỏng; mọi ảnh `NG` đều có mask khớp kích thước `(H, W)` và số pixel lỗi $> 0$; mọi ảnh `OK` đều có 0 pixel lỗi.
2. **Phân cụm chống rò rỉ (Leakage Grouping):**
   * *Tầng 1:* SHA-256 hash lọc trùng tuyệt đối.
   * *Tầng 2:* Perceptual Hash (`pHash` + `dHash` 64-bit, Hamming $\le 4$) gom các ảnh gần trùng lặp vào cùng 1 `group_id`.
   * *Tầng 3:* Embedding cosine similarity (`DINOv2-ViT-B/14` pretrained đóng băng) — rà soát mọi cặp có $\cos \ge 0.985$ trong cùng họ `pcb` để tránh 2 góc chụp/lần chụp của cùng 1 bo mạch lỗi rơi sang 2 tập khác nhau.
3. **Phân tầng kích thước lỗi (Defect Area Profiling — Phục vụ trực tiếp E1):**
   Tính tỷ lệ diện tích lỗi $r_{\text{area}} = \frac{\sum \text{mask}}{H \times W}$ và gán nhãn 4 mức:
   * `MICRO`: $r_{\text{area}} < 0.1\%$ *(nhóm trọng tâm của E1 — dễ mất dấu ở `224px`)*
   * `SMALL`: $0.1\% \le r_{\text{area}} < 0.5\%$
   * `MEDIUM`: $0.5\% \le r_{\text{area}} < 2.0\%$
   * `LARGE`: $r_{\text{area}} \ge 2.0\%$

### 2.3 Chiến Lược Chia Tập Thống Nhất Cho Cả E1 & E2 (Single Unified Anti-Leakage Split)

Để **cả 3 họ mô hình** (Open-Set `PatchCore` / `Dinomaly` / `EfficientAD-M` và Closed-Set `U-Net++` / `RT-DETR`) cùng được đánh giá **công bằng tuyệt đối trên duy nhất 1 `Locked Test Set`**, toàn bộ 4,416 ảnh VisA PCBA được phân tách thành 4 phân vùng không giao nhau (`Disjoint Partitions`):

```mermaid
flowchart LR
    ALL["VisA PCBA (4,416 RGB Images: 4,016 OK + 400 NG)"] --> OK["4,016 Normal (OK)"]
    ALL --> NG["400 Anomalous (NG)"]

    OK --> T_OK["Train_OK: 3,216 (~804/board)"]
    OK --> V_OK["Val_OK: 400 (100/board)"]
    OK --> L_OK["Locked_Test_OK: 400 (100/board)"]

    NG --> KNOWN["Known Defect Classes (~320-340 imgs)"]
    NG --> ZERODAY["Zero-Day Held-Out Classes (~60-80 imgs)"]

    KNOWN --> T_NG["Train_Known_NG: ~160-180 (Closed-Set & Stage-2 ONLY)"]
    KNOWN --> V_NG["Val_Known_NG: ~60 (Threshold Calibration ONLY)"]
    KNOWN --> L_KNG["Locked_Test_Known_NG: ~100 (Unseen Boards, Known Types)"]

    ZERODAY --> L_ZNG["Locked_Test_ZeroDay_NG: 100% Held-Out Classes (NEVER in Train or Val!)"]
```

#### Quy tắc gán lớp lỗi "Zero-Day Held-Out" cho E2 *(xác minh số đếm chính xác từ `image_anno.csv` tại `NB01`)*:
* **Lớp lỗi giữ lại làm Zero-Day (Unseen Classes — 0 mẫu trong Train & Val của Closed-Set):**
  * Trên `pcb1`, `pcb2`, `pcb3`: Giữ lại toàn bộ **`melt`** (hoặc lớp có đủ ~15–25 ảnh/bo sau khi audit `image_anno.csv`) làm lớp Zero-Day; giữ lại `bent`, `scratch`, `missing` làm **Known Classes**.
  * Trên `pcb4`: Giữ lại toàn bộ **`burnt`** và **`extra`** làm lớp Zero-Day; giữ lại `scratch`, `missing`, `damage`, `wrong place`, `dirt` làm **Known Classes**.
  * *Ràng buộc kiểm toán tại `NB01`:* Tổng số mẫu `Locked_Test_ZeroDay_NG` phải đạt khoảng **60–80 ảnh** (15–20% tổng số ảnh lỗi) để đánh giá `Zero-Day Recall` có ý nghĩa thống kê, đồng thời giữ đủ ~160–180 ảnh `Train_Known_NG` cho bộ Closed-Set học tốt các lớp đã biết!

#### Ma trận quyền truy cập dữ liệu theo từng mô hình (Chống gian lận thực nghiệm):

| Mô hình / Nhánh | `Train_OK` (3,216) | `Train_Known_NG` (~170) | `Val` (400 OK + ~60 Known NG) | `Locked_Test` (400 OK + ~100 Known + ~70 Zero-Day) |
|---|---|---|---|---|
| **PatchCore** (Baseline Open-Set) | **Train (Memory Bank)** | ❌ Không dùng | Hiệu chuẩn $\tau^*$ & chọn tham số | **Chấm điểm 1 lần duy nhất** |
| **Dinomaly** (Core Open-Set — 4 mức Res) | **Train (Normal-Only)** | ❌ Không dùng | Hiệu chuẩn $\tau^*$ & Early Stopping | **Chấm điểm 1 lần duy nhất** |
| **EfficientAD-M** (Fast Open-Set — Tùy chọn) | **Train (Normal-Only)** | ❌ Không dùng | Hiệu chuẩn $\tau^*$ & Early Stopping | **Chấm điểm 1 lần duy nhất** |
| **Stage-2 ROI Classifier (`ConvNeXt-S`)** | Crop nền giả/OK | **Train (Known Classes)** | **Temperature Scaling** + ngưỡng $\tau_{\text{cls}}$ cho `UNKNOWN_DEFECT` | **Chấm điểm 1 lần duy nhất** |
| **U-Net++ / RT-DETR** (Closed-Set Comparator) | **Train (Negative/OK)** | **Train (Known Masks/Boxes)** | Early Stopping & chọn ngưỡng $\tau^*$ | **Chấm điểm 1 lần duy nhất** |

* **Chế độ đối chiếu chuẩn bài báo (Academic Parity Check):** Bên cạnh split chính thức cho E1+E2 ở trên, `NB01` sinh thêm tham chiếu `visa_1cls_official.json` theo đúng `split_csv/1cls.csv` của Amazon Science để học viên đối chiếu kết quả Dinomaly/PatchCore với số liệu công bố trong bài báo gốc.
* **Tùy chọn bổ trợ Real-IAD (`pcb`) cho bài tập nâng cao / tăng cường Stage-2:** Nếu muốn mở rộng số lượng mẫu huấn luyện có giám sát cho bài tập khóa học (Stage-2 phân loại 8 mã lỗi `AK`–`ZW` hoặc tăng dữ liệu train cho Closed-Set), hệ thống hỗ trợ nạp thêm nhánh `pcb` của **Real-IAD** (chia cứng theo `physical_sample_id` across 5 góc `C1`–`C5` và ghi rõ nguồn *Wang et al., CVPR 2024, CC BY-NC-SA 4.0*) nhưng **tuyệt đối tách riêng khỏi phép đo E2 thuần trên VisA** để giữ thí nghiệm so sánh sạch sẽ.

---

## 3. Thiết Kế Huấn Luyện Chi Tiết Cho 3 Họ Kiến Trúc (D4)

### 3.1 Họ Kiến Trúc 1 — PatchCore Baseline (`NB02` — Phần A)
* **Vai trò:** Baseline nhập môn để học viên mới chạy ra bản đồ định vị lỗi thật ngay buổi đầu và làm mốc tham chiếu cổ điển.
* **Cấu hình kỹ thuật:**
  * Backbone: `WideResNet-50-2` pretrained ImageNet (đóng băng hoàn toàn), trích đặc trưng cục bộ từ `layer2` và `layer3`, làm mượt neighborhood `3×3` avg pooling.
  * Coreset Subsampling: Greedy K-Center Coreset (`10%` patch bank, so sánh thêm `1%` để học viên thấy đánh đổi Memory vs Accuracy).
  * Nearest-Neighbor Search: **Faiss GPU (`IndexFlatL2`)** trên RTX 4000 Pro (so sánh trực tiếp tốc độ với Faiss CPU trong `NB04`).
  * Độ phân giải: `256×256` (nhanh) và `512×512` (so sánh độ phình RAM/VRAM của Memory Bank theo độ phân giải!).
  * Chế độ huấn luyện: Per-board (`pcb1`–`pcb4`) và Unified (cho học viên thấy hạn chế phình Memory Bank của PatchCore khi gộp nhiều loại bo mạch — tạo động lực chuyển sang **Dinomaly**!).

### 3.2 Họ Kiến Trúc 2 — Core Open-Set Engine: Dinomaly (`DINOv2-ViT-B/14` Unified) & EfficientAD-M (`NB02` — Phần B)

Đây là **trái tim kỹ thuật của Kịch bản E1 + E2**, bám sát chuẩn CVPR 2025 (`guojiajeremy/Dinomaly`):

#### A. Dinomaly Unified Multi-Class (1 trọng số duy nhất cho cả `pcb1`–`pcb4`)
* **Kiến trúc:**
  * **Encoder (Frozen):** `DINOv2-ViT-B/14` (Register tokens / `vit_base_patch14_dinov2`, đóng băng trọng số) trích xuất 8 tầng đặc trưng giữa (layer 3–10) gộp thành 2 nhóm ngữ nghĩa thấp-trung và trung-cao.
  * **Noisy Bottleneck:** Linear projection + Dropout mạnh (`p=0.3`) chống hiện tượng "identity mapping" (mô hình chép lại cả vết lỗi thay vì tái tạo lại hình ảnh bình thường!).
  * **Decoder (Trainable):** 8 khối Transformer Decoder chuẩn có `Linear Attention` / `SDPA`, tối ưu bằng **Cosine Distance Reconstruction Loss với Loose Constraint + Hard Mining** (tập trung gradient vào top 10% patch có sai lệch tái tạo lớn nhất).
* **Thang Độ Phân Giải Thực Nghiệm E1 (Patch-14 Aligned Ladder):**

| Mức E1 | Resize → Center Crop | Lưới Patch (`÷14`) | Số Token ($N$) | Tỷ lệ mật độ patch so với mức 1 | Vai trò trong kịch bản E1 |
|---|---|---:|---:|---:|---|
| **L1 — Low-Res (Blindspot)** | `R256 → C224` | `16 × 16` | `256` | `1.0×` | Chạy được trên laptop yếu / CPU; **bỏ sót lỗi `MICRO <0.1%`** |
| **L2 — Paper Standard** | `R448 → C392` | `28 × 28` | `784` | `3.06×` | Mốc chuẩn bài báo CVPR 2025 (`dinomaly_visa_uni`) |
| **L3 — Web Lab Core** | `R560 → C518` | `37 × 37` | `1,369` | `5.35×` | Cấu hình sản xuất tối ưu trên RTX 4000 Pro — bắt sắc nét lỗi siêu nhỏ |
| **L4 — VRAM Stress Tier** | `R840 → C784` | `56 × 56` | `3,136` | `12.25×` | Phô diễn tường OOM của GPU laptop 6–8 GB vs 20–24 GB VRAM Web Lab |

* **Siêu tham số chuẩn hóa:**
  * Precision: **`torch.amp.autocast('cuda', dtype=torch.bfloat16)`** (không cần `GradScaler`, tránh tràn số NaN trên ViT Attention); chạy riêng 1 nhánh `FP32` để benchmark công bằng tại `NB04`.
  * Optimizer: `StableAdamW` / `AdamW` (`lr=2e-3` cho Bottleneck + Decoder, `weight_decay=1e-4`, `betas=(0.9, 0.999)`).
  * LR Schedule: Linear warmup `100` iterations → Cosine decay đến `1e-5`.
  * Training Budget: `10,000` iterations (effective `batch_size=16`, tương đương ~50 epochs trên 3,216 ảnh `Train_OK`); kiểm tra Validation `AUPRO` mỗi `1,000` iterations để lưu `best_localization.pt` và `best_safety.pt`.
  * **Industrial-Safe Augmentation (bảo toàn cấu trúc PCB):** Không dùng `RandomHorizontalFlip` hay `RandomCrop` lớn làm xáo trộn bố cục chuẩn bo mạch; chỉ dùng `ColorJitter(brightness=0.06, contrast=0.06)`, xoay nhẹ `±2°`, dịch chuyển nhẹ `±1.5%`, Gaussian noise cảm biến rất nhẹ ($\sigma \le 0.01$).

#### B. Tùy chọn Speed Baseline — EfficientAD-M
* **Cấu hình:** Kiến trúc Patch Description Network (`PDN-Medium`, Student-Teacher bất đối xứng + Autoencoder) ở `512×512`, `bfloat16` AMP, `Adam (lr=1e-4)`, `25,000` iterations.
* **Mục đích:** Cung cấp đường đối chứng tốc độ siêu cao (~200+ FPS inference) cho học viên cấp nâng cao thấy đánh đổi **Latency vs Micro-Defect Accuracy** so với `Dinomaly`.

#### C. Stage-2 Calibrated ROI Defect Classifier + Open-Set Reject Gate (`UNKNOWN_DEFECT`)
* **Đầu vào:** Chỉ kích hoạt khi Stage 1 (`Dinomaly`) đánh dấu vùng bất thường (`anomaly_score >= tau_pass_fail`). Cắt **cặp ROI đa tỷ lệ** (`224×224`, 6 kênh ghép từ Tight Defect Crop + 2× Context Crop) từ mỗi thành phần liên thông (connected component).
* **Backbone:** `ConvNeXt-Small` (pretrained ImageNet) huấn luyện trên các crop từ `Train_Known_NG` (cân bằng lớp bằng `WeightedRandomSampler` + **Class-Balanced Focal Loss $\gamma=2.0$** + Label Smoothing `0.05` + xoay 90°/180°/270° hợp lệ trên crop cục bộ).
* **Hiệu chuẩn xác suất & Cổng từ chối Open-Set (Calibration trên `Val` ONLY):**
  1. Fit tham số nhiệt độ $T > 0$ (**Temperature Scaling**) tối thiểu hóa NLL trên `Val_Known_NG` để `Confidence` phản ánh xác suất thực (giảm ECE).
  2. Chốt ngưỡng $\tau_{\text{cls}}$ (và tùy chọn **Energy Score / Max-Logit threshold**) trên `Val_Known_NG`: bất kỳ vùng lỗi nào có xác suất sau hiệu chuẩn $< \tau_{\text{cls}}$ (ví dụ một vết cháy hoặc dị vật Zero-Day chưa từng học!) lập tức được gắn nhãn **`UNKNOWN_DEFECT`** thay vì ép đoán sai tên lớp!

---

### 3.3 Họ Kiến Trúc 3 — Closed-Set Supervised Comparator (`NB03` — Trái tim của E2)

Để thí nghiệm E2 (*Zero-Day Defect Trap*) **trung thực 100% và thuyết phục người đã học AI**, mô hình Closed-Set phải được huấn luyện **tốt nhất có thể trên các lớp Known Defects** (tuyệt đối không cố tình làm yếu đi để Open-Set thắng!):

* **Kiến trúc Chính (Supervised Pixel Segmentation):** **U-Net++ với Encoder `ConvNeXt-Small`** (từ `segmentation_models_pytorch` / `timm`), đầu vào **`512×512`** (và stress test `1024×1024` cho E1/D5).
  * **Tại sao chọn U-Net++ làm Closed-Set Comparator chính (không mặc định YOLO)?** Vì U-Net++ xuất ra **pixel mask cùng cấp độ với Dinomaly**, giúp so sánh **táo-với-táo** cả `AUPRO`, `mIoU`, `FNR` và trực quan hóa trên cùng một mặt bằng — không thể bị đổ lỗi rằng *"YOLO thua vì chỉ có bounding box"*.
  * **Chiến lược chống mất cân bằng (do `3,216 OK` vs `~170 Known NG`):**
    * **Balanced Batch Sampling:** Mỗi batch `16` ảnh gồm `8` ảnh `OK` + `8` ảnh `Known NG` (có Defect-Preserving Augmentations: xoay nhẹ, jitter ánh sáng, và **Copy-Paste Defect Augmentation** chỉ ghép các vết lỗi Known lên các nền `Train_OK` cùng họ bo mạch để tăng gấp 5× độ đa dạng vị trí lỗi *mà không hề rò rỉ dữ liệu Test hay lớp Zero-Day!*).
    * **Loss Function:** `0.5 * Binary/Multi-Class Focal Loss (alpha=0.75, gamma=2.0) + 0.5 * Soft Dice Loss`.
    * **Optimizer:** `AdamW (lr=2e-4 decoder, 5e-5 encoder, wd=1e-2)`, Cosine Annealing, `60` epochs, AMP `bfloat16`, Early Stopping theo `Val Known-Defect mIoU / Dice`.
* **Kiến trúc Đối chứng Phụ (Supervised Object Detection — Tùy chọn nâng cao):** **RT-DETR-L** (chuyển Connected Components của mask `Train_Known_NG` thành bounding boxes chuẩn xác, đầu vào `640×640` / `1024×1024`) để học viên thấy thêm sự khác biệt giữa **Transformer Object Detector** vs **Pixel Segmentation** vs **Open-Set Anomaly Localization**.

---

## 4. Kỹ Thuật Huấn Luyện, Telemetry & Tái Lập (PyTorch Engineering Standards)

### 4.1 Ngăn ngừa Nút Thắt Dữ Liệu (DataLoader Engineering trên Web Lab)
* Cấu hình chuẩn cho mọi vòng train PyTorch:
  * `num_workers = min(8, physical_cores // 2)` (tinh chỉnh dựa trên kết quả đo `NB00`).
  * `pin_memory = True`, `persistent_workers = True`, `prefetch_factor = 2`.
  * Giải mã ảnh tối ưu (OpenCV/TurboJPEG hoặc pre-decoded cache tại `/dev/shm` hoặc NVMe local nếu đủ dung lượng — toàn bộ 4,416 ảnh VisA PCB chỉ ~0.8–1.0 GB nén nên đọc cực nhanh từ SSD NVMe!).
* **Bóc tách thời gian mỗi step:** Ghi riêng `data_load_ms` vs `gpu_compute_ms` vào log để học viên tự kiểm tra trực tiếp `GPU Util` không bị "đói dữ liệu".

### 4.2 Cấu trúc Checkpointing, Logging & Reproducibility
* **Ghi log tự động cho mỗi run (`artifacts/runs/<run_id>/`):**
  * `config_resolved.yaml`: Toàn bộ siêu tham số thực chạy.
  * `metrics.jsonl`: Mỗi epoch/eval ghi `step`, `train_loss`, `val_aupro`, `val_i_auroc`, `val_fnr_at_tau`, `val_fpr_at_tau`, `epoch_time_s`, `data_time_s`, `compute_time_s`, `images_per_sec`, `peak_vram_mib`, `gpu_util_avg_pct`, `ram_rss_gb`.
  * **TensorBoard / MLflow cục bộ** (nhúng xem trực tiếp trong tab Web Lab JupyterLab).
* **Quy tắc lưu Checkpoint:**
  * `best_safety.pt`: Checkpoint tối ưu nhất cho tiêu chí an toàn nhà máy (`FPR` thấp nhất tại `Val Recall >= 98%` hoặc tổng chi phí `20*FN + 1*FP` thấp nhất).
  * `best_localization.pt`: Checkpoint đạt `Val AUPRO@0.30` (Open-Set) hoặc `Val mIoU` (Closed-Set) cao nhất.
  * `last.pt`: Lưu đầy đủ `model`, `optimizer`, `scheduler`, `rng_state` cho cơ chế Resume khi đứt kết nối.
  * Kèm bắt buộc tệp `checkpoint_meta.json` (theo đúng schema Mục 5.1 của Tài liệu 01).
* **Deterministic Reproducibility:**
  * Seed cố định `42` cho `random`, `numpy`, `torch`, `torch.cuda` và `worker_init_fn` của DataLoader.
  * Xuất tệp `env_freeze.txt` (`pip freeze`, `nvidia-smi` output, git commit hash) kèm mỗi đợt huấn luyện chính thức.

---

## 5. Cổng Nghiệm Thu Hệ Thống Training (Training Exit Gates)

Trước khi chuyển checkpoint sang Hệ thống Test & Video (Tài liệu 03), toàn bộ các điều kiện sau phải đạt `PASS`:
1. **`Gate T1 — Hardware Logged`:** `weblab_hardware_profile.json` ghi nhận thành công GPU thật, VRAM thật, CUDA & BF16 hoạt động.
2. **`Gate T2 — Zero Leakage Proven`:** `audit_dataset.py` khẳng định `0` giao nhau giữa `Train`, `Val` và `Locked Test` ở cả 3 cấp (`file_hash`, `pHash_cluster`, `embedding_cluster`) và `0` mẫu Zero-Day lọt vào `Train_Known_NG` / `Val`.
3. **`Gate T3 — Resolution Ladder Trained`:** Có đủ các checkpoint Dinomaly tại tối thiểu 3 mức độ phân giải (`224px`, `392px`, `518px` — cộng `784px` nếu VRAM ≥ 20 GB) với `checkpoint_meta.json` hợp lệ.
4. **`Gate T4 — Fair Closed-Set Baseline`:** `U-Net++` đạt hiệu năng tốt trên `Val_Known_NG` (chứng minh không cố tình làm yếu đối thủ trước khi đánh giá Zero-Day ở E2).
5. **`Gate T5 — Frozen Calibration`:** Mọi ngưỡng $\tau_{\text{PASS/FAIL}}$, $\tau_{\text{pixel}}$ và $\tau_{\text{cls}}$ đều đã chốt cố định từ `Validation Set` và ghi cứng vào `checkpoint_meta.json` **trước khi chạm vào `Locked Test Set`**.
