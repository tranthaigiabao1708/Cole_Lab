# INDUSTRIAL VISUAL DEFECT DETECTION × WEB LAB — MASTER DESIGN INDEX

**Status:** Approved Strategy Locked (`D1–D6: PA1` + User Overrides) — **System Design Documentation Complete (Chưa triển khai mã nguồn)**  
**Execution Target:** Trực tiếp trên máy chủ **Web Lab** (JupyterLab + GPU NVIDIA RTX 4000 Pro — xác minh phần cứng thực bằng `nvidia-smi` tại `NB00`)

---

## 1. Bộ Tài Liệu Thiết Kế Chính Thức (Single Source of Truth)

Bản nháp nghiên cứu vòng 1 đã được tinh gọn, cập nhật đầy đủ các điều chỉnh của người dùng và tách thành **3 tài liệu thiết kế kỹ thuật chuyên sâu**:

1. **[01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md](./01_SYSTEM_ARCHITECTURE_AND_SCENARIO.md)** — *Kiến trúc tổng thể 2 lớp (JupyterLab ↔ Industrial AOI Viewer), bảng khóa quyết định D1–D6, sổ ghi nguồn dữ liệu minh bạch (Source Attribution Registry), kịch bản chạy thử thống nhất `NB00`→`NB05` và hợp đồng JSON giữa Train & Test.*
2. **[02_TRAINING_SYSTEM_DESIGN.md](./02_TRAINING_SYSTEM_DESIGN.md)** — *Thiết kế chi tiết hệ thống Training chạy trực tiếp trên Web Lab: Pre-Flight GPU Gate (`NB00`), chống rò rỉ 3 tầng & phân chia dữ liệu thống nhất phục vụ đồng thời E1 + E2 (`NB01`), cấu hình huấn luyện cho 3 họ kiến trúc (**PatchCore**, **Dinomaly DINOv2-ViT-B/14** tại 4 bậc độ phân giải + **EfficientAD-M** + **Stage-2 ROI Classifier**, và **Closed-Set U-Net++ / RT-DETR**), AMP BF16, checkpointing & cổng nghiệm thu `T1–T5`.*
3. **[03_TEST_EVALUATION_VIDEO_AND_BENCHMARK_DESIGN.md](./03_TEST_EVALUATION_VIDEO_AND_BENCHMARK_DESIGN.md)** — *Thiết kế chi tiết hệ thống Test, Đánh giá 3 cấp metric (`FNR`, `AUPRO`, `Macro-F1`, Error Analysis), ma trận chứng minh E1 & E2, pipeline tạo **Controlled Conveyor Test Video** (72s, 24 bo mạch từ 100% Locked Test Set) + **MMVIAD OOD Clips**, kế hoạch **Benchmark công bằng 3 tầng phần cứng** (CPU-only vs Consumer 6–8 GB GPU vs Web Lab RTX 4000 Pro), đặc tả **Minimalist Industrial AOI Inspection Viewer** (2 chế độ xem: Primary Inspection & Side-by-Side Compare) & cổng nghiệm thu `V1–V5`.*

---

## 2. Tóm Tắt Các Điều Chỉnh Đã Đồng Bộ (So Với Bản Nháp Vòng 1)

* **Không có video người dùng cung cấp:** Toàn bộ dữ liệu Train/Val/Test và Video kiểm thử đều lấy từ nguồn công khai đã xác minh (**VisA PCBA** `pcb1`–`pcb4` dựng *Controlled Conveyor Test Video* có GT chính xác từng frame/sản phẩm + **MMVIAD** cho clip OOD đa góc). Đã loại bỏ hoàn toàn kịch bản quay bàn vật lý thủ công (Loại B2).
* **Chính sách bản quyền tinh gọn (Ghi rõ nguồn):** Thay vì tách cứng thư mục cách ly thương mại/phi thương mại giữa VisA và MVTec AD / Real-IAD, hệ thống dùng **VisA PCBA (`CC BY 4.0`)** làm bộ dữ liệu chính thức và áp dụng cơ chế **hiển thị nguồn chính thức, URL, trích dẫn bài báo và license** tự động trên mọi Notebook, manifest, báo cáo và chân trang Viewer.
* **Thực thi trực tiếp trên Web Lab:** Toàn bộ quy trình cài đặt môi trường, kiểm chứng `nvidia-smi`, tải dữ liệu, huấn luyện và đánh giá được thiết kế tối ưu cho môi trường Linux/JupyterLab trên máy chủ Web Lab.

---

## 3. Lộ Trình Chuyển Sang Triển Khai (Chỉ Bắt Đầu Khi Có Lệnh Riêng)

* **Phase 0:** `NB00` + `scripts/verify_env.py` trên Web Lab xác minh chính xác model GPU & VRAM (`nvidia-smi` + BF16 + SDPA + I/O).
* **Phase 1:** `NB01` + `scripts/download_datasets.py` + `scripts/audit_dataset.py` tải VisA PCBA, kiểm toán chống rò rỉ và đóng băng `visa_pcb_split_v1.json`.
* **Phase 2:** `NB02` & `NB03` huấn luyện 3 họ mô hình (`PatchCore`, `Dinomaly` 4 bậc độ phân giải + Stage 2, `U-Net++` Closed-Set) và hiệu chuẩn ngưỡng trên Validation.
* **Phase 3:** `NB04` chạy bộ benchmark công bằng 3 tầng phần cứng (CPU-only vs Consumer 6–8 GB GPU vs Web Lab RTX 4000 Pro).
* **Phase 4:** `NB05` chạy đánh giá 1 lần duy nhất trên Locked Test Set, xuất Error Analysis, sinh `controlled_conveyor_24units.mp4` + `ground_truth_timeline.json` và chuẩn bị clip MMVIAD OOD.
* **Phase 5:** Xây dựng **Minimalist Industrial AOI Inspection Viewer** (FastAPI + React/TS Canvas) kết nối trực tiếp checkpoint từ Jupyter và chạy kiểm duyệt UI QA Gate.
