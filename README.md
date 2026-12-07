# Industrial Visual Defect Detection × Web Lab

Hệ thống thực nghiệm và kiểm định quang học tự động (**PCBA Automated Optical Inspection — AOI**) được thiết kế chạy trực tiếp trên **Web Lab (JupyterLab + GPU NVIDIA RTX 4000 Pro)**, kết hợp **Trình xem Kiểm định Công nghiệp tối giản (Industrial AOI Inspection Viewer)** nạp trực tiếp checkpoint thật xuất ra từ Jupyter.

## 1. Kịch bản Thực nghiệm Cốt lõi (Đã chốt D1–D6)
* **E1 — Điểm mù Độ phân giải & Bức tường VRAM:** Huấn luyện **Dinomaly (`DINOv2-ViT-B/14` Unified)** qua 4 bậc độ phân giải chia hết cho patch-14 (`224×224` → `392×392` → `518×518` → `784×784`) trên **VisA PCBA (`pcb1`–`pcb4`)**, chứng minh trực quan mối liên hệ giữa VRAM, độ phân giải và khả năng bắt lỗi siêu nhỏ (`<0.1%` diện tích ảnh).
* **E2 — Cạm bẫy Lỗi Chưa Từng Thấy (Zero-Day Defect Trap):** Đối chứng công bằng giữa **Closed-Set Supervised (`U-Net++ ConvNeXt-Small`)** và **Open-Set Hybrid (`Dinomaly` + `Stage-2 ConvNeXt-Small ROI Classifier` có cổng `UNKNOWN_DEFECT`)** trên cùng một tập `Locked Test Set` chứa các lớp lỗi hoàn toàn chưa xuất hiện trong Train/Val.
* **Benchmark Công bằng 3 Tầng Phần cứng (`NB04`):** CPU-only (đủ lõi vật lý) vs Laptop GPU phổ thông (`6–8 GB VRAM`, bộc lộ tường OOM) vs **Web Lab NVIDIA RTX 4000 Pro** (xác minh phần cứng thực bằng `nvidia-smi`).
* **Video Kiểm thử 100% Từ Nguồn Công Khai:**
  * *Tuyến A:* **Controlled Conveyor Test Video** (`1080p`, `30 FPS`, `72s`, `24 bo mạch` dựng 100% từ `Locked Test Set` kèm `ground_truth_timeline.json` chính xác từng pixel/frame).
  * *Tuyến B:* Clip **MMVIAD** (`Georgekeepmoving/MMVIAD`, CC BY 4.0) gắn nhãn minh bạch `OOD MULTI-VIEW VIDEO TEST`.

