# HLD Media Multitools

<p align="center">
  <img src="assets/app_icon.png" alt="HLD Media Multitools Icon" width="128" />
</p>

**HLD Media Multitools** là ứng dụng Windows giao diện hiện đại (CustomTkinter) tích hợp **yt-dlp** và **FFmpeg/FFprobe**, hỗ trợ tải video/audio đa nền tảng, chuyển đổi Video sang Audio hàng loạt offline, cắt đoạn thời gian, loại bỏ quảng cáo SponsorBlock và **tự động cập nhật cả `yt-dlp.exe` lẫn chính ứng dụng** qua GitHub Releases.

---

## Tính năng nổi bật

- **Tải Video & Tách Audio chất lượng cao**: Chọn độ phân giải (Best, 4K, 2K, 1080p, 720p...), container (`mp4`, `mkv`, `webm`) hoặc tách nhạc (`mp3`, `m4a`, `flac`, `wav`, `opus`) với bitrate tùy chọn.
- **Chế độ tương thích cao (`H.264 + AAC`)**: Tối ưu cho iPhone/iPad, Premiere Pro và TV đời cũ.
- **Chọn ngôn ngữ âm thanh (Multi-audio YouTube)**: Giữ bản gốc hoặc ưu tiên track thuyết minh (`vi`, `en`, `ja`, `ko`, `zh`...).
- **Cắt tải theo thời gian & Livestream**: Hỗ trợ `--download-sections` + `--force-keyframes-at-cuts` và `--live-from-start`.
- **Hàng đợi nhiều link (Batch Queue) & Hủy ngay**: Dán danh sách nhiều URL và có nút **Dừng / Hủy** ngắt sạch tiến trình con.
- **Phụ đề, Chapter & SponsorBlock**:
  - Tải phụ đề thủ công hoặc phụ đề tự động YouTube; nhúng vào video hoặc xuất file `.srt` / `.vtt` rời.
  - Tự động cắt bỏ quảng cáo tài trợ/intro/outro với **SponsorBlock**.
  - Tự động tách file theo mốc chương (`--split-chapters`).
- **Tab `Video → Audio` offline**: Chuyển đổi hàng loạt video trên máy sang MP3 / M4A / FLAC / WAV / Opus với thanh tiến trình thực.
- **Mạng, Xác thực & Playlist**:
  - Hỗ trợ Cookie từ trình duyệt hoặc file `cookies.txt` (khuyên dùng cho Chrome/Edge mới).
  - Hỗ trợ Proxy (`HTTP` / `SOCKS5`), tải đa luồng mảnh (`-N`), chống tải trùng (`--download-archive`), và 5 mẫu đặt tên file.
- **Tự động cập nhật thông minh (không cần chia sẻ lại file)**:
  - Tự kiểm tra & cập nhật `yt-dlp.exe` từ GitHub Releases kèm xác thực **SHA-256** (dùng ngay không cần khởi động lại app).
  - Tự kiểm tra & cập nhật chính **HLD Media Multitools** qua [GitHub Releases](https://github.com/DuyPrX/HLD-Media-Multitools/releases) kèm Release Notes và thay thế tự động an toàn.
- **Hướng dẫn tích hợp ngay trong App**: Nút **Hướng dẫn** giúp người dùng tra cứu nhanh toàn bộ chức năng.

---

## Tải về & Sử dụng (Windows)

Truy cập trang [Releases](https://github.com/DuyPrX/HLD-Media-Multitools/releases) để tải:

1. **`HLD-Media-Multitools-Full.exe`** *(Khuyên dùng cho lần đầu)*: Đã đóng gói sẵn `ffmpeg.exe`, `ffprobe.exe` và `yt-dlp.exe` để chạy ngay lập tức. Ở lần chạy đầu tiên, các công cụ sẽ được tự động lưu vào `%LOCALAPPDATA%\HLD-Media-Multitools`.
2. **`HLD-Media-Multitools.exe`** *(Bản Lite ~30 MB)*: Nhẹ hơn nhiều, dùng làm bản tự cập nhật tự động (hoặc tự tải FFmpeg & yt-dlp ở lần chạy đầu nếu chưa có trong `%LOCALAPPDATA%\HLD-Media-Multitools`).

---

## Tự đóng gói từ mã nguồn (Build from Source)

Yêu cầu: Python 3.11+, đã cài đặt gói trong `requirements.txt`, và có sẵn `ffmpeg.exe`, `ffprobe.exe` (và tùy chọn `yt-dlp.exe`) trong thư mục `bin\`.

```bash
pip install -r requirements.txt
python app.py
```

Đóng gói `.exe`:
- **Bản Full** (kèm `bin/`): chạy `build.bat` → xuất ra `dist\HLD-Media-Multitools-Full.exe` và `dist\SHA256SUMS.txt`.
- **Bản Lite** (không kèm `bin/`): chạy `build_lite.bat` → xuất ra `dist\lite\HLD-Media-Multitools.exe` và `dist\lite\SHA256SUMS.txt`.
