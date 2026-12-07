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

## 5. Kiểm thử Tự động
```bash
pytest -v tests/
cd app/frontend && npm run build && npm run lint:copy
```