## 2. Nguồn Dữ Liệu & Ghi Nhận Bản Quyền (Source Attribution)
* **VisA Dataset (Chính thức — `pcb1`–`pcb4`, 4,416 ảnh RGB):** Amazon Science ([github.com/amazon-science/spot-diff](https://github.com/amazon-science/spot-diff), AWS S3 `VisA_20220922.tar`), License: **CC BY 4.0**. *Zou et al., ECCV 2022.*
* **MMVIAD Dataset (Video OOD đa góc 3D):** ([github.com/Georgekeepmoving/MMVIAD](https://github.com/Georgekeepmoving/MMVIAD), `arXiv:2605.10833`), License: **CC BY 4.0**. *Zhao et al., 2026.*
* **Real-IAD / MVTec AD / MVTec AD 2 (Tùy chọn mở rộng bài tập):** Ghi rõ nguồn gốc và license `CC BY-NC-SA 4.0` khi kích hoạt.

## 3. Tài Liệu Thiết Kế
* [01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md](./docs/01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md)
* [02_TRAINING_SYSTEM_DESIGN.md](./docs/02_TRAINING_SYSTEM_DESIGN.md)
* [03_TEST_EVALUATION_VIDEO_AND_BENCHMARK_DESIGN.md](./docs/03_TEST_EVALUATION_VIDEO_AND_BENCHMARK_DESIGN.md)

## 4. Khởi chạy Trực tiếp trên Web Lab (Linux / JupyterLab)

```bash
# 1. Cài đặt môi trường trực tiếp trên máy chủ Web Lab
bash scripts/setup_weblab.sh

# 2. Chạy cổng xác minh phần cứng đầu tiên (NB00 / CLI)
python scripts/verify_env.py

# 3. Chạy tuần tự 6 Jupyter Notebooks trong JupyterLab
# notebooks/NB00_env_hardware_gate.ipynb
# notebooks/NB01_data_audit_and_split.ipynb
# notebooks/NB02_train_openset_resolution_ladder.ipynb
# notebooks/NB03_train_closedset_comparator.ipynb
# notebooks/NB04_benchmark_3tier_gpu_vs_cpu.ipynb
# notebooks/NB05_locked_test_eval_and_video_gen.ipynb

# 4. Khởi động Trình xem Kiểm định Công nghiệp (Layer 2 nối với checkpoint Jupyter)
uvicorn app.backend.main:app --host 0.0.0.0 --port 8000
cd app/frontend && npm install && npm run dev
```




## 4.2. Khởi chạy nhanh qua Terminal (từng bước)

```bash
# Bước 0: Lấy code mới nhất & cài môi trường overlay riêng ~/aoi_venv (tránh lỗi /opt/venv chỉ đọc)
git clone https://github.com/tranthaigiabao1708/Cole_Lab.git && cd Cole_Lab
export HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0
bash scripts/setup_weblab.sh
source ~/aoi_venv/bin/activate
python -m pip install -q imageio-ffmpeg

# Bước 1: Kiểm tra phần cứng GPU/VRAM/CPU (tương ứng NB00)
python scripts/verify_env.py

# Bước 2: Tải dữ liệu VisA PCBA & kiểm toán chia tập chống rò rỉ dữ liệu (tương ứng NB01)
python scripts/download_datasets.py --fetch-mmviad
python scripts/audit_dataset.py

# Bước 3: Huấn luyện các mô hình Open-Set trên GPU (tương ứng NB02)
python scripts/train.py --arch patchcore --run-id patchcore_512_unified --crop 512 --batch-size 16 --num-workers 6
python scripts/train.py --arch dinomaly --run-id dinomaly_L1_224 --resize 256 --crop 224 --batch-size 32 --grad-accum 1 --iters 1500 --eval-every 500 --precision bf16 --num-workers 6
python scripts/train.py --arch dinomaly --run-id dinomaly_L3_518 --resize 560 --crop 518 --batch-size 16 --grad-accum 1 --iters 1500 --eval-every 500 --precision bf16 --num-workers 6
python scripts/train.py --arch stage2 --run-id stage2_roi_convnext_s --batch-size 32 --epochs 12 --precision bf16 --num-workers 4

# Bước 4: Huấn luyện mô hình đối chứng Closed-Set U-Net++ (tương ứng NB03)
python scripts/train.py --arch unetpp --run-id unetpp_closedset_512 --crop 512 --batch-size 16 --grad-accum 1 --epochs 6 --precision bf16 --num-workers 6

# Bước 5: Đánh giá 1 lần duy nhất trên Locked Test Set 661 bo mạch (tương ứng NB05 phần 1)
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/patchcore_512_unified
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/dinomaly_L1_224
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/dinomaly_L3_518
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/unetpp_closedset_512

# Bước 6: Đo tốc độ GPU vs CPU & dò ngưỡng tràn VRAM OOM (tương ứng NB04)
python scripts/run_benchmarks.py --device cuda --tier-label weblab_rtx_pro_4000_blackwell --warmup 10 --steps 20 --probe-oom --output artifacts/reports/benchmark_tier3_weblab_gpu.json
python scripts/run_benchmarks.py --device cpu --tier-label tier1_cpu_only --warmup 1 --steps 2 --output artifacts/reports/benchmark_tier1_cpu.json

# Bước 7: Tạo video băng tải đầu vào (24 bo mạch Locked Test) & xuất 3 clip MP4 + 3 ảnh biểu đồ + file ZIP
python scripts/generate_conveyor_video.py
python scripts/build_demo_media_kit.py
```

## 5. Kiểm thử Tự động
```bash
pytest -v tests/
cd app/frontend && npm run build && npm run lint:copy
```

---

## 6. Hướng dẫn Chạy ra Kết quả Cuối cùng (Terminal vs Notebook `NB00` → `NB06`)

Hệ thống hỗ trợ **2 cách chạy độc lập** (chọn 1 trong 2, **không cần chạy lặp lại cả hai**):

### Cách A — Chạy qua Terminal (Khuyên dùng khi cần tạo nhanh toàn bộ kết quả & video demo, ~13–15 phút trên RTX PRO 4000)

Trên một phiên Web Lab mới, chạy **1 lệnh gộp duy nhất** để hoàn tất từ bước cài đặt môi trường đến xuất **3 clip MP4 H.264 1080p + 3 biểu đồ PNG 1080p + gói tải về `artifacts/demo_media_kit.zip`**:

```bash
git clone https://github.com/tranthaigiabao1708/Cole_Lab.git && cd Cole_Lab
bash scripts/run_full_demo_pipeline.sh
```

Nếu cần **chạy lần lượt từng câu lệnh trong Terminal** (ví dụ để quay màn hình hoặc kiểm soát từng giai đoạn), thực hiện đúng theo thứ tự trong [scripts/run_full_demo_pipeline.sh](./scripts/run_full_demo_pipeline.sh):

```bash
# Bước 0: Clone repo, bật kết nối tải pretrained weights và cài môi trường overlay ~/aoi_venv
git clone https://github.com/tranthaigiabao1708/Cole_Lab.git && cd Cole_Lab
export HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0
bash scripts/setup_weblab.sh
source ~/aoi_venv/bin/activate
python -m pip install -q imageio-ffmpeg

# Bước 1: Kiểm tra phần cứng GPU / VRAM / BF16 / CPU / ổ đĩa (tương ứng NB00)
python scripts/verify_env.py

# Bước 2: Tải VisA PCBA & MMVIAD, kiểm toán chống rò rỉ dữ liệu và khóa chia tập (tương ứng NB01)
python scripts/download_datasets.py --fetch-mmviad
python scripts/audit_dataset.py

# Bước 3: Huấn luyện các mô hình Open-Set & bộ phân loại ROI Stage-2 trên GPU (tương ứng NB02)
python scripts/train.py --arch patchcore --run-id patchcore_512_unified --crop 512 --batch-size 16 --num-workers 6
python scripts/train.py --arch dinomaly --run-id dinomaly_L1_224 --resize 256 --crop 224 --batch-size 32 --grad-accum 1 --iters 1500 --eval-every 500 --precision bf16 --num-workers 6
python scripts/train.py --arch dinomaly --run-id dinomaly_L3_518 --resize 560 --crop 518 --batch-size 16 --grad-accum 1 --iters 1500 --eval-every 500 --precision bf16 --num-workers 6
python scripts/train.py --arch stage2 --run-id stage2_roi_convnext_s --batch-size 32 --epochs 12 --precision bf16 --num-workers 4

# Bước 4: Huấn luyện mô hình đối chứng Closed-Set U-Net++ (tương ứng NB03)
python scripts/train.py --arch unetpp --run-id unetpp_closedset_512 --crop 512 --batch-size 16 --grad-accum 1 --epochs 6 --precision bf16 --num-workers 6

# Bước 5: Đánh giá 1 lần duy nhất trên Locked Test Set 661 bo mạch (tương ứng NB05 phần 1)
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/patchcore_512_unified
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/dinomaly_L1_224
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/dinomaly_L3_518
python scripts/evaluate_locked_test.py --run-dir artifacts/checkpoints/unetpp_closedset_512

# Bước 6: Benchmark công bằng GPU vs CPU & dò ngưỡng tràn VRAM OOM (tương ứng NB04)
python scripts/run_benchmarks.py --device cuda --tier-label weblab_rtx_pro_4000_blackwell --warmup 10 --steps 20 --probe-oom --output artifacts/reports/benchmark_tier3_weblab_gpu.json
python scripts/run_benchmarks.py --device cpu --tier-label tier1_cpu_only --warmup 1 --steps 2 --output artifacts/reports/benchmark_tier1_cpu.json

# Bước 7: Tạo video băng tải 24 bo mạch Locked Test & xuất bộ Media Kit (3 clip MP4 + 3 biểu đồ + ZIP)
python scripts/generate_conveyor_video.py
python scripts/build_demo_media_kit.py
```

Sau Bước 7, toàn bộ kết quả đầu ra nằm tại:
* `artifacts/media_kit/01_annotated_conveyor_518.mp4` — Clip băng tải 24 bo mạch kiểm định AOI thực tế (`1080p`, H.264).
* `artifacts/media_kit/02_compare_e1_224_vs_518.mp4` — Clip chia đôi màn hình E1 (`224px` vs `518px` + ROI zoom 4×).
* `artifacts/media_kit/03_compare_e2_closed_vs_open.mp4` — Clip chia đôi màn hình E2 (`U-Net++ Closed-Set` vs `Dinomaly Open-Set` trên lỗi Zero-Day).
* `artifacts/media_kit/chart_1_speedup_gpu_vs_cpu.png`, `chart_2_vram_wall_24gb.png`, `chart_3_e1_e2_locked_test.png` — 3 biểu đồ kỹ thuật `1920×1080`.
* `artifacts/demo_media_kit.zip` — Gói tổng hợp 1-click để tải toàn bộ video & biểu đồ về máy cá nhân.

### Cách B — Chạy lần lượt Notebook `NB00` → `NB06` trong JupyterLab (Dành cho học viên tự thực hành / giảng dạy từng bài)

Trước khi mở Notebook, chạy `bash scripts/setup_weblab.sh` một lần trong Terminal rồi chọn kernel **`Python (AOI Web Lab)`** cho từng Notebook theo đúng thứ tự:

| Thứ tự | Notebook | Nội dung thực thi tương ứng |
|---|---|---|
| 0 | `notebooks/NB00_env_hardware_gate.ipynb` | Kiểm tra phần cứng GPU/VRAM/BF16/CPU và chọn cấu hình vận hành. |
| 1 | `notebooks/NB01_data_audit_and_split.ipynb` | Tải VisA PCBA, kiểm toán trùng lặp `SHA-256`/`pHash` và khóa file chia tập `Train / Val / Locked Test`. |
| 2 | `notebooks/NB02_train_openset_resolution_ladder.ipynb` | Huấn luyện `PatchCore 512px`, `Dinomaly 224px`, `Dinomaly 518px` và `Stage-2 ConvNeXt-Small`. |
| 3 | `notebooks/NB03_train_closedset_comparator.ipynb` | Huấn luyện mô hình đối chứng `U-Net++ Closed-Set 512px` (chỉ học các lớp lỗi đã biết). |
| 4 | `notebooks/NB04_benchmark_3tier_gpu_vs_cpu.ipynb` | Đo tốc độ Training/Inference giữa GPU Web Lab và CPU, đồng thời chạy bài test OOM Probe. |
| 5 | `notebooks/NB05_locked_test_eval_and_video_gen.ipynb` | Chấm Locked Test 661 bo mạch + tổng hợp video băng tải `controlled_conveyor_24units.mp4`. |
| 6 | `notebooks/NB06_demo_showcase.ipynb` | Tự gọi `scripts/build_demo_media_kit.py` (nếu chưa có) và phát trực tiếp 3 clip MP4 + 3 biểu đồ PNG ngay trong JupyterLab. |

---

## 7. Giải thích Ý nghĩa 3 Bảng Thông số & Các Thuật ngữ Kỹ thuật

### 7.1. Biểu đồ 1 — Tốc độ Training & Soi Video Thời gian thực (`chart_1_speedup_gpu_vs_cpu.png`)
Chứng minh khoảng cách tốc độ thực tế khi chạy mô hình công nghiệp ở độ phân giải cao `518×518` giữa **CPU-Only** và **GPU Web Lab RTX PRO 4000 Blackwell**:

| Thuật ngữ | Ý nghĩa thực tế |
|---|---|
| **Training Throughput (`img/s`)** | Số ảnh bo mạch huấn luyện xong mỗi giây (đã gồm forward, tính loss, backward và cập nhật trọng số). Càng cao càng tốt. |
| **Epoch (`s/epoch`, `min/epoch`)** | Thời gian duyệt hết 1 vòng toàn bộ **3,216 ảnh bo mạch tốt** trong tập Train (quy đổi từ tốc độ đo thực tế). |
| **Dinomaly DINOv2-ViT-B/14 @ 518×518** | Kiến trúc Open-Set Anomaly Detection dùng backbone Vision Transformer (`DINOv2-ViT-B/14`) ở độ phân giải đầu vào `518×518 px`. |
| **FP32 vs BF16 AMP** | `FP32` là độ chính xác đơn 32-bit; `BF16 AMP` (Automatic Mixed Precision 16-bit Brain Float) tận dụng Tensor Core của GPU Blackwell giúp tăng tốc training ~3.5–4× và giảm mạnh VRAM mà vẫn giữ chất lượng hội tụ. |
| **BS=16 / BS=8 (Batch Size)** | Số ảnh xử lý đồng thời trong mỗi bước huấn luyện. |
| **Live Video Inference Throughput (`FPS`, `Batch=1`, `ms/frame`)** | Tốc độ suy luận từng khung hình video nối tiếp (`Batch=1`, mô phỏng đúng luồng camera dây chuyền thật). `ms/frame` là độ trễ trung vị (`P50`) để soi xong 1 khung hình. |
| **30 FPS Conveyor Real-Time Target** | Vạch chuẩn tốc độ camera băng chuyền 30 khung hình/giây — hệ thống phải vượt mốc này mới kiểm định trực tiếp không bị trễ dây chuyền. |

### 7.2. Biểu đồ 2 — Bức tường VRAM (`chart_2_vram_wall_24gb.png`)
Chứng minh vì sao **máy tính cá nhân có GPU phổ thông 6–8 GB VRAM** vẫn gặp giới hạn khi nâng bài toán lên độ phân giải công nghiệp:

| Thuật ngữ | Ý nghĩa thực tế |
|---|---|
| **Measured Peak VRAM (`GiB`)** | Mức tiêu thụ đỉnh bộ nhớ GPU trong quá trình chạy, đo trực tiếp qua `pynvml` và `torch.cuda.max_memory_allocated()`. |
| **OOM (`CUDA OutOfMemoryError`)** | Lỗi tràn bộ nhớ card đồ họa làm chương trình dừng đột ngột khi workload cần nhiều VRAM hơn dung lượng vật lý của GPU. |
| **Độ phân giải `224px` → `784px`** | Với Vision Transformer, số token tăng theo bình phương kích thước ảnh nên mức ăn VRAM tăng vọt khi nâng độ phân giải để soi lỗi siêu nhỏ. |
| **Max Batch Probe** | Bài kiểm thử tăng dần `Batch Size` (`1 → 2 → 4 → 8 → 16 → 24 → 32`) trên GPU 24 GB để xác định batch lớn nhất chạy được trước khi gặp OOM. |
| **3 đường dọc `8 GB / 16 GB / 24 GB Ceiling`** | 3 vạch mốc dung lượng VRAM vật lý tham chiếu của GPU Laptop phổ thông (`8 GB`), GPU tầm trung (`16 GB`) và GPU Web Lab (`24 GB`). Các thanh màu đỏ biểu thị workload vượt trần `8 GB`. |

### 7.3. Biểu đồ 3 — Kết quả Kiểm định Độc lập trên 661 Bo mạch (`chart_3_e1_e2_locked_test.png`)
Chứng minh giá trị thực tế về độ chính xác kiểm định trên tập **Locked Independent Test** hoàn toàn chưa tham gia huấn luyện (**400 OK + 72 Known NG + 189 Zero-Day NG**):

| Thuật ngữ | Ý nghĩa thực tế |
|---|---|
| **E1 — Resolution Impact (`224px` vs `518px`)** | So sánh cùng một kiến trúc Dinomaly khi chạy ảnh thấp `224px` (máy yếu chạy được) với ảnh độ phân giải cao `518px` (chạy trên GPU Web Lab). |
| **MICRO AUPRO (`<0.1% area`)** | Chỉ số đo độ chính xác khoanh vùng trên nhóm **lỗi siêu nhỏ chiếm dưới 0.1% diện tích bo mạch** (như xước mảnh, hở/cong chân linh kiện). |
| **Strict Pixel AUPRO@0.05** | Diện tích dưới đường cong Per-Region Overlap khi siết chặt **tỉ lệ báo giả trên pixel ≤ 5%** — đo độ sắc nét của vùng khoanh lỗi. |
| **Recall @ 2% FPR** | Tỉ lệ phát hiện đúng bo mạch lỗi khi khóa chặt **tỉ lệ báo giả trên bo mạch tốt ≤ 2%** (sát tiêu chuẩn vận hành nhà máy). |
| **Image AUROC** | Khả năng phân biệt tổng thể ảnh OK và ảnh NG trên toàn dải ngưỡng. |
| **Pixel Dice F1** | Mức độ trùng khớp hình học giữa mặt nạ vùng lỗi AI dự đoán và mặt nạ Ground Truth do chuyên gia gắn nhãn. |
| **E2 — Zero-Day Defect Catch Rate (189 boards)** | Tỉ lệ bắt được lỗi trên **189 bo mạch chứa các dạng lỗi hoàn toàn mới** chưa từng xuất hiện trong tập Train/Val. |
| **U-Net++ Closed-Set (Supervised)** | Mô hình học có giám sát truyền thống — chỉ nhận diện tốt các loại lỗi đã được dạy nhãn trước đó, nên dễ bỏ lọt (`Escapes / FN`) khi gặp lỗi kiểu mới. |
| **PatchCore & Dinomaly Open-Set** | Mô hình học cấu trúc chuẩn của bo mạch tốt, từ đó phát hiện mọi bất thường sai lệch (kể cả lỗi Zero-Day chưa từng gặp). |
| **Escapes / FN (False Negative)** | Số lượng bo mạch **lỗi thật nhưng bị hệ thống chấm nhầm thành đạt (PASS)** — đây là lỗi nghiêm trọng nhất trên dây chuyền AOI vì để sản phẩm hỏng lọt ra thị trường. |

---

## 8. Chứng thực Số liệu & Minh bạch Nguồn So sánh Phần cứng

Để đảm bảo mọi số liệu dùng cho báo cáo kỹ thuật và truyền thông đều trung thực, kiểm chứng được và không bị phản biện về tính công bằng, hệ thống phân tách rạch ròi giữa **số liệu đo thực nghiệm trực tiếp** và **mốc dung lượng tham chiếu theo thông số phần cứng**:

### 8.1. Các kết quả ĐÃ ĐO THỰC NGHIỆM 100% (có file JSON log lưu vết)
1. **Hiệu năng & Peak VRAM của GPU Web Lab (`benchmark_tier3_weblab_gpu.json`):**
   * Đo trực tiếp trên máy chủ Web Lab thật (`NVIDIA RTX PRO 4000 Blackwell`, `24,467 MiB VRAM`, PyTorch `2.8.0+cu128`) bằng `scripts/run_benchmarks.py --device cuda --probe-oom`.
   * Tuân thủ quy trình benchmark công bằng tại [src/industrial_aoi/benchmark/runner.py](./src/industrial_aoi/benchmark/runner.py): có vòng `warmup`, đồng bộ `torch.cuda.synchronize()` trước và sau khi bấm giờ, đo Peak VRAM bằng `pynvml` và `torch.cuda.max_memory_allocated()`.
2. **Độ chính xác E1 & E2 trên 661 bo mạch (`artifacts/reports/locked_test_eval/*/eval_locked_test.json`):**
   * Đo trực tiếp từ các checkpoint thật vừa huấn luyện, chấm đúng 1 lượt trên tập Locked Test của bộ dữ liệu công khai **VisA PCBA** (*Amazon Science, ECCV 2022, CC BY 4.0*) với 0% trùng lặp `SHA-256` với tập Train/Val.
3. **Mốc đối chứng CPU-Only (`benchmark_tier1_cpu.json`):**
   * Đo thực nghiệm trực tiếp bằng `scripts/run_benchmarks.py --device cpu`. Code bắt buộc gọi `configure_fair_cpu_threads()` để mở **toàn bộ nhân CPU vật lý** (`psutil.cpu_count(logical=False)`), tuyệt đối không bóp về 1 luồng.
   * **Lưu ý minh bạch khi công bố:** Nếu chạy `--device cpu` ngay trong container Web Lab, kết quả phản ánh **CPU máy chủ ảo hóa (`Server CPU-Only`)** — phải ghi đúng tên/số nhân CPU đọc từ `host_hardware` trong JSON (không gõ cứng số nhân khác với máy thực tế). Nếu muốn so sánh trực tiếp với **Laptop/PC cá nhân thật**, chạy chính lệnh dưới đây ngay trên máy cá nhân (tốn 0 phút GPU Web Lab) để thay thế file `benchmark_tier1_cpu.json` và ghi rõ model CPU thực tế:
     ```bash
     python scripts/run_benchmarks.py --device cpu --tier-label personal_laptop_cpu --warmup 2 --steps 5 --output artifacts/reports/benchmark_tier1_cpu.json
     ```

### 8.2. Các mốc KHÔNG phải chạy trên máy khác — Đường Ngưỡng Dung lượng Phần cứng Vật lý
Trên **Biểu đồ 2 (`chart_2_vram_wall_24gb.png`)**, 3 đường kẻ dọc **`8 GB`**, **`16 GB`** và **`24 GB`**:
* **Nguồn gốc:** Đây **không phải kết quả chạy benchmark trên một chiếc laptop RTX 4060 8 GB hay RTX 4080 16 GB cụ thể**, mà là **đường ngưỡng dung lượng bộ nhớ vật lý (Physical VRAM Capacity Reference)** theo thông số kỹ thuật chuẩn (Spec Sheet) của NVIDIA cho các phân khúc GPU phổ biến:
  * **`8 GB`:** Ngưỡng trần dung lượng VRAM vật lý của GPU laptop phổ thông (ví dụ RTX 3060 Laptop `6 GB`, RTX 4050 Laptop `6 GB`, RTX 4060 / 4070 Laptop `8 GB`).
  * **`16 GB`:** Ngưỡng trần của GPU tầm trung/cao cấp (ví dụ RTX 4080 Laptop `12 GB`, RTX 4090 Laptop `16 GB`, RTX 4060 Ti `16 GB`).
  * **`24 GB`:** Dung lượng VRAM vật lý đo trực tiếp của Web Lab (`NVIDIA RTX PRO 4000 Blackwell`, `24,467 MiB ≈ 23.89 GiB`).
* **Cơ sở chứng thực vật lý:** Toàn bộ 7 thanh ngang Peak VRAM (`3.05 GiB` → `18.92 GiB`) đều là giá trị **đo thực nghiệm thật** bằng PyTorch/NVML. Về mặt vật lý bộ nhớ, mọi cấu hình có Peak VRAM riêng của PyTorch vượt quá `8.0 GiB` (chưa tính thêm `~0.5–1.0 GiB` VRAM bị hệ điều hành Windows và màn hình chiếm dụng sẵn trên laptop) **tất yếu gây tràn bộ nhớ (`CUDA OutOfMemoryError`) trên bất kỳ GPU 8 GB nào** nếu giữ nguyên độ phân giải và batch size.
* **Quy tắc dẫn chứng khi làm video/bài viết truyền thông:**
  * Khi chỉ dùng số liệu đo từ Web Lab: ghi chú rõ 3 vạch dọc là ***"Ngưỡng dung lượng VRAM vật lý tham chiếu (NVIDIA Spec: 8 GB / 16 GB)"***, tuyệt đối không bịa tên model laptop hay thời gian crash chưa đo thật.
  * Nếu muốn có **cảnh quay thực nghiệm OOM thật 100%**:
    1. *(Ưu tiên cao nhất)* Chạy chính `python scripts/run_benchmarks.py --device cuda --probe-oom --output artifacts/reports/benchmark_tier2_laptop_gpu.json` trên một máy thật có GPU `6–8 GB` VRAM.
    2. *(Hoặc mô phỏng giới hạn phần cứng có chú thích rõ)* Chạy trên Web Lab với giới hạn bộ nhớ cứng `torch.cuda.set_per_process_memory_fraction(8192 / 24467)` và ghi nhãn minh bạch trên màn hình là ***"Simulated 8 GB VRAM Cap"***.
