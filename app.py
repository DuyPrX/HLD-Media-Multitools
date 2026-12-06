import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
import customtkinter as ctk


APP_NAME = "HLD-Media-Multitools"
APP_DISPLAY_NAME = "HLD Media Multitools"
APP_VERSION = "1.0.0"
APP_GITHUB_REPO = "DuyPrX/HLD-Media-Multitools"
APP_ASSET_NAME = "HLD-Media-Multitools.exe"

SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

OUTPUT_TEMPLATES = {
    "Mặc định (Tiêu đề)": "%(title)s.%(ext)s",
    "Thứ tự Playlist - Tiêu đề": "%(playlist_index&{:02d} - |)s%(title)s.%(ext)s",
    "[Ngày đăng] Tiêu đề": "[%(upload_date>%Y-%m-%d)s] %(title)s.%(ext)s",
    "Thư mục Kênh / Tiêu đề": "%(uploader,channel|Unknown)s/%(title)s.%(ext)s",
    "Thư mục Playlist / Thứ tự - Tiêu đề": "%(playlist_title&{}/|)s%(playlist_index&{:02d} - |)s%(title)s.%(ext)s",
}

SPONSORBLOCK_MODES = {
    "Tắt": None,
    "Cắt quảng cáo tài trợ (sponsor)": ("--sponsorblock-remove", "sponsor"),
    "Cắt toàn bộ (sponsor, intro, outro, selfpromo)": (
        "--sponsorblock-remove",
        "sponsor,intro,outro,selfpromo,interaction",
    ),
    "Chỉ đánh dấu Chapter (không cắt)": ("--sponsorblock-mark", "all"),
}


def get_resource_path(relative_path: str) -> str:
    """Xác định đường dẫn tài nguyên tĩnh, tương thích cả chạy trực tiếp và đóng gói PyInstaller."""
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def get_utf8_env() -> dict:
    """Trả về biến môi trường ép UTF-8 cho các tiến trình con trên Windows."""
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def get_app_data_dir() -> Path:
    """Trả về thư mục lưu trữ dữ liệu ngoài của ứng dụng (%LOCALAPPDATA%\\HLD-Media-Multitools)."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base_dir = Path(local_app_data)
    else:
        base_dir = Path.home() / "AppData" / "Local"
    app_dir = base_dir / "HLD-Media-Multitools"
    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir


def parse_version_tuple(ver: str) -> tuple:
    """Chuyển chuỗi phiên bản (ví dụ '2026.12.06' hoặc '1.10.0') thành tuple số để so sánh chính xác."""
    cleaned = (ver or "").strip().lstrip("vV")
    parts = re.findall(r"\d+", cleaned)
    if not parts:
        return (0,)
    return tuple(int(p) for p in parts)


def kill_process_tree(proc):
    """Dừng an toàn tiến trình con cùng toàn bộ tiến trình nhánh (như ffmpeg.exe do yt-dlp sinh ra)."""
    if proc is None or proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=SUBPROCESS_FLAGS,
                timeout=10,
            )
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def build_download_section(start_str: str, end_str: str) -> str | None:
    """Tạo biểu thức --download-sections từ mốc thời gian bắt đầu và kết thúc."""
    s = (start_str or "").strip()
    e = (end_str or "").strip()
    if not s and not e:
        return None
    if s.startswith("*"):
        return s
    return f"*{s or '00:00'}-{e or 'inf'}"


def parse_url_queue(single_url: str, batch_text: str) -> list[str]:
    """Gộp URL đơn và danh sách URL nhiều dòng thành hàng đợi không trùng lặp, bỏ dòng trống/#."""
    urls = []
    seen = set()

    def _add(raw: str):
        item = raw.strip()
        if not item or item.startswith("#") or item in seen:
            return
        seen.add(item)
        urls.append(item)

    _add(single_url or "")
    for line in (batch_text or "").splitlines():
        _add(line)
    return urls


def build_ytdlp_download_args(base_args: list[str], opts: dict, url: str) -> list[str]:
    """Xây dựng danh sách tham số CLI đầy đủ cho yt-dlp.exe từ tùy chọn người dùng."""
    out_tmpl_key = opts.get("outtmpl_key", "Mặc định (Tiêu đề)")
    out_tmpl = OUTPUT_TEMPLATES.get(out_tmpl_key, "%(title)s.%(ext)s")

    cmd = list(base_args) + [
        "-o",
        os.path.join(opts["download_dir"], out_tmpl),
        "--newline",
        "--progress-template",
        "download:HLD_PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s",
    ]

    # Ngôn ngữ âm thanh (Multi-audio YouTube)
    raw_alang = (opts.get("audio_lang") or "").strip()
    if raw_alang in ("", "Mặc định"):
        audio_filter = ""
    elif raw_alang == "Gốc (Original)":
        audio_filter = "[format_note*=original]"
    else:
        safe_code = re.sub(r"[^a-zA-Z0-9_-]", "", raw_alang)
        audio_filter = f"[language^={safe_code}]" if safe_code else ""

    # 1. Cấu hình Mode & Format
    mode = opts.get("mode", "Video + Audio")
    if mode == "Chỉ Audio (Tách nhạc)":
        fmt_str = f"bestaudio{audio_filter}/bestaudio/best" if audio_filter else "bestaudio/best"
        cmd.extend(
            [
                "-f",
                fmt_str,
                "-x",
                "--audio-format",
                opts.get("a_codec", "mp3"),
                "--audio-quality",
                f"{opts.get('a_bitrate', '192')}K",
            ]
        )
    else:
        res_map = {
            "4K (2160p)": 2160,
            "2K (1440p)": 1440,
            "1080p": 1080,
            "720p": 720,
            "480p": 480,
            "360p": 360,
        }
        res = opts.get("res", "1080p")
        if res in res_map:
            h = res_map[res]
            if audio_filter:
                fmt_str = (
                    f"bestvideo[height<={h}]+bestaudio{audio_filter}/"
                    f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
                )
            else:
                fmt_str = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
        else:
            if audio_filter:
                fmt_str = f"bestvideo+bestaudio{audio_filter}/bestvideo+bestaudio/best"
            else:
                fmt_str = "bestvideo+bestaudio/best"

        cmd.extend(["-f", fmt_str, "--merge-output-format", opts.get("v_container", "mp4")])
        if opts.get("compat_h264"):
            cmd.extend(["-S", "vcodec:h264,acodec:aac"])

    # 2. Cắt đoạn thời gian & Livestream
    section = build_download_section(opts.get("section_start", ""), opts.get("section_end", ""))
    if section:
        cmd.extend(["--download-sections", section])
        if opts.get("force_keyframes", True):
            cmd.append("--force-keyframes-at-cuts")

    if opts.get("live_from_start"):
        cmd.append("--live-from-start")

    # 3. Metadata, Thumbnail & Tách Chapter
    if opts.get("embed_metadata"):
        cmd.extend(["--embed-metadata", "--embed-chapters"])

    if opts.get("embed_thumbnail"):
        cmd.append("--embed-thumbnail")

    if opts.get("split_chapters"):
        cmd.append("--split-chapters")

    # 4. Phụ đề (thủ công, tự động, nhúng hoặc xuất .srt/.vtt rời)
    write_subs = bool(opts.get("write_subs"))
    write_auto_subs = bool(opts.get("write_auto_subs"))
    if write_subs or write_auto_subs:
        if write_subs:
            cmd.append("--write-subs")
        if write_auto_subs:
            cmd.append("--write-auto-subs")

        langs = [l.strip() for l in (opts.get("sub_langs") or "").split(",") if l.strip()]
        if langs:
            cmd.extend(["--sub-langs", ",".join(langs)])

        sub_mode = opts.get("sub_mode", "Nhúng vào video (Embed)")
        if sub_mode == "Xuất file .srt rời":
            cmd.extend(["--convert-subs", "srt"])
        elif sub_mode == "Xuất file .vtt rời":
            cmd.extend(["--convert-subs", "vtt"])
        else:
            if mode != "Chỉ Audio (Tách nhạc)":
                cmd.append("--embed-subs")
            else:
                cmd.extend(["--convert-subs", "srt"])

    # 5. SponsorBlock
    sb_args = SPONSORBLOCK_MODES.get(opts.get("sponsorblock", "Tắt"))
    if sb_args:
        cmd.extend(sb_args)

    # 6. Cookie & Mạng (Proxy, Đa luồng mảnh)
    cookies_file = (opts.get("cookies_file") or "").strip()
    browser = opts.get("browser", "Không dùng")
    if cookies_file:
        cmd.extend(["--cookies", cookies_file])
    elif browser != "Không dùng":
        cmd.extend(["--cookies-from-browser", browser])

    proxy = (opts.get("proxy") or "").strip()
    if proxy:
        cmd.extend(["--proxy", proxy])

    fragments = opts.get("concurrent_fragments", 1)
    if isinstance(fragments, int) and fragments > 1:
        cmd.extend(["-N", str(fragments)])

    # 7. Playlist & Chống tải trùng (Download Archive)
    if not opts.get("allow_playlist"):
        cmd.append("--no-playlist")
    else:
        cmd.append("--yes-playlist")
        start_idx = (opts.get("playlist_start") or "").strip()
        end_idx = (opts.get("playlist_end") or "").strip()
        s_val = start_idx if start_idx.isdigit() else ""
        e_val = end_idx if end_idx.isdigit() else ""
        if s_val or e_val:
            cmd.extend(["-I", f"{s_val}:{e_val}"])

    if opts.get("use_archive") and opts.get("archive_path"):
        cmd.extend(["--download-archive", opts["archive_path"]])

    # 8. Giới hạn tốc độ
    rate_limit = (opts.get("rate_limit") or "").strip()
    if rate_limit.isdigit() and int(rate_limit) > 0:
        cmd.extend(["-r", f"{rate_limit}K"])

    cmd.append(url)
    return cmd


class ConfigManager:
    """Lưu và đọc cấu hình người dùng tại %LOCALAPPDATA%\\HLD-Media-Multitools\\config.json."""

    DEFAULTS = {
        "auto_update_ytdlp": True,
        "auto_check_app_update": True,
        "app_github_repo": "",
    }

    def __init__(self):
        self.config_path = get_app_data_dir() / "config.json"

    def load(self) -> dict:
        data = dict(self.DEFAULTS)
        if not self.config_path.exists():
            return data
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in self.DEFAULTS:
                    if key in raw:
                        data[key] = raw[key]
        except Exception:
            pass
        return data

    def save(self, data: dict):
        merged = dict(self.DEFAULTS)
        for key in self.DEFAULTS:
            if key in data:
                merged[key] = data[key]
        tmp_path = self.config_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.config_path)


class FFmpegManager:
    """Quản lý ffmpeg.exe và ffprobe.exe theo mô hình lai: ưu tiên seed trong gói, tự tải từ GitHub nếu là bản Lite."""

    FFMPEG_RELEASE_ZIP_URL = (
        "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/"
        "ffmpeg-master-latest-win64-gpl.zip"
    )

    def __init__(self):
        self.bin_dir = get_app_data_dir() / "bin"
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg_path = self.bin_dir / "ffmpeg.exe"
        self.ffprobe_path = self.bin_dir / "ffprobe.exe"
        self.seed_dir = Path(get_resource_path("bin"))

    def is_installed(self) -> bool:
        return self.ffmpeg_path.exists() and self.ffprobe_path.exists()

    def ensure_installed(self, progress_cb=None, log_cb=None) -> Path:
        if self.is_installed():
            return self.bin_dir

        seed_ffmpeg = self.seed_dir / "ffmpeg.exe"
        seed_ffprobe = self.seed_dir / "ffprobe.exe"
        if seed_ffmpeg.exists() and seed_ffprobe.exists():
            for src, dst in ((seed_ffmpeg, self.ffmpeg_path), (seed_ffprobe, self.ffprobe_path)):
                tmp_dst = dst.with_suffix(".exe.tmp")
                shutil.copy2(src, tmp_dst)
                os.replace(tmp_dst, dst)
            if log_cb:
                log_cb("[INIT] Đã sao chép ffmpeg/ffprobe vào AppData (chỉ thực hiện 1 lần).")
            return self.bin_dir

        if log_cb:
            log_cb("[INIT] Chưa có ffmpeg/ffprobe, đang tải gói FFmpeg từ GitHub...")
        zip_tmp = self.bin_dir / "ffmpeg_bundle.zip.tmp"
        try:
            req = urllib.request.Request(
                self.FFMPEG_RELEASE_ZIP_URL,
                headers={"User-Agent": "HLD-Media-Multitools"},
            )
            with urllib.request.urlopen(req, timeout=120) as resp, open(zip_tmp, "wb") as f:
                total_header = resp.headers.get("Content-Length")
                total = int(total_header) if total_header and total_header.isdigit() else 0
                downloaded = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)

            with zipfile.ZipFile(zip_tmp, "r") as zf:
                targets = {}
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    base = os.path.basename(member.filename).lower()
                    if base in ("ffmpeg.exe", "ffprobe.exe"):
                        targets[base] = member

                if "ffmpeg.exe" not in targets or "ffprobe.exe" not in targets:
                    raise ValueError("Không tìm thấy ffmpeg.exe / ffprobe.exe trong gói tải về.")

                for exe_name, dst in (
                    ("ffmpeg.exe", self.ffmpeg_path),
                    ("ffprobe.exe", self.ffprobe_path),
                ):
                    tmp_dst = dst.with_suffix(".exe.tmp")
                    with zf.open(targets[exe_name]) as src_f, open(tmp_dst, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f)
                    os.replace(tmp_dst, dst)
        finally:
            if zip_tmp.exists():
                try:
                    zip_tmp.unlink()
                except OSError:
                    pass

        if not self.is_installed():
            raise RuntimeError("Cài đặt ffmpeg/ffprobe thất bại.")
        if log_cb:
            log_cb(f"[INIT] Đã cài đặt ffmpeg/ffprobe vào {self.bin_dir}.")
        return self.bin_dir


class YtDlpManager:
    """Quản lý yt-dlp.exe độc lập tại thư mục AppData và tự động cập nhật từ GitHub Releases."""

    GITHUB_API_LATEST = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"

    def __init__(self):
        self.app_data_dir = get_app_data_dir()
        self.exe_path = self.app_data_dir / "yt-dlp.exe"
        self.seed_path = Path(get_resource_path("bin")) / "yt-dlp.exe"

    def ensure_installed(self, progress_cb=None, log_cb=None) -> Path:
        """Đảm bảo yt-dlp.exe sẵn sàng trong AppData (copy từ seed hoặc tải từ GitHub)."""
        if self.exe_path.exists():
            return self.exe_path

        if self.seed_path.exists():
            if log_cb:
                log_cb(f"[INIT] Sao chép yt-dlp.exe ban đầu vào {self.exe_path}...")
            tmp_path = self.app_data_dir / "yt-dlp.exe.tmp"
            shutil.copy2(self.seed_path, tmp_path)
            os.replace(tmp_path, self.exe_path)
            return self.exe_path

        if log_cb:
            log_cb("[INIT] Chưa có yt-dlp.exe cục bộ, đang tải bản mới nhất từ GitHub...")
        self.download_latest(progress_cb=progress_cb, log_cb=log_cb)
        return self.exe_path

    def get_version(self) -> str:
        """Lấy phiên bản yt-dlp.exe hiện tại."""
        if not self.exe_path.exists():
            return "Chưa cài đặt"
        try:
            proc = subprocess.run(
                [str(self.exe_path), "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=get_utf8_env(),
                creationflags=SUBPROCESS_FLAGS,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            pass
        return "Không rõ"

    def fetch_latest_release(self, timeout: int = 15) -> dict:
        """Truy vấn API GitHub để lấy thông tin bản phát hành yt-dlp mới nhất."""
        req = urllib.request.Request(
            self.GITHUB_API_LATEST,
            headers={"User-Agent": "HLD-Media-Multitools"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))

        tag = data.get("tag_name", "").lstrip("vV")
        assets = {a.get("name"): a.get("browser_download_url") for a in data.get("assets", [])}
        exe_url = assets.get("yt-dlp.exe")
        if not exe_url:
            raise ValueError("Không tìm thấy tệp yt-dlp.exe trong bản phát hành mới nhất.")

        return {
            "tag": tag,
            "exe_url": exe_url,
            "sums_url": assets.get("SHA2-256SUMS"),
        }

    def download_latest(self, release_info: dict = None, progress_cb=None, log_cb=None) -> str:
        """Tải yt-dlp.exe mới nhất, kiểm tra SHA-256 và thay thế an toàn."""
        if release_info is None:
            release_info = self.fetch_latest_release()

        exe_url = release_info["exe_url"]
        sums_url = release_info.get("sums_url")
        tmp_path = self.app_data_dir / "yt-dlp.exe.tmp"

        if log_cb:
            log_cb(f"[UPDATE] Đang tải yt-dlp.exe v{release_info.get('tag', '?')}...")

        hasher = hashlib.sha256()
        try:
            req = urllib.request.Request(exe_url, headers={"User-Agent": "HLD-Media-Multitools"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_path, "wb") as f:
                total_header = resp.headers.get("Content-Length")
                total = int(total_header) if total_header and total_header.isdigit() else 0
                downloaded = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)

            actual_sha = hasher.hexdigest().lower()

            if sums_url:
                if log_cb:
                    log_cb("[UPDATE] Đang xác thực chữ ký SHA-256...")
                sums_req = urllib.request.Request(sums_url, headers={"User-Agent": "HLD-Media-Multitools"})
                with urllib.request.urlopen(sums_req, timeout=15) as sums_resp:
                    sums_text = sums_resp.read().decode("utf-8", errors="replace")

                expected_sha = None
                for line in sums_text.splitlines():
                    parts = line.strip().split()
                    if len(parts) >= 2 and parts[-1].lstrip("*") == "yt-dlp.exe":
                        expected_sha = parts[0].lower()
                        break

                if expected_sha and actual_sha != expected_sha:
                    raise ValueError(
                        f"Kiểm tra SHA-256 thất bại (kỳ vọng {expected_sha}, thực tế {actual_sha})."
                    )

            os.replace(tmp_path, self.exe_path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

        verified_ver = self.get_version()
        if log_cb:
            log_cb(f"[UPDATE] Đã cài đặt yt-dlp.exe v{verified_ver} thành công.")
        return verified_ver

    def build_base_args(self, ffmpeg_dir: str) -> list[str]:
        """Xây dựng danh sách tham số nền cho mọi lệnh gọi yt-dlp.exe."""
        return [
            str(self.exe_path),
            "--ffmpeg-location",
            ffmpeg_dir,
            "--no-color",
            "--js-runtimes",
            "node",
            "--js-runtimes",
            "deno",
            "--js-runtimes",
            "bun",
            "--js-runtimes",
            "quickjs",
            "--remote-components",
            "ejs:github",
        ]


class AppUpdater:
    """Tự kiểm tra và cập nhật chính bản thân ứng dụng qua GitHub Releases."""

    def fetch_latest_release(self, repo: str, timeout: int = 15) -> dict:
        repo = (repo or "").strip().strip("/")
        if "/" not in repo or len(repo.split("/")) != 2 or not all(repo.split("/")):
            raise ValueError("Tên GitHub Repo phải theo định dạng 'username/repo'.")

        url = f"https://api.github.com/repos/{repo}/releases/latest"
        req = urllib.request.Request(url, headers={"User-Agent": "HLD-Media-Multitools"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))

        tag = data.get("tag_name", "").lstrip("vV")
        body = data.get("body", "") or ""
        html_url = data.get("html_url", "")
        assets = data.get("assets", [])

        exe_asset = None
        sums_asset = None
        for asset in assets:
            name = asset.get("name", "")
            lower = name.lower()
            if lower == APP_ASSET_NAME.lower():
                exe_asset = asset
            elif lower.endswith(".exe") and exe_asset is None:
                exe_asset = asset
            elif lower in ("sha256sums.txt", "sha2-256sums"):
                sums_asset = asset

        if not exe_asset or not exe_asset.get("browser_download_url"):
            raise ValueError(f"Không tìm thấy tệp .exe trong bản phát hành mới nhất của {repo}.")

        return {
            "tag": tag,
            "body": body,
            "html_url": html_url,
            "exe_url": exe_asset["browser_download_url"],
            "exe_name": exe_asset.get("name", APP_ASSET_NAME),
            "sums_url": sums_asset.get("browser_download_url") if sums_asset else None,
        }

    def check_can_self_replace(self) -> tuple[bool, str]:
        if not getattr(sys, "frozen", False):
            return (
                False,
                "Đang chạy từ mã nguồn Python (.py), không thể tự ghi đè file .exe. Vui lòng cập nhật mã nguồn hoặc chạy bản .exe đóng gói.",
            )

        target_dir = Path(sys.executable).resolve().parent
        probe_file = target_dir / ".hld_write_test.tmp"
        try:
            probe_file.write_text("test", encoding="utf-8")
            probe_file.unlink()
        except OSError:
            return (
                False,
                "Không có quyền ghi tại thư mục chứa file .exe. Hãy di chuyển ứng dụng sang thư mục có quyền ghi (như Desktop/Downloads) hoặc chạy bằng quyền Administrator.",
            )
        return (True, "")

    def download_update(self, release_info: dict, progress_cb=None, log_cb=None) -> Path:
        updates_dir = get_app_data_dir() / "updates"
        updates_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = updates_dir / "HLD-Media-Multitools.new.exe.tmp"
        staged_path = updates_dir / "HLD-Media-Multitools.new.exe"

        exe_url = release_info["exe_url"]
        exe_name = release_info.get("exe_name", APP_ASSET_NAME)
        sums_url = release_info.get("sums_url")

        if log_cb:
            log_cb(f"[APP UPDATE] Đang tải {exe_name} v{release_info.get('tag', '?')}...")

        hasher = hashlib.sha256()
        try:
            req = urllib.request.Request(exe_url, headers={"User-Agent": "HLD-Media-Multitools"})
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_path, "wb") as f:
                total_header = resp.headers.get("Content-Length")
                total = int(total_header) if total_header and total_header.isdigit() else 0
                downloaded = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)

            file_size = tmp_path.stat().st_size
            if file_size < 1_000_000:
                raise ValueError(f"Tệp tải về quá nhỏ ({file_size} bytes), không hợp lệ.")

            with open(tmp_path, "rb") as f:
                header = f.read(2)
            if header != b"MZ":
                raise ValueError("Tệp tải về không phải tệp thực thi Windows (.exe) hợp lệ.")

            actual_sha = hasher.hexdigest().lower()

            if sums_url:
                if log_cb:
                    log_cb("[APP UPDATE] Đang xác thực SHA-256...")
                sums_req = urllib.request.Request(sums_url, headers={"User-Agent": "HLD-Media-Multitools"})
                with urllib.request.urlopen(sums_req, timeout=15) as sums_resp:
                    sums_text = sums_resp.read().decode("utf-8", errors="replace")

                expected_sha = None
                for line in sums_text.splitlines():
                    parts = line.strip().split()
                    if len(parts) >= 2 and parts[-1].lstrip("*").lower() == exe_name.lower():
                        expected_sha = parts[0].lower()
                        break

                if expected_sha and actual_sha != expected_sha:
                    raise ValueError(
                        f"Kiểm tra SHA-256 thất bại (kỳ vọng {expected_sha}, thực tế {actual_sha})."
                    )

            os.replace(tmp_path, staged_path)
            if log_cb:
                log_cb(f"[APP UPDATE] Đã tải xong bản cập nhật tại {staged_path}.")
            return staged_path
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def create_updater_script(self, target_exe: Path, staged_exe: Path, pid: int) -> Path:
        updates_dir = get_app_data_dir() / "updates"
        updates_dir.mkdir(parents=True, exist_ok=True)
        script_path = updates_dir / "apply_update.bat"

        target_escaped = str(target_exe).replace("%", "%%")
        staged_escaped = str(staged_exe).replace("%", "%%")

        script_content = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            f"set \"TARGET={target_escaped}\"\r\n"
            f"set \"NEWEXE={staged_escaped}\"\r\n"
            f"set \"PID={pid}\"\r\n"
            "set /a WAIT_COUNT=0\r\n"
            ":wait_exit\r\n"
            "tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul\r\n"
            "if not errorlevel 1 (\r\n"
            "    set /a WAIT_COUNT+=1\r\n"
            "    if %WAIT_COUNT% geq 40 goto do_replace\r\n"
            "    timeout /t 1 /nobreak >nul\r\n"
            "    goto wait_exit\r\n"
            ")\r\n"
            ":do_replace\r\n"
            "set /a TRY_COUNT=0\r\n"
            ":retry_move\r\n"
            "move /Y \"%NEWEXE%\" \"%TARGET%\" >nul 2>&1\r\n"
            "if errorlevel 1 (\r\n"
            "    set /a TRY_COUNT+=1\r\n"
            "    if %TRY_COUNT% geq 15 goto end_fail\r\n"
            "    timeout /t 1 /nobreak >nul\r\n"
            "    goto retry_move\r\n"
            ")\r\n"
            "start \"\" \"%TARGET%\"\r\n"
            ":end_fail\r\n"
            "del \"%~f0\" >nul 2>&1\r\n"
        )
        script_path.write_text(script_content, encoding="utf-8")
        return script_path

    def launch_updater_script(self, script_path: Path):
        detached_flags = SUBPROCESS_FLAGS | 0x00000008 | 0x00000200
        subprocess.Popen(
            ["cmd.exe", "/c", str(script_path)],
            creationflags=detached_flags,
            close_fds=True,
        )


class AdvancedDownloaderApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title(f"{APP_DISPLAY_NAME} v{APP_VERSION} (yt-dlp ...)")
        self.geometry("900x740")
        self.minsize(860, 680)
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self.config_mgr = ConfigManager()
        self.config = self.config_mgr.load()
        self.ffmpeg_mgr = FFmpegManager()
        self.ytdlp = YtDlpManager()
        self.app_updater = AppUpdater()

        self.ffmpeg_dir = str(self.ffmpeg_mgr.bin_dir)
        self.ffmpeg_exe = str(self.ffmpeg_mgr.ffmpeg_path)
        self.ffprobe_exe = str(self.ffmpeg_mgr.ffprobe_path)
        self.archive_path = get_app_data_dir() / "download_archive.txt"
        self.download_dir = str(Path.home() / "Downloads")
        self.convert_files: list[str] = []
        self.active_process = None
        self.cancel_event = threading.Event()
        self.batch_visible = False
        self.help_dialog = None

        self._build_ui()
        self._apply_window_icon(self)
        self.after(250, lambda: self._apply_window_icon(self))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._startup_init_thread()

    def _apply_window_icon(self, win):
        icon_path = get_resource_path(os.path.join("assets", "app_icon.ico"))
        if os.path.isfile(icon_path):
            try:
                win.iconbitmap(icon_path)
            except Exception:
                pass

    def _on_close(self):
        self.cancel_event.set()
        kill_process_tree(self.active_process)
        self.destroy()

    def _get_effective_app_repo(self) -> str:
        saved = (self.config.get("app_github_repo") or "").strip()
        return saved or APP_GITHUB_REPO.strip()

    def _startup_init_thread(self):
        def _worker():
            ytdlp_notice = None
            try:
                self._set_busy(True)
                self.after(0, self.update_status, "Đang chuẩn bị ffmpeg & yt-dlp...", 0)

                def _ff_prog(downloaded, total):
                    if total > 0:
                        ratio = min(max(downloaded / total, 0.0), 1.0)
                        self.after(
                            0,
                            self.update_status,
                            f"Đang tải FFmpeg: {ratio * 100:.1f}%",
                            ratio,
                        )

                self.ffmpeg_mgr.ensure_installed(progress_cb=_ff_prog, log_cb=self.append_log)
                self.ffmpeg_dir = str(self.ffmpeg_mgr.bin_dir)
                self.ffmpeg_exe = str(self.ffmpeg_mgr.ffmpeg_path)
                self.ffprobe_exe = str(self.ffmpeg_mgr.ffprobe_path)

                def _yt_prog(downloaded, total):
                    if total > 0:
                        ratio = min(max(downloaded / total, 0.0), 1.0)
                        self.after(
                            0,
                            self.update_status,
                            f"Đang tải yt-dlp.exe: {ratio * 100:.1f}%",
                            ratio,
                        )

                self.ytdlp.ensure_installed(progress_cb=_yt_prog, log_cb=self.append_log)
                ver = self.ytdlp.get_version()
                self.after(0, lambda v=ver: self._apply_version_ui(v, f"v{v}"))

                # Tự kiểm tra bản yt-dlp.exe mới khi khởi chạy nếu có mạng
                try:
                    release_info = self.ytdlp.fetch_latest_release(timeout=8)
                    latest_tag = release_info["tag"]
                    if parse_version_tuple(latest_tag) > parse_version_tuple(ver):
                        if self.config.get("auto_update_ytdlp", True):
                            self.append_log(
                                f"[INIT] Phát hiện yt-dlp.exe mới v{latest_tag}, đang tự động cập nhật..."
                            )
                            self.after(
                                0,
                                lambda tag=latest_tag: self.lbl_update_status.configure(
                                    text=f"Đang tự cập nhật v{tag}...", text_color="#1f538d"
                                ),
                            )
                            new_ver = self.ytdlp.download_latest(
                                release_info=release_info,
                                progress_cb=_yt_prog,
                                log_cb=self.append_log,
                            )
                            self.after(
                                0,
                                lambda v=new_ver: self._apply_version_ui(
                                    v, f"v{v} (Đã tự động cập nhật)", "green"
                                ),
                            )
                            ytdlp_notice = f"Đã tự động cập nhật yt-dlp.exe lên v{new_ver}!"
                        else:
                            self.append_log(
                                f"[INIT] Có bản yt-dlp.exe mới v{latest_tag} (hiện tại: v{ver})."
                            )
                            self.after(
                                0,
                                lambda v=ver, lt=latest_tag: self.lbl_update_status.configure(
                                    text=f"v{v} → Có bản v{lt}!", text_color="#d97706"
                                ),
                            )
                            ytdlp_notice = (
                                f"Có bản yt-dlp mới v{latest_tag} (vào tab Nâng cao để cập nhật)"
                            )
                    else:
                        self.after(
                            0,
                            lambda v=ver: self._apply_version_ui(
                                v, f"v{v} (Mới nhất)", "green"
                            ),
                        )
                except Exception as net_err:
                    self.append_log(f"[INIT] Bỏ qua kiểm tra yt-dlp online: {net_err}")

                if ytdlp_notice:
                    self.after(0, self.update_status, ytdlp_notice, 0)
                else:
                    self.after(0, self.update_status, "Sẵn sàng", 0)
            except Exception as e:
                err_msg = str(e)
                self.append_log(f"[INIT ERR] {err_msg}")
                self.after(
                    0,
                    lambda msg=err_msg: self.lbl_update_status.configure(
                        text=f"Lỗi khởi tạo: {msg}", text_color="red"
                    ),
                )
                self.after(0, self.update_status, "Lỗi khởi tạo công cụ nền", 0)
            finally:
                self._set_busy(False)

            # Kiểm tra cập nhật App ở chế độ nền (không khóa giao diện)
            repo = self._get_effective_app_repo()
            if repo and self.config.get("auto_check_app_update", True):
                try:
                    app_rel = self.app_updater.fetch_latest_release(repo, timeout=8)
                    if parse_version_tuple(app_rel["tag"]) > parse_version_tuple(APP_VERSION):
                        self.append_log(
                            f"[APP UPDATE] Phát hiện phiên bản App mới v{app_rel['tag']} (hiện tại: v{APP_VERSION})."
                        )
                        self.after(
                            0,
                            lambda tag=app_rel["tag"]: self.lbl_app_update_status.configure(
                                text=f"v{APP_VERSION} → Có v{tag}!", text_color="#d97706"
                            ),
                        )
                        self.after(0, lambda ri=app_rel: self._show_app_update_dialog(ri))
                    else:
                        self.after(
                            0,
                            lambda: self.lbl_app_update_status.configure(
                                text=f"v{APP_VERSION} (Mới nhất)", text_color="green"
                            ),
                        )
                except Exception as app_err:
                    self.append_log(f"[APP UPDATE] Bỏ qua kiểm tra App online: {app_err}")

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_version_ui(self, version_str: str, label_text: str, color: str = None):
        self.title(f"{APP_DISPLAY_NAME} v{APP_VERSION} (yt-dlp v{version_str})")
        if color:
            self.lbl_update_status.configure(text=label_text, text_color=color)
        else:
            self.lbl_update_status.configure(text=label_text)

    def _set_busy(self, busy: bool, cancellable: bool = False):
        state = "disabled" if busy else "normal"
        cancel_state = "normal" if (busy and cancellable) else "disabled"

        def _apply():
            for btn in (
                self.btn_download,
                self.btn_browse,
                self.btn_inspect,
                self.btn_update,
                self.btn_convert,
                self.btn_conv_add,
                self.btn_conv_clear,
                self.btn_check_app_update,
                self.btn_save_repo,
                self.btn_cookies_browse,
                self.btn_cookies_clear,
                self.btn_clear_archive,
            ):
                btn.configure(state=state)
            self.btn_cancel.configure(state=cancel_state)

        self.after(0, _apply)

    def _build_ui(self):
        # 1. Khung nhập URL & Hàng đợi nhiều URL (thu gọn mặc định)
        self.frame_top = ctk.CTkFrame(self)
        self.frame_top.pack(fill="x", padx=15, pady=(15, 6))

        self.entry_url = ctk.CTkEntry(
            self.frame_top,
            placeholder_text="Dán link YouTube, Facebook, TikTok, Instagram, Bilibili, SoundCloud... (1.000+ web)",
            height=36,
        )
        self.entry_url.pack(side="left", fill="x", expand=True, padx=(10, 8), pady=10)

        self.btn_help = ctk.CTkButton(
            self.frame_top,
            text="Hướng dẫn",
            width=92,
            height=36,
            fg_color="#0f766e",
            hover_color="#115e59",
            command=self._show_help_dialog,
        )
        self.btn_help.pack(side="right", padx=(0, 10), pady=10)

        self.btn_toggle_batch = ctk.CTkButton(
            self.frame_top,
            text="Nhiều link ▾",
            width=100,
            height=36,
            fg_color="#4b5563",
            hover_color="#374151",
            command=self._toggle_batch_panel,
        )
        self.btn_toggle_batch.pack(side="right", padx=(0, 8), pady=10)

        self.btn_inspect = ctk.CTkButton(
            self.frame_top,
            text="Kiểm tra Info",
            width=110,
            height=36,
            command=self.inspect_url_thread,
        )
        self.btn_inspect.pack(side="right", padx=(0, 8), pady=10)

        # Khung hàng đợi nhiều URL (ẩn mặc định)
        self.frame_batch = ctk.CTkFrame(self)
        batch_header = ctk.CTkFrame(self.frame_batch, fg_color="transparent")
        batch_header.pack(fill="x", padx=10, pady=(6, 2))
        ctk.CTkLabel(
            batch_header,
            text="Hàng đợi nhiều URL (mỗi dòng 1 link):",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="left")
        ctk.CTkButton(
            batch_header,
            text="Xóa hàng đợi",
            width=100,
            height=24,
            fg_color="gray",
            hover_color="#555555",
            command=lambda: self.txt_batch_urls.delete("1.0", "end"),
        ).pack(side="right")
        self.txt_batch_urls = ctk.CTkTextbox(
            self.frame_batch, height=85, font=ctk.CTkFont(family="Consolas", size=11)
        )
        self.txt_batch_urls.pack(fill="x", padx=10, pady=(0, 8))

        self.lbl_media_info = ctk.CTkLabel(
            self,
            text="Hỗ trợ YouTube, Facebook, TikTok, Instagram, X, Twitch, Bilibili, SoundCloud & 1.000+ web — bấm 'Hướng dẫn' để xem chi tiết",
            text_color="gray",
            anchor="w",
            font=ctk.CTkFont(size=12),
        )
        self.lbl_media_info.pack(fill="x", padx=20, pady=(2, 5))

        # 2. Hệ thống Tabs Tùy chọn chi tiết
        self.tabview = ctk.CTkTabview(self, height=320)
        self.tabview.pack(fill="both", expand=True, padx=15, pady=5)

        self.tab_format = self.tabview.add("Định dạng")
        self.tab_postprocess = self.tabview.add("Phụ đề & Xử lý")
        self.tab_convert = self.tabview.add("Video → Audio")
        self.tab_advanced = self.tabview.add("Nâng cao & Cập nhật")
        self.tab_logs = self.tabview.add("Nhật ký (Log)")

        self._init_format_tab()
        self._init_postprocess_tab()
        self._init_convert_tab()
        self._init_advanced_tab()
        self._init_log_tab()

        # 3. Chọn đường dẫn lưu trữ
        self.frame_save = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_save.pack(fill="x", padx=15, pady=(8, 4))

        self.entry_dir = ctk.CTkEntry(self.frame_save, height=32)
        self.entry_dir.insert(0, self.download_dir)
        self.entry_dir.configure(state="readonly")
        self.entry_dir.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.btn_browse = ctk.CTkButton(
            self.frame_save,
            text="Thư mục lưu...",
            width=110,
            height=32,
            command=self.choose_directory,
        )
        self.btn_browse.pack(side="right")

        # 4. Tiến trình & Thanh nút Tải / Hủy
        self.progress_bar = ctk.CTkProgressBar(self, height=12)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", padx=15, pady=(8, 4))

        self.lbl_status = ctk.CTkLabel(
            self, text="Sẵn sàng", text_color="gray", font=ctk.CTkFont(size=12)
        )
        self.lbl_status.pack(pady=2)

        self.frame_actions = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_actions.pack(fill="x", padx=15, pady=(5, 15))

        self.btn_download = ctk.CTkButton(
            self.frame_actions,
            text="Bắt đầu Tải về",
            height=42,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self.start_download_thread,
        )
        self.btn_download.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.btn_cancel = ctk.CTkButton(
            self.frame_actions,
            text="Dừng / Hủy",
            width=130,
            height=42,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#c0392b",
            hover_color="#922b21",
            state="disabled",
            command=self.cancel_active_job,
        )
        self.btn_cancel.pack(side="right")

    # --- Các giao diện Tab ---
    def _init_format_tab(self):
        f = self.tab_format

        # Hàng 0: Kiểu tải & Ngôn ngữ âm thanh
        ctk.CTkLabel(f, text="Kiểu tải:", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, padx=10, pady=8, sticky="w"
        )
        self.combo_mode = ctk.CTkComboBox(
            f,
            values=["Video + Audio", "Chỉ Audio (Tách nhạc)"],
            command=self._on_mode_change,
        )
        self.combo_mode.set("Video + Audio")
        self.combo_mode.grid(row=0, column=1, padx=10, pady=8, sticky="ew")

        ctk.CTkLabel(f, text="Ngôn ngữ âm thanh:").grid(
            row=0, column=2, padx=15, pady=8, sticky="w"
        )
        self.combo_audio_lang = ctk.CTkComboBox(
            f, values=["Mặc định", "Gốc (Original)", "vi", "en", "ja", "ko", "zh"]
        )
        self.combo_audio_lang.set("Mặc định")
        self.combo_audio_lang.grid(row=0, column=3, padx=10, pady=8, sticky="ew")

        # Hàng 1: Độ phân giải & Định dạng Audio
        self.lbl_res = ctk.CTkLabel(f, text="Độ phân giải tối đa:")
        self.lbl_res.grid(row=1, column=0, padx=10, pady=8, sticky="w")
        self.combo_res = ctk.CTkComboBox(
            f,
            values=["Tốt nhất (Best)", "4K (2160p)", "2K (1440p)", "1080p", "720p", "480p", "360p"],
        )
        self.combo_res.set("1080p")
        self.combo_res.grid(row=1, column=1, padx=10, pady=8, sticky="ew")

        self.lbl_acodec = ctk.CTkLabel(f, text="Định dạng Audio:")
        self.lbl_acodec.grid(row=1, column=2, padx=15, pady=8, sticky="w")
        self.combo_acodec = ctk.CTkComboBox(f, values=["mp3", "m4a", "flac", "wav", "opus"])
        self.combo_acodec.set("mp3")
        self.combo_acodec.grid(row=1, column=3, padx=10, pady=8, sticky="ew")
        self.combo_acodec.configure(state="disabled")

        # Hàng 2: Định dạng Video & Bitrate Audio
        self.lbl_vcodec = ctk.CTkLabel(f, text="Định dạng Video:")
        self.lbl_vcodec.grid(row=2, column=0, padx=10, pady=8, sticky="w")
        self.combo_vcodec = ctk.CTkComboBox(f, values=["mp4", "mkv", "webm"])
        self.combo_vcodec.set("mp4")
        self.combo_vcodec.grid(row=2, column=1, padx=10, pady=8, sticky="ew")

        self.lbl_abitrate = ctk.CTkLabel(f, text="Chất lượng Bitrate:")
        self.lbl_abitrate.grid(row=2, column=2, padx=15, pady=8, sticky="w")
        self.combo_abitrate = ctk.CTkComboBox(f, values=["320", "256", "192", "128"])
        self.combo_abitrate.set("192")
        self.combo_abitrate.grid(row=2, column=3, padx=10, pady=8, sticky="ew")
        self.combo_abitrate.configure(state="disabled")

        # Hàng 3: Tương thích cao H.264 + AAC
        self.chk_compat_h264 = ctk.CTkCheckBox(
            f,
            text="Chế độ tương thích cao (H.264 + AAC — chuẩn iPhone / Premiere / TV)",
        )
        self.chk_compat_h264.grid(row=3, column=0, columnspan=4, padx=10, pady=8, sticky="w")

        # Hàng 4: Cắt đoạn thời gian
        ctk.CTkLabel(f, text="Cắt theo thời gian:").grid(
            row=4, column=0, padx=10, pady=8, sticky="w"
        )
        frame_sec = ctk.CTkFrame(f, fg_color="transparent")
        frame_sec.grid(row=4, column=1, columnspan=3, padx=10, pady=8, sticky="w")

        self.entry_sec_start = ctk.CTkEntry(frame_sec, width=90, placeholder_text="00:00:00")
        self.entry_sec_start.pack(side="left")
        ctk.CTkLabel(frame_sec, text=" → ").pack(side="left", padx=4)
        self.entry_sec_end = ctk.CTkEntry(frame_sec, width=90, placeholder_text="00:02:30")
        self.entry_sec_end.pack(side="left", padx=(0, 14))

        self.chk_force_keyframes = ctk.CTkCheckBox(frame_sec, text="Cắt chính xác khung hình")
        self.chk_force_keyframes.select()
        self.chk_force_keyframes.pack(side="left")

        # Hàng 5: Livestream từ đầu
        self.chk_live_from_start = ctk.CTkCheckBox(
            f, text="Tải Livestream từ đầu (--live-from-start)"
        )
        self.chk_live_from_start.grid(row=5, column=0, columnspan=4, padx=10, pady=6, sticky="w")

    def _init_postprocess_tab(self):
        p = ctk.CTkScrollableFrame(self.tab_postprocess, fg_color="transparent")
        p.pack(fill="both", expand=True, padx=4, pady=4)

        # Nhóm 1: Metadata & Chapter
        ctk.CTkLabel(p, text="Metadata & Chapter", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", padx=12, pady=(4, 4)
        )
        self.chk_thumbnail = ctk.CTkCheckBox(p, text="Nhúng ảnh đại diện (Thumbnail) vào file")
        self.chk_thumbnail.select()
        self.chk_thumbnail.pack(anchor="w", padx=18, pady=4)

        self.chk_metadata = ctk.CTkCheckBox(
            p, text="Nhúng Metadata thông tin (Tác giả, Album, Năm phát hành)"
        )
        self.chk_metadata.select()
        self.chk_metadata.pack(anchor="w", padx=18, pady=4)

        self.chk_split_chapters = ctk.CTkCheckBox(
            p, text="Tách thành nhiều file theo Chapter (--split-chapters)"
        )
        self.chk_split_chapters.pack(anchor="w", padx=18, pady=4)

        # Nhóm 2: Phụ đề
        ctk.CTkLabel(p, text="Phụ đề (Subtitles)", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 4)
        )
        frame_sub_chk = ctk.CTkFrame(p, fg_color="transparent")
        frame_sub_chk.pack(fill="x", padx=18, pady=4)

        self.chk_subtitles = ctk.CTkCheckBox(frame_sub_chk, text="Tải phụ đề (Thủ công)")
        self.chk_subtitles.pack(side="left", padx=(0, 20))

        self.chk_auto_subs = ctk.CTkCheckBox(
            frame_sub_chk, text="Bao gồm phụ đề tự động của YouTube"
        )
        self.chk_auto_subs.pack(side="left")

        frame_sub_opts = ctk.CTkFrame(p, fg_color="transparent")
        frame_sub_opts.pack(fill="x", padx=18, pady=4)

        ctk.CTkLabel(frame_sub_opts, text="Mã ngôn ngữ:").pack(side="left", padx=(0, 8))
        self.entry_sub_lang = ctk.CTkEntry(frame_sub_opts, placeholder_text="vi,en", width=130)
        self.entry_sub_lang.insert(0, "vi,en")
        self.entry_sub_lang.pack(side="left", padx=(0, 18))

        ctk.CTkLabel(frame_sub_opts, text="Kiểu xuất:").pack(side="left", padx=(0, 8))
        self.combo_sub_mode = ctk.CTkComboBox(
            frame_sub_opts,
            values=["Nhúng vào video (Embed)", "Xuất file .srt rời", "Xuất file .vtt rời"],
            width=210,
        )
        self.combo_sub_mode.set("Nhúng vào video (Embed)")
        self.combo_sub_mode.pack(side="left")

        # Nhóm 3: SponsorBlock
        ctk.CTkLabel(p, text="Loại bỏ quảng cáo (SponsorBlock)", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 4)
        )
        frame_sb = ctk.CTkFrame(p, fg_color="transparent")
        frame_sb.pack(fill="x", padx=18, pady=(2, 8))
        ctk.CTkLabel(frame_sb, text="Chế độ SponsorBlock:").pack(side="left", padx=(0, 10))
        self.combo_sponsorblock = ctk.CTkComboBox(
            frame_sb, values=list(SPONSORBLOCK_MODES.keys()), width=340
        )
        self.combo_sponsorblock.set("Tắt")
        self.combo_sponsorblock.pack(side="left")

    def _init_convert_tab(self):
        c = self.tab_convert

        frame_top = ctk.CTkFrame(c, fg_color="transparent")
        frame_top.pack(fill="x", padx=10, pady=(8, 4))

        self.btn_conv_add = ctk.CTkButton(
            frame_top, text="Chọn file Video...", width=140, height=32, command=self.add_convert_files
        )
        self.btn_conv_add.pack(side="left", padx=(0, 8))

        self.btn_conv_clear = ctk.CTkButton(
            frame_top,
            text="Xóa danh sách",
            width=110,
            height=32,
            fg_color="gray",
            hover_color="#555555",
            command=self.clear_convert_files,
        )
        self.btn_conv_clear.pack(side="left", padx=(0, 12))

        self.lbl_conv_count = ctk.CTkLabel(frame_top, text="Đã chọn: 0 file", text_color="gray")
        self.lbl_conv_count.pack(side="left")

        self.txt_conv_files = ctk.CTkTextbox(
            c, height=110, font=ctk.CTkFont(family="Consolas", size=11)
        )
        self.txt_conv_files.pack(fill="both", expand=True, padx=10, pady=4)
        self.txt_conv_files.insert("1.0", "Chưa có file video nào được chọn.")
        self.txt_conv_files.configure(state="disabled")

        frame_opts = ctk.CTkFrame(c, fg_color="transparent")
        frame_opts.pack(fill="x", padx=10, pady=4)

        ctk.CTkLabel(frame_opts, text="Định dạng Audio:").pack(side="left", padx=(0, 8))
        self.combo_conv_codec = ctk.CTkComboBox(
            frame_opts,
            values=["mp3", "m4a", "flac", "wav", "opus"],
            width=110,
            command=self._on_conv_codec_change,
        )
        self.combo_conv_codec.set("mp3")
        self.combo_conv_codec.pack(side="left", padx=(0, 20))

        ctk.CTkLabel(frame_opts, text="Bitrate (kbps):").pack(side="left", padx=(0, 8))
        self.combo_conv_bitrate = ctk.CTkComboBox(
            frame_opts, values=["320", "256", "192", "128"], width=100
        )
        self.combo_conv_bitrate.set("192")
        self.combo_conv_bitrate.pack(side="left")

        frame_bottom = ctk.CTkFrame(c, fg_color="transparent")
        frame_bottom.pack(fill="x", padx=10, pady=(4, 8))

        self.chk_conv_same_dir = ctk.CTkCheckBox(
            frame_bottom,
            text="Lưu cùng thư mục file gốc (bỏ chọn để dùng thư mục lưu bên dưới)",
        )
        self.chk_conv_same_dir.select()
        self.chk_conv_same_dir.pack(side="left")

        self.btn_convert = ctk.CTkButton(
            frame_bottom,
            text="Chuyển đổi sang Audio",
            width=185,
            height=34,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#2fa572",
            hover_color="#1e7e53",
            command=self.start_convert_thread,
        )
        self.btn_convert.pack(side="right")

    def _init_advanced_tab(self):
        a = ctk.CTkScrollableFrame(self.tab_advanced, fg_color="transparent")
        a.pack(fill="both", expand=True, padx=4, pady=4)

        # --- Nhóm 1: Xác thực & Mạng ---
        ctk.CTkLabel(a, text="1. Xác thực & Mạng", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, columnspan=2, padx=12, pady=(4, 4), sticky="w"
        )

        ctk.CTkLabel(a, text="Cookie từ trình duyệt:").grid(
            row=1, column=0, padx=15, pady=5, sticky="w"
        )
        self.combo_browser = ctk.CTkComboBox(
            a, values=["Không dùng", "chrome", "edge", "firefox", "brave"], width=180
        )
        self.combo_browser.set("Không dùng")
        self.combo_browser.grid(row=1, column=1, padx=10, pady=5, sticky="w")

        ctk.CTkLabel(a, text="File cookies.txt (ưu tiên):").grid(
            row=2, column=0, padx=15, pady=5, sticky="w"
        )
        frame_ck = ctk.CTkFrame(a, fg_color="transparent")
        frame_ck.grid(row=2, column=1, padx=10, pady=5, sticky="w")
        self.entry_cookies_file = ctk.CTkEntry(
            frame_ck, width=250, placeholder_text="Chưa chọn file cookies.txt"
        )
        self.entry_cookies_file.configure(state="readonly")
        self.entry_cookies_file.pack(side="left", padx=(0, 6))
        self.btn_cookies_browse = ctk.CTkButton(
            frame_ck, text="Chọn...", width=70, height=28, command=self._choose_cookies_file
        )
        self.btn_cookies_browse.pack(side="left", padx=(0, 4))
        self.btn_cookies_clear = ctk.CTkButton(
            frame_ck,
            text="Xóa",
            width=55,
            height=28,
            fg_color="gray",
            hover_color="#555555",
            command=self._clear_cookies_file,
        )
        self.btn_cookies_clear.pack(side="left")

        ctk.CTkLabel(a, text="Proxy (HTTP / SOCKS5):").grid(
            row=3, column=0, padx=15, pady=5, sticky="w"
        )
        self.entry_proxy = ctk.CTkEntry(
            a, width=280, placeholder_text="http://127.0.0.1:7890 hoặc socks5://..."
        )
        self.entry_proxy.grid(row=3, column=1, padx=10, pady=5, sticky="w")

        ctk.CTkLabel(a, text="Đa luồng mảnh (-N) & Tốc độ:").grid(
            row=4, column=0, padx=15, pady=5, sticky="w"
        )
        frame_net = ctk.CTkFrame(a, fg_color="transparent")
        frame_net.grid(row=4, column=1, padx=10, pady=5, sticky="w")
        self.combo_fragments = ctk.CTkComboBox(
            frame_net, values=["1 (Mặc định)", "4", "8", "16"], width=130
        )
        self.combo_fragments.set("1 (Mặc định)")
        self.combo_fragments.pack(side="left", padx=(0, 14))
        ctk.CTkLabel(frame_net, text="Giới hạn (KB/s):").pack(side="left", padx=(0, 6))
        self.entry_ratelimit = ctk.CTkEntry(frame_net, width=90, placeholder_text="0")
        self.entry_ratelimit.insert(0, "0")
        self.entry_ratelimit.pack(side="left")

        # --- Nhóm 2: Playlist & Đặt tên file ---
        ctk.CTkLabel(a, text="2. Playlist & Đặt tên file", font=ctk.CTkFont(weight="bold")).grid(
            row=5, column=0, columnspan=2, padx=12, pady=(12, 4), sticky="w"
        )

        self.chk_playlist = ctk.CTkCheckBox(a, text="Cho phép tải cả danh sách phát (Playlist)")
        self.chk_playlist.grid(row=6, column=0, padx=15, pady=5, sticky="w")

        frame_range = ctk.CTkFrame(a, fg_color="transparent")
        frame_range.grid(row=6, column=1, padx=10, pady=5, sticky="w")
        ctk.CTkLabel(frame_range, text="Thứ tự (Từ - Đến):").pack(side="left", padx=(0, 6))
        self.entry_start = ctk.CTkEntry(frame_range, width=60, placeholder_text="1")
        self.entry_start.pack(side="left", padx=(0, 5))
        self.entry_end = ctk.CTkEntry(frame_range, width=60, placeholder_text="End")
        self.entry_end.pack(side="left")

        self.chk_archive = ctk.CTkCheckBox(
            a, text="Chống tải trùng (bỏ qua video đã tải trước đó)"
        )
        self.chk_archive.grid(row=7, column=0, padx=15, pady=5, sticky="w")

        self.btn_clear_archive = ctk.CTkButton(
            a,
            text="Xóa lịch sử tải trùng",
            width=145,
            height=28,
            fg_color="gray",
            hover_color="#555555",
            command=self._clear_download_archive,
        )
        self.btn_clear_archive.grid(row=7, column=1, padx=10, pady=5, sticky="w")

        ctk.CTkLabel(a, text="Mẫu đặt tên file:").grid(
            row=8, column=0, padx=15, pady=5, sticky="w"
        )
        self.combo_outtmpl = ctk.CTkComboBox(
            a, values=list(OUTPUT_TEMPLATES.keys()), width=320
        )
        self.combo_outtmpl.set("Mặc định (Tiêu đề)")
        self.combo_outtmpl.grid(row=8, column=1, padx=10, pady=5, sticky="w")

        # --- Nhóm 3: Cập nhật yt-dlp.exe & Ứng dụng ---
        ctk.CTkLabel(
            a, text="3. Cập nhật yt-dlp.exe & Ứng dụng", font=ctk.CTkFont(weight="bold")
        ).grid(row=9, column=0, columnspan=2, padx=12, pady=(12, 4), sticky="w")

        ctk.CTkLabel(a, text="Phiên bản yt-dlp.exe:").grid(
            row=10, column=0, padx=15, pady=5, sticky="w"
        )
        frame_update = ctk.CTkFrame(a, fg_color="transparent")
        frame_update.grid(row=10, column=1, padx=10, pady=5, sticky="w")

        self.lbl_update_status = ctk.CTkLabel(
            frame_update,
            text="Đang kiểm tra...",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.lbl_update_status.pack(side="left", padx=(0, 10))

        self.btn_update = ctk.CTkButton(
            frame_update,
            text="Kiểm tra & Cập nhật",
            width=145,
            height=28,
            command=self.check_update_thread,
        )
        self.btn_update.pack(side="left", padx=(0, 8))

        self.btn_open_appdata = ctk.CTkButton(
            frame_update,
            text="Mở thư mục dữ liệu",
            width=135,
            height=28,
            fg_color="gray",
            hover_color="#555555",
            command=self.open_appdata_dir,
        )
        self.btn_open_appdata.pack(side="left")

        self.chk_auto_update_ytdlp = ctk.CTkCheckBox(
            a,
            text="Tự động cập nhật yt-dlp.exe khi khởi chạy (nếu có mạng)",
            command=self._on_toggle_auto_update_ytdlp,
        )
        if self.config.get("auto_update_ytdlp", True):
            self.chk_auto_update_ytdlp.select()
        else:
            self.chk_auto_update_ytdlp.deselect()
        self.chk_auto_update_ytdlp.grid(row=11, column=0, columnspan=2, padx=15, pady=5, sticky="w")

        ctk.CTkLabel(a, text="Phiên bản App:").grid(
            row=12, column=0, padx=15, pady=5, sticky="w"
        )
        frame_app_upd = ctk.CTkFrame(a, fg_color="transparent")
        frame_app_upd.grid(row=12, column=1, padx=10, pady=5, sticky="w")

        self.lbl_app_update_status = ctk.CTkLabel(
            frame_app_upd,
            text=f"v{APP_VERSION}",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.lbl_app_update_status.pack(side="left", padx=(0, 10))

        self.btn_check_app_update = ctk.CTkButton(
            frame_app_upd,
            text="Kiểm tra cập nhật App",
            width=165,
            height=28,
            command=self.check_app_update_manual_thread,
        )
        self.btn_check_app_update.pack(side="left")

        ctk.CTkLabel(a, text="GitHub Repo cập nhật App:").grid(
            row=13, column=0, padx=15, pady=(5, 10), sticky="w"
        )
        frame_repo = ctk.CTkFrame(a, fg_color="transparent")
        frame_repo.grid(row=13, column=1, padx=10, pady=(5, 10), sticky="w")

        self.entry_app_repo = ctk.CTkEntry(
            frame_repo, width=240, placeholder_text="username/repo"
        )
        effective_repo = self._get_effective_app_repo()
        if effective_repo:
            self.entry_app_repo.insert(0, effective_repo)
        self.entry_app_repo.pack(side="left", padx=(0, 8))

        self.btn_save_repo = ctk.CTkButton(
            frame_repo,
            text="Lưu",
            width=60,
            height=28,
            command=self._save_app_repo,
        )
        self.btn_save_repo.pack(side="left")

    def _init_log_tab(self):
        l = self.tab_logs
        top_bar = ctk.CTkFrame(l, fg_color="transparent")
        top_bar.pack(fill="x", padx=10, pady=(6, 2))
        ctk.CTkButton(
            top_bar,
            text="Xóa nhật ký",
            width=100,
            height=26,
            fg_color="gray",
            hover_color="#555555",
            command=lambda: self.txt_log.delete("1.0", "end"),
        ).pack(side="right")

        self.txt_log = ctk.CTkTextbox(l, font=ctk.CTkFont(family="Consolas", size=11))
        self.txt_log.pack(fill="both", expand=True, padx=10, pady=(2, 10))

    # --- UI Logic Handlers ---
    def _toggle_batch_panel(self):
        if self.batch_visible:
            self.frame_batch.pack_forget()
            self.batch_visible = False
            self.btn_toggle_batch.configure(text="Nhiều link ▾")
        else:
            self.frame_batch.pack(fill="x", padx=15, pady=(0, 6), after=self.frame_top)
            self.batch_visible = True
            self.btn_toggle_batch.configure(text="Nhiều link ▴")

    def _on_mode_change(self, mode: str):
        if mode == "Chỉ Audio (Tách nhạc)":
            self.combo_res.configure(state="disabled")
            self.combo_vcodec.configure(state="disabled")
            self.chk_compat_h264.configure(state="disabled")
            self.combo_acodec.configure(state="normal")
            self.combo_abitrate.configure(state="normal")
        else:
            self.combo_res.configure(state="normal")
            self.combo_vcodec.configure(state="normal")
            self.chk_compat_h264.configure(state="normal")
            self.combo_acodec.configure(state="disabled")
            self.combo_abitrate.configure(state="disabled")

    def _on_conv_codec_change(self, codec: str):
        if codec in ("flac", "wav"):
            self.combo_conv_bitrate.configure(state="disabled")
        else:
            self.combo_conv_bitrate.configure(state="normal")

    def _choose_cookies_file(self):
        chosen = ctk.filedialog.askopenfilename(
            title="Chọn file cookies.txt (định dạng Netscape)",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if chosen:
            self.entry_cookies_file.configure(state="normal")
            self.entry_cookies_file.delete(0, "end")
            self.entry_cookies_file.insert(0, chosen)
            self.entry_cookies_file.configure(state="readonly")

    def _clear_cookies_file(self):
        self.entry_cookies_file.configure(state="normal")
        self.entry_cookies_file.delete(0, "end")
        self.entry_cookies_file.configure(state="readonly")

    def _clear_download_archive(self):
        if self.archive_path.exists():
            try:
                self.archive_path.unlink()
                self.update_status("Đã xóa lịch sử chống tải trùng.", 0)
                self.append_log(f"[ARCHIVE] Đã xóa tệp {self.archive_path}")
            except OSError as e:
                self.append_log(f"[ARCHIVE ERR] {e}")
        else:
            self.update_status("Chưa có lịch sử tải trùng nào.", 0)

    def _on_toggle_auto_update_ytdlp(self):
        self.config["auto_update_ytdlp"] = bool(self.chk_auto_update_ytdlp.get())
        self.config_mgr.save(self.config)

    def _save_app_repo(self):
        repo = self.entry_app_repo.get().strip().strip("/")
        self.config["app_github_repo"] = repo
        self.config_mgr.save(self.config)
        self.lbl_app_update_status.configure(
            text=f"v{APP_VERSION} (Đã lưu repo)", text_color="#1f538d"
        )
        self.append_log(f"[CONFIG] Đã lưu GitHub Repo cập nhật App: '{repo}'")

    def open_appdata_dir(self):
        try:
            os.startfile(str(self.ytdlp.app_data_dir))
        except Exception as e:
            self.append_log(f"[ERR] Không thể mở thư mục dữ liệu: {e}")

    def append_log(self, text: str):
        def _write():
            self.txt_log.insert("end", text + "\n")
            self.txt_log.see("end")

        self.after(0, _write)

    def choose_directory(self):
        chosen = ctk.filedialog.askdirectory(initialdir=self.download_dir)
        if chosen:
            self.download_dir = chosen
            self.entry_dir.configure(state="normal")
            self.entry_dir.delete(0, "end")
            self.entry_dir.insert(0, self.download_dir)
            self.entry_dir.configure(state="readonly")

    def update_status(self, text: str, progress: float = None):
        self.lbl_status.configure(text=text)
        if progress is not None:
            self.progress_bar.set(progress)

    def cancel_active_job(self):
        self.cancel_event.set()
        self.btn_cancel.configure(state="disabled")
        self.update_status("Đang dừng tác vụ...", 0)
        self.append_log("[CANCEL] Người dùng yêu cầu dừng tác vụ hiện tại.")
        kill_process_tree(self.active_process)

    # --- Hộp thoại Hướng dẫn sử dụng ---
    def _show_help_dialog(self):
        if self.help_dialog is not None and self.help_dialog.winfo_exists():
            self.help_dialog.lift()
            self.help_dialog.focus()
            return

        dialog = ctk.CTkToplevel(self)
        self.help_dialog = dialog
        dialog.title(f"Hướng dẫn sử dụng — {APP_DISPLAY_NAME}")
        dialog.geometry("740x560")
        dialog.minsize(680, 500)
        dialog.transient(self)
        self._apply_window_icon(dialog)
        dialog.after(250, lambda d=dialog: self._apply_window_icon(d))

        self.update_idletasks()
        x = self.winfo_rootx() + max((self.winfo_width() - 740) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - 560) // 2, 0)
        dialog.geometry(f"740x560+{x}+{y}")

        lbl_title = ctk.CTkLabel(
            dialog,
            text=f"{APP_DISPLAY_NAME} v{APP_VERSION} — Hướng dẫn nhanh",
            font=ctk.CTkFont(size=16, weight="bold"),
        )
        lbl_title.pack(padx=16, pady=(14, 6), anchor="w")

        help_tabs = ctk.CTkTabview(dialog)
        help_tabs.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        sections = [
            (
                "Bắt đầu nhanh",
                "1. TẢI VIDEO / AUDIO ĐƠN LẺ\n"
                "• Dán đường dẫn (YouTube, Facebook, TikTok, Instagram, Bilibili, SoundCloud, v.v.) vào ô nhập link phía trên.\n"
                "• Bấm 'Kiểm tra Info' để xem nhanh tiêu đề, tên kênh, thời lượng và số lượng video.\n"
                "• Chọn thư mục lưu bằng nút 'Thư mục lưu...' (mặc định là thư mục Downloads).\n"
                "• Bấm 'Bắt đầu Tải về' để thực hiện.\n\n"
                "2. TẢI NHIỀU LINK CÙNG LÚC (BATCH QUEUE)\n"
                "• Bấm nút 'Nhiều link ▾' để mở khung hàng đợi.\n"
                "• Dán mỗi đường dẫn trên 1 dòng (hỗ trợ dòng ghi chú bắt đầu bằng dấu # và tự lọc link trùng).\n"
                "• Chương trình sẽ tự động tải tuần tự từng link theo đúng cấu hình đã chọn.\n\n"
                "3. DỪNG / HỦY TÁC VỤ\n"
                "• Khi đang tải hoặc đang chuyển đổi video sang audio, bấm nút 'Dừng / Hủy' màu đỏ ở góc dưới bên phải để ngắt ngay cả tiến trình yt-dlp và FFmpeg.",
            ),
            (
                "Web hỗ trợ",
                "Nhờ sử dụng nhân yt-dlp mới nhất (hơn 1.750 extractor), ứng dụng hỗ trợ tải từ hơn 1.000+ website và nền tảng:\n\n"
                "1. MẠNG XÃ HỘI & VIDEO NGẮN\n"
                "• YouTube (Video, Shorts, Playlist, Livestream, Kênh)\n"
                "• Facebook (Video, Watch, Reels), TikTok, Douyin\n"
                "• Instagram (Reels, Post, Stories), X (Twitter), Threads\n"
                "• Reddit, Pinterest, LinkedIn, Bluesky\n\n"
                "2. VIDEO & LIVESTREAM\n"
                "• Twitch (Livestream, VOD, Clip), Bilibili, Vimeo, Dailymotion\n"
                "• Kick, Rumble, Odysee, Niconico, VK, OK.ru\n\n"
                "3. ÂM THANH & PODCAST\n"
                "• SoundCloud, Bandcamp, Mixcloud, Audiomack, Apple Podcasts\n\n"
                "4. HỌC TẬP, LƯU TRỮ & TRANG WEB KHÁC\n"
                "• TED, Khan Academy, Udemy / Coursera (khi đã đăng nhập qua Cookie)\n"
                "• Loom, Google Drive (link chia sẻ công khai), Dropbox\n"
                "• Generic Extractor: Tự động bắt luồng video/audio (.m3u8 HLS, .mpd DASH, .mp4) nhúng trên nhiều trang báo/blog không khóa DRM.\n\n"
                "5. LƯU Ý QUAN TRỌNG\n"
                "• Nội dung riêng tư / nhóm kín / giới hạn độ tuổi: cần chọn Cookie trình duyệt hoặc file cookies.txt trong tab 'Nâng cao & Cập nhật'.\n"
                "• KHÔNG hỗ trợ các nền tảng mã hóa bản quyền DRM (Netflix, Disney+, Spotify, FPT Play, VieON, phim trả phí...).\n"
                "• Bấm nút 'Danh sách 1.000+ web' bên dưới để xem đầy đủ toàn bộ trang được hỗ trợ.",
            ),
            (
                "Định dạng & Cắt",
                "1. KIỂU TẢI & ĐỘ PHÂN GIẢI\n"
                "• Video + Audio: Tải hình và tiếng tốt nhất theo mức phân giải tối đa (Best, 4K, 2K, 1080p, 720p, ...) rồi ghép vào MP4 / MKV / WebM.\n"
                "• Chỉ Audio (Tách nhạc): Tách riêng âm thanh sang MP3, M4A, FLAC, WAV hoặc Opus với mức Bitrate tùy chọn.\n\n"
                "2. CHẾ ĐỘ TƯƠNG THÍCH CAO (H.264 + AAC)\n"
                "• Nên bật khi tải video về để dựng phim trên Premiere Pro, xem trên iPhone/iPad hoặc TV đời cũ (tránh lỗi codec AV1/VP9/Opus không phát được hình hoặc tiếng).\n\n"
                "3. NGÔN NGỮ ÂM THANH (MULTI-AUDIO YOUTUBE)\n"
                "• Một số video YouTube có nhiều bản lồng tiếng AI. Chọn 'Gốc (Original)' để giữ âm thanh gốc, hoặc chọn mã ngôn ngữ (vi, en, ja, ko, zh...) để ưu tiên đúng luồng tiếng cần lấy.\n\n"
                "4. CẮT ĐOẠN THỜI GIAN & LIVESTREAM\n"
                "• Nhập mốc bắt đầu và kết thúc dạng HH:MM:SS (ví dụ 00:01:30 → 00:04:00) để chỉ tải đúng đoạn cần thiết.\n"
                "• Bật 'Cắt chính xác khung hình' để đoạn cắt khớp thời gian chính xác.\n"
                "• Bật 'Tải Livestream từ đầu' nếu muốn ghi lại buổi phát trực tiếp từ phút đầu tiên.",
            ),
            (
                "Phụ đề & Audio",
                "1. PHỤ ĐỀ (SUBTITLES)\n"
                "• 'Tải phụ đề (Thủ công)': Lấy phụ đề do chủ kênh tự tải lên.\n"
                "• 'Bao gồm phụ đề tự động của YouTube': Lấy thêm phụ đề do YouTube tự tạo.\n"
                "• Kiểu xuất: Có thể nhúng trực tiếp vào video, hoặc xuất ra file .srt / .vtt rời để biên tập và dịch thuật.\n\n"
                "2. SPONSORBLOCK & TÁCH CHAPTER\n"
                "• SponsorBlock: Tự động cắt bỏ đoạn quảng cáo tài trợ, intro/outro hoặc chỉ đánh dấu thành Chapter.\n"
                "• Tách theo Chapter (--split-chapters): Tự động chia 1 video dài (album nhạc, bài giảng, podcast) thành nhiều file nhỏ theo mốc chương.\n\n"
                "3. TAB 'VIDEO → AUDIO' (CHUYỂN ĐỔI OFFLINE)\n"
                "• Cho phép chọn nhiều file video có sẵn trên máy để chuyển đổi hàng loạt sang MP3 / M4A / FLAC / WAV / Opus bằng FFmpeg mà không cần mạng.",
            ),
            (
                "Mạng & Khắc phục",
                "1. COOKIE & XÁC THỰC\n"
                "• Dùng 'Cookie từ trình duyệt' hoặc chọn trực tiếp file 'cookies.txt' (định dạng Netscape).\n"
                "• Khuyên dùng file cookies.txt nếu trình duyệt Chrome/Edge bản mới bật mã hóa khiến app không đọc trực tiếp được cookie (cần thiết cho video riêng tư hoặc giới hạn độ tuổi).\n\n"
                "2. PROXY, ĐA LUỒNG & CHỐNG TẢI TRÙNG\n"
                "• Proxy: Nhập địa chỉ HTTP/SOCKS5 (ví dụ http://127.0.0.1:7890) nếu bị chặn vùng.\n"
                "• Đa luồng mảnh (-N): Chọn 4–8 để tăng tốc rõ rệt khi tải luồng HLS/DASH.\n"
                "• Chống tải trùng: Lưu ID các video đã tải để lần sau chạy lại playlist/kênh sẽ tự bỏ qua video cũ.\n"
                "• Mẫu đặt tên file: Hỗ trợ đánh số thứ tự playlist, thêm ngày đăng, hoặc gom vào thư mục theo kênh/playlist.\n\n"
                "3. XỬ LÝ NHANH LỖI THƯỜNG GẶP\n"
                "• YouTube báo 'This video is not available' / lỗi định dạng: Vào tab 'Nâng cao & Cập nhật' bấm 'Kiểm tra & Cập nhật' để nâng yt-dlp.exe lên bản mới nhất.\n"
                "• Lỗi không đọc được cookie Chrome/Edge: Xuất file cookies.txt từ tiện ích trình duyệt và chọn vào mục 'File cookies.txt'.\n"
                "• Video tải về không mở được / mất tiếng trên iPhone, Premiere: Bật 'Chế độ tương thích cao (H.264 + AAC)'.\n"
                "• Cần chẩn đoán chi tiết: Kiểm tra log đầy đủ ở tab 'Nhật ký (Log)'.\n\n"
                "4. TỰ ĐỘNG CẬP NHẬT & DỮ LIỆU\n"
                f"• Mọi công cụ nền (yt-dlp.exe, ffmpeg.exe, cấu hình) lưu tại: %LOCALAPPDATA%\\{APP_NAME}\n"
                f"• Bản thân ứng dụng tự kiểm tra bản mới qua GitHub: {APP_GITHUB_REPO}",
            ),
        ]

        for tab_title, body_text in sections:
            tab = help_tabs.add(tab_title)
            tb = ctk.CTkTextbox(tab, wrap="word", font=ctk.CTkFont(size=13))
            tb.pack(fill="both", expand=True, padx=6, pady=6)
            tb.insert("1.0", body_text)
            tb.configure(state="disabled")

        bottom_bar = ctk.CTkFrame(dialog, fg_color="transparent")
        bottom_bar.pack(fill="x", padx=16, pady=(0, 14))

        ctk.CTkButton(
            bottom_bar,
            text=f"GitHub: {APP_GITHUB_REPO}",
            fg_color="transparent",
            border_width=1,
            text_color=("#1f538d", "#60a5fa"),
            hover_color=("#e5e7eb", "#1f2937"),
            command=lambda: webbrowser.open(f"https://github.com/{APP_GITHUB_REPO}"),
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            bottom_bar,
            text="Danh sách 1.000+ web",
            fg_color="transparent",
            border_width=1,
            text_color=("#0f766e", "#2dd4bf"),
            hover_color=("#e5e7eb", "#1f2937"),
            command=lambda: webbrowser.open(
                "https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md"
            ),
        ).pack(side="left")

        ctk.CTkButton(
            bottom_bar,
            text="Đóng",
            width=100,
            command=dialog.destroy,
        ).pack(side="right")

    # --- Tự cập nhật App ---
    def _show_app_update_dialog(self, release_info: dict):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Có bản cập nhật mới")
        dialog.geometry("500x360")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        self._apply_window_icon(dialog)
        dialog.after(250, lambda d=dialog: self._apply_window_icon(d))

        self.update_idletasks()
        x = self.winfo_rootx() + max((self.winfo_width() - 500) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - 360) // 2, 0)
        dialog.geometry(f"500x360+{x}+{y}")

        lbl_head = ctk.CTkLabel(
            dialog,
            text=f"Phiên bản mới: v{release_info['tag']} (hiện tại: v{APP_VERSION})",
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        lbl_head.pack(padx=16, pady=(16, 8), anchor="w")

        lbl_sub = ctk.CTkLabel(dialog, text="Nội dung thay đổi (Release Notes):", text_color="gray")
        lbl_sub.pack(padx=16, pady=(0, 4), anchor="w")

        txt_notes = ctk.CTkTextbox(dialog, font=ctk.CTkFont(size=12))
        txt_notes.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        notes = release_info.get("body") or "Không có ghi chú phát hành."
        txt_notes.insert("1.0", notes)
        txt_notes.configure(state="disabled")

        frame_btns = ctk.CTkFrame(dialog, fg_color="transparent")
        frame_btns.pack(fill="x", padx=16, pady=(0, 16))

        def _confirm():
            dialog.destroy()
            self.start_app_update_thread(release_info)

        btn_confirm = ctk.CTkButton(
            frame_btns,
            text="Cập nhật & Khởi động lại",
            height=34,
            font=ctk.CTkFont(weight="bold"),
            fg_color="#2fa572",
            hover_color="#1e7e53",
            command=_confirm,
        )
        btn_confirm.pack(side="right", padx=(8, 0))

        btn_later = ctk.CTkButton(
            frame_btns,
            text="Để sau",
            width=100,
            height=34,
            fg_color="gray",
            hover_color="#555555",
            command=dialog.destroy,
        )
        btn_later.pack(side="right")

    def check_app_update_manual_thread(self):
        repo = self.entry_app_repo.get().strip().strip("/")
        if repo and repo != (self.config.get("app_github_repo") or ""):
            self.config["app_github_repo"] = repo
            self.config_mgr.save(self.config)
        repo = self._get_effective_app_repo()

        if not repo:
            self.lbl_app_update_status.configure(
                text="Chưa nhập GitHub Repo (vd: user/repo)", text_color="red"
            )
            self.append_log(
                "[APP UPDATE] Chưa cấu hình GitHub Repo (username/repo) trong tab Nâng cao & Cập nhật."
            )
            return

        self._set_busy(True)
        self.lbl_app_update_status.configure(text="Đang kiểm tra...", text_color="gray")
        self.append_log(f"[APP UPDATE] Đang kiểm tra bản mới trên {repo}...")

        def _worker():
            try:
                release_info = self.app_updater.fetch_latest_release(repo, timeout=15)
                if parse_version_tuple(release_info["tag"]) > parse_version_tuple(APP_VERSION):
                    self.after(
                        0,
                        lambda tag=release_info["tag"]: self.lbl_app_update_status.configure(
                            text=f"v{APP_VERSION} → Có v{tag}!", text_color="#d97706"
                        ),
                    )
                    self._set_busy(False)
                    self.after(0, lambda ri=release_info: self._show_app_update_dialog(ri))
                    return

                self.after(
                    0,
                    lambda: self.lbl_app_update_status.configure(
                        text=f"v{APP_VERSION} (Mới nhất)", text_color="green"
                    ),
                )
                self.append_log(f"[APP UPDATE] Ứng dụng đã ở phiên bản mới nhất: v{APP_VERSION}")
            except Exception as e:
                err_msg = str(e)
                self.after(
                    0,
                    lambda msg=err_msg: self.lbl_app_update_status.configure(
                        text=f"Lỗi: {msg}", text_color="red"
                    ),
                )
                self.append_log(f"[APP UPDATE ERR] {err_msg}")
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def start_app_update_thread(self, release_info: dict):
        can_replace, reason = self.app_updater.check_can_self_replace()
        if not can_replace:
            self.update_status(reason, 0)
            self.lbl_app_update_status.configure(text="Không thể tự ghi đè", text_color="red")
            self.append_log(f"[APP UPDATE] {reason}")
            if release_info.get("html_url"):
                self.append_log(f"[APP UPDATE] Tải thủ công tại: {release_info['html_url']}")
            return

        self._set_busy(True)
        self.update_status(f"Đang tải bản cập nhật App v{release_info['tag']}...", 0)

        def _worker():
            try:
                def _prog(downloaded, total):
                    if total > 0:
                        ratio = min(max(downloaded / total, 0.0), 1.0)
                        self.after(
                            0,
                            self.update_status,
                            f"Đang tải bản cập nhật App: {ratio * 100:.1f}%",
                            ratio,
                        )

                staged_exe = self.app_updater.download_update(
                    release_info, progress_cb=_prog, log_cb=self.append_log
                )
                target_exe = Path(sys.executable).resolve()
                script_path = self.app_updater.create_updater_script(
                    target_exe, staged_exe, os.getpid()
                )
                self.after(
                    0,
                    self.update_status,
                    "Tải hoàn tất! Đang khởi động lại để cài đặt bản mới...",
                    1.0,
                )
                self.app_updater.launch_updater_script(script_path)
                self.after(150, self._on_close)
            except Exception as e:
                err_msg = str(e)
                self.after(0, self.update_status, f"Cập nhật App thất bại: {err_msg}", 0)
                self.after(
                    0,
                    lambda msg=err_msg: self.lbl_app_update_status.configure(
                        text=f"Lỗi: {msg}", text_color="red"
                    ),
                )
                self.append_log(f"[APP UPDATE ERR] {err_msg}")
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    # --- Chuyển đổi Video -> Audio ---
    def add_convert_files(self):
        paths = ctk.filedialog.askopenfilenames(
            title="Chọn các file Video cần chuyển đổi",
            filetypes=[
                ("Video files", "*.mp4 *.mkv *.webm *.avi *.mov *.flv *.wmv *.m4v *.ts *.3gp"),
                ("All files", "*.*"),
            ],
        )
        if not paths:
            return
        existing = set(self.convert_files)
        for p in paths:
            if p not in existing:
                self.convert_files.append(p)
                existing.add(p)
        self._refresh_convert_list()

    def clear_convert_files(self):
        self.convert_files.clear()
        self._refresh_convert_list()

    def _refresh_convert_list(self):
        count = len(self.convert_files)
        self.lbl_conv_count.configure(text=f"Đã chọn: {count} file")
        self.txt_conv_files.configure(state="normal")
        self.txt_conv_files.delete("1.0", "end")
        if count == 0:
            self.txt_conv_files.insert("1.0", "Chưa có file video nào được chọn.")
        else:
            lines = [
                f"{idx + 1}. {os.path.basename(p)}  ({os.path.dirname(p)})"
                for idx, p in enumerate(self.convert_files)
            ]
            self.txt_conv_files.insert("1.0", "\n".join(lines))
        self.txt_conv_files.configure(state="disabled")

    def _probe_duration(self, file_path: str) -> float:
        if not os.path.isfile(self.ffprobe_exe):
            return 0.0
        try:
            proc = subprocess.run(
                [
                    self.ffprobe_exe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    file_path,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=get_utf8_env(),
                creationflags=SUBPROCESS_FLAGS,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return max(float(proc.stdout.strip()), 0.0)
        except Exception:
            pass
        return 0.0

    def start_convert_thread(self):
        if not self.convert_files:
            self.update_status("Vui lòng chọn ít nhất 1 file video để chuyển đổi!", 0)
            return

        files_snapshot = list(self.convert_files)
        codec = self.combo_conv_codec.get()
        bitrate = self.combo_conv_bitrate.get()
        same_dir = bool(self.chk_conv_same_dir.get())

        self.cancel_event.clear()
        self._set_busy(True, cancellable=True)
        self.update_status(f"Chuẩn bị chuyển đổi {len(files_snapshot)} file...", 0)
        threading.Thread(
            target=self._convert_worker,
            args=(files_snapshot, codec, bitrate, same_dir),
            daemon=True,
        ).start()

    def _convert_worker(self, files: list[str], codec: str, bitrate: str, same_dir: bool):
        try:
            if not self.ffmpeg_mgr.is_installed():
                self.ffmpeg_mgr.ensure_installed(log_cb=self.append_log)
            self.ffmpeg_dir = str(self.ffmpeg_mgr.bin_dir)
            self.ffmpeg_exe = str(self.ffmpeg_mgr.ffmpeg_path)
            self.ffprobe_exe = str(self.ffmpeg_mgr.ffprobe_path)
        except Exception as e:
            err_msg = str(e)
            self.after(0, self.update_status, f"Không thể cài đặt FFmpeg: {err_msg}", 0)
            self.append_log(f"[CONVERT ERR] {err_msg}")
            self._set_busy(False)
            return

        if not os.path.isfile(self.ffmpeg_exe):
            self.after(0, self.update_status, "Không tìm thấy ffmpeg.exe!", 0)
            self.append_log(f"[CONVERT ERR] Missing ffmpeg at {self.ffmpeg_exe}")
            self._set_busy(False)
            return

        codec_args_map = {
            "mp3": ["-c:a", "libmp3lame", "-b:a", f"{bitrate}k"],
            "m4a": ["-c:a", "aac", "-b:a", f"{bitrate}k"],
            "opus": ["-c:a", "libopus", "-b:a", f"{bitrate}k"],
            "flac": ["-c:a", "flac"],
            "wav": ["-c:a", "pcm_s16le"],
        }
        codec_args = codec_args_map.get(codec, ["-c:a", "libmp3lame", "-b:a", f"{bitrate}k"])

        total = len(files)
        succeeded = 0
        failed = 0

        try:
            for idx, src_str in enumerate(files):
                if self.cancel_event.is_set():
                    break

                src_path = Path(src_str)
                if not src_path.is_file():
                    failed += 1
                    self.append_log(f"[CONVERT ERR] Không tìm thấy file: {src_str}")
                    continue

                out_dir = src_path.parent if same_dir else Path(self.download_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = out_dir / f"{src_path.stem}.{codec}"
                if out_path.resolve() == src_path.resolve():
                    out_path = out_dir / f"{src_path.stem}_converted.{codec}"

                duration = self._probe_duration(str(src_path))
                self.append_log(
                    f"[CONVERT {idx + 1}/{total}] {src_path.name} -> {out_path}"
                )
                self.after(
                    0,
                    self.update_status,
                    f"Đang chuyển đổi [{idx + 1}/{total}] {src_path.name}...",
                    idx / total,
                )

                cmd = [
                    self.ffmpeg_exe,
                    "-y",
                    "-i",
                    str(src_path),
                    "-vn",
                    *codec_args,
                    "-v",
                    "error",
                    "-progress",
                    "pipe:1",
                    "-nostats",
                    str(out_path),
                ]

                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=get_utf8_env(),
                    creationflags=SUBPROCESS_FLAGS,
                )
                self.active_process = proc

                error_lines = []
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        if self.cancel_event.is_set():
                            break
                        line = raw_line.strip()
                        if not line:
                            continue
                        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                            val_str = line.split("=", 1)[1]
                            try:
                                sec = int(val_str) / 1_000_000.0
                                if duration > 0:
                                    file_ratio = min(max(sec / duration, 0.0), 1.0)
                                    overall = (idx + file_ratio) / total
                                    self.after(
                                        0,
                                        self.update_status,
                                        f"Đang chuyển đổi [{idx + 1}/{total}] {src_path.name}: {file_ratio * 100:.1f}%",
                                        overall,
                                    )
                            except ValueError:
                                pass
                        elif "=" not in line:
                            error_lines.append(line)
                            self.append_log(f"[FFMPEG] {line}")

                rc = proc.wait()
                self.active_process = None
                if self.cancel_event.is_set():
                    break
                if rc == 0 and out_path.exists():
                    succeeded += 1
                    self.append_log(f"[CONVERT OK] Đã tạo: {out_path}")
                else:
                    failed += 1
                    detail = error_lines[-1] if error_lines else f"Exit code {rc}"
                    self.append_log(f"[CONVERT ERR] Thất bại ({src_path.name}): {detail}")

            if self.cancel_event.is_set():
                self.after(0, self.update_status, "Đã hủy chuyển đổi.", 0)
            elif failed == 0:
                self.after(
                    0,
                    self.update_status,
                    f"Hoàn thành chuyển đổi {succeeded}/{total} file!",
                    1.0,
                )
            else:
                self.after(
                    0,
                    self.update_status,
                    f"Hoàn tất: {succeeded} thành công, {failed} lỗi (xem tab Nhật ký).",
                    1.0 if succeeded > 0 else 0.0,
                )
        except Exception as e:
            err_msg = str(e)
            self.after(0, self.update_status, f"Lỗi chuyển đổi: {err_msg}", 0)
            self.append_log(f"[CONVERT FATAL] {err_msg}")
        finally:
            self.active_process = None
            self._set_busy(False)

    # --- Cập nhật yt-dlp.exe ---
    def check_update_thread(self):
        self._set_busy(True)
        self.lbl_update_status.configure(text="Đang kiểm tra...", text_color="gray")
        self.append_log("[UPDATE] Đang kiểm tra phiên bản yt-dlp.exe mới nhất trên GitHub...")

        def _worker():
            try:
                current_ver = self.ytdlp.get_version()
                release_info = self.ytdlp.fetch_latest_release()
                latest_tag = release_info["tag"]

                needs_download = (not self.ytdlp.exe_path.exists()) or (
                    parse_version_tuple(latest_tag) > parse_version_tuple(current_ver)
                )

                if needs_download:
                    self.append_log(
                        f"[UPDATE] Phát hiện bản mới: v{latest_tag} (hiện tại: {current_ver})"
                    )
                    self.after(
                        0,
                        lambda tag=latest_tag: self.lbl_update_status.configure(
                            text=f"Đang tải v{tag}...", text_color="#1f538d"
                        ),
                    )

                    def _prog(downloaded, total):
                        if total > 0:
                            ratio = min(max(downloaded / total, 0.0), 1.0)
                            self.after(
                                0,
                                self.update_status,
                                f"Đang cập nhật yt-dlp.exe: {ratio * 100:.1f}%",
                                ratio,
                            )

                    new_ver = self.ytdlp.download_latest(
                        release_info=release_info,
                        progress_cb=_prog,
                        log_cb=self.append_log,
                    )
                    self.after(
                        0,
                        lambda v=new_ver: self._apply_version_ui(
                            v, f"v{v} (Đã cập nhật - Dùng ngay)", "green"
                        ),
                    )
                    self.after(
                        0,
                        self.update_status,
                        f"Đã cập nhật yt-dlp.exe lên v{new_ver} (không cần khởi động lại).",
                        1.0,
                    )
                else:
                    self.after(
                        0,
                        lambda v=current_ver: self._apply_version_ui(
                            v, f"v{v} (Mới nhất)", "green"
                        ),
                    )
                    self.append_log(f"[UPDATE] yt-dlp.exe đã ở phiên bản mới nhất: v{current_ver}")
            except Exception as e:
                err_msg = str(e)
                self.after(
                    0,
                    lambda msg=err_msg: self.lbl_update_status.configure(
                        text=f"Lỗi: {msg}", text_color="red"
                    ),
                )
                self.append_log(f"[UPDATE ERR] {err_msg}")
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    # --- Kiểm tra thông tin URL ---
    def inspect_url_thread(self):
        url = self.entry_url.get().strip()
        if not url:
            urls = parse_url_queue("", self.txt_batch_urls.get("1.0", "end"))
            if urls:
                url = urls[0]
        if not url:
            self.lbl_media_info.configure(
                text="Vui lòng nhập đường dẫn trước khi kiểm tra!", text_color="red"
            )
            return

        cookies_file = self.entry_cookies_file.get().strip()
        browser = self.combo_browser.get()
        proxy = self.entry_proxy.get().strip()

        self._set_busy(True)
        self.lbl_media_info.configure(text="Đang lấy thông tin metadata...", text_color="gray")

        def _worker():
            try:
                if not self.ffmpeg_mgr.is_installed():
                    self.ffmpeg_mgr.ensure_installed(log_cb=self.append_log)
                self.ffmpeg_dir = str(self.ffmpeg_mgr.bin_dir)
                self.ytdlp.ensure_installed(log_cb=self.append_log)

                cmd = self.ytdlp.build_base_args(self.ffmpeg_dir) + [
                    "--dump-single-json",
                    "--flat-playlist",
                    "--no-warnings",
                ]
                if cookies_file:
                    cmd.extend(["--cookies", cookies_file])
                elif browser != "Không dùng":
                    cmd.extend(["--cookies-from-browser", browser])
                if proxy:
                    cmd.extend(["--proxy", proxy])
                cmd.append(url)

                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=get_utf8_env(),
                    creationflags=SUBPROCESS_FLAGS,
                )
                if proc.returncode != 0:
                    err_text = (proc.stderr or proc.stdout or f"Exit code {proc.returncode}").strip()
                    raise RuntimeError(err_text.splitlines()[-1] if err_text else "Lỗi không xác định")

                info = json.loads(proc.stdout)
                title = info.get("title", "N/A")
                uploader = info.get("uploader") or info.get("channel") or "N/A"
                duration = info.get("duration")
                dur_str = (
                    f"{int(duration) // 60}:{int(duration) % 60:02d}"
                    if duration
                    else "Livestream / Playlist"
                )
                entries_count = len(info.get("entries", [])) if "entries" in info else 1

                msg = f"Tiêu đề: {title} | Kênh: {uploader} | Thời lượng: {dur_str}"
                if entries_count > 1:
                    msg += f" | Danh sách: {entries_count} video"

                self.after(
                    0, lambda m=msg: self.lbl_media_info.configure(text=m, text_color="#1f538d")
                )
                self.append_log(f"Metadata fetched: {title}")
            except Exception as e:
                err_msg = str(e)
                self.after(
                    0,
                    lambda m=err_msg: self.lbl_media_info.configure(
                        text=f"Lỗi: {m}", text_color="red"
                    ),
                )
                self.append_log(f"Inspect Error: {err_msg}")
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    # --- Tải Video / Audio qua yt-dlp.exe ---
    def _collect_download_opts(self) -> dict:
        frag_raw = self.combo_fragments.get().split()[0]
        concurrent_fragments = int(frag_raw) if frag_raw.isdigit() else 1

        return {
            "download_dir": self.download_dir,
            "mode": self.combo_mode.get(),
            "v_container": self.combo_vcodec.get(),
            "res": self.combo_res.get(),
            "a_codec": self.combo_acodec.get(),
            "a_bitrate": self.combo_abitrate.get(),
            "audio_lang": self.combo_audio_lang.get(),
            "compat_h264": bool(self.chk_compat_h264.get()),
            "section_start": self.entry_sec_start.get(),
            "section_end": self.entry_sec_end.get(),
            "force_keyframes": bool(self.chk_force_keyframes.get()),
            "live_from_start": bool(self.chk_live_from_start.get()),
            "embed_metadata": bool(self.chk_metadata.get()),
            "embed_thumbnail": bool(self.chk_thumbnail.get()),
            "split_chapters": bool(self.chk_split_chapters.get()),
            "write_subs": bool(self.chk_subtitles.get()),
            "write_auto_subs": bool(self.chk_auto_subs.get()),
            "sub_langs": self.entry_sub_lang.get(),
            "sub_mode": self.combo_sub_mode.get(),
            "sponsorblock": self.combo_sponsorblock.get(),
            "cookies_file": self.entry_cookies_file.get(),
            "browser": self.combo_browser.get(),
            "proxy": self.entry_proxy.get(),
            "concurrent_fragments": concurrent_fragments,
            "allow_playlist": bool(self.chk_playlist.get()),
            "playlist_start": self.entry_start.get(),
            "playlist_end": self.entry_end.get(),
            "use_archive": bool(self.chk_archive.get()),
            "archive_path": str(self.archive_path),
            "outtmpl_key": self.combo_outtmpl.get(),
            "rate_limit": self.entry_ratelimit.get(),
        }

    def start_download_thread(self):
        urls = parse_url_queue(self.entry_url.get(), self.txt_batch_urls.get("1.0", "end"))
        if not urls:
            self.update_status("Vui lòng nhập ít nhất 1 đường dẫn hợp lệ!", 0)
            return

        opts = self._collect_download_opts()
        self.cancel_event.clear()
        self._set_busy(True, cancellable=True)
        self.update_status(f"Khởi tạo cấu hình tải ({len(urls)} link)...", 0)
        threading.Thread(target=self._download_worker, args=(urls, opts), daemon=True).start()

    def _download_worker(self, urls: list[str], opts: dict):
        try:
            if not self.ffmpeg_mgr.is_installed():
                self.ffmpeg_mgr.ensure_installed(log_cb=self.append_log)
            self.ffmpeg_dir = str(self.ffmpeg_mgr.bin_dir)
            self.ffmpeg_exe = str(self.ffmpeg_mgr.ffmpeg_path)
            self.ffprobe_exe = str(self.ffmpeg_mgr.ffprobe_path)

            self.ytdlp.ensure_installed(log_cb=self.append_log)
            base_args = self.ytdlp.build_base_args(self.ffmpeg_dir)

            total = len(urls)
            succeeded = 0
            failed = 0
            last_error = ""

            for idx, url in enumerate(urls):
                if self.cancel_event.is_set():
                    break

                prefix = f"[{idx + 1}/{total}] " if total > 1 else ""
                cmd = build_ytdlp_download_args(base_args, opts, url)
                self.append_log(f"Starting job {prefix}{url}")
                self.after(0, self.update_status, f"{prefix}Đang chuẩn bị tải...", 0)

                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=get_utf8_env(),
                    creationflags=SUBPROCESS_FLAGS,
                )
                self.active_process = proc

                last_error_line = ""
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        if self.cancel_event.is_set():
                            break
                        line = raw_line.strip()
                        if not line:
                            continue

                        if line.startswith("HLD_PROG|"):
                            parts = line.split("|")
                            if len(parts) >= 7:
                                pct_str, speed_str, eta_str, dl_s, tot_s, est_s = parts[1:7]
                                ratio = self._compute_download_ratio(pct_str, dl_s, tot_s, est_s)
                                percent = ratio * 100
                                speed = speed_str.strip() or "N/A"
                                eta = eta_str.strip() or "N/A"
                                msg = f"{prefix}Đang tải: {percent:.1f}% | Tốc độ: {speed} | Còn lại: {eta}"
                                self.after(0, self.update_status, msg, ratio)
                        else:
                            self.append_log(line)
                            if "ERROR:" in line:
                                last_error_line = line
                            if any(
                                tag in line
                                for tag in (
                                    "[Merger]",
                                    "[ExtractAudio]",
                                    "[EmbedThumbnail]",
                                    "[SplitChapters]",
                                    "[SponsorBlock]",
                                    "[Fixup",
                                )
                            ):
                                self.after(
                                    0,
                                    self.update_status,
                                    f"{prefix}Đang xử lý hậu kỳ & ghép file bằng FFmpeg...",
                                    1.0,
                                )

                rc = proc.wait()
                self.active_process = None
                if self.cancel_event.is_set():
                    break

                if rc == 0:
                    succeeded += 1
                    self.append_log(f"Job {prefix}finished successfully.")
                else:
                    failed += 1
                    last_error = last_error_line or f"yt-dlp thoát với mã lỗi {rc}"
                    self.append_log(f"Job {prefix}failed: {last_error}")

            if self.cancel_event.is_set():
                self.after(0, self.update_status, "Đã hủy tác vụ tải.", 0)
            elif total == 1 and failed == 1:
                self.after(0, self.update_status, f"Thất bại: {last_error}", 0)
            elif failed == 0:
                summary = (
                    f"Hoàn thành! Đã lưu vào {opts['download_dir']}"
                    if total == 1
                    else f"Hoàn thành tất cả {succeeded}/{total} link! Đã lưu vào {opts['download_dir']}"
                )
                self.after(0, self.update_status, summary, 1.0)
            else:
                self.after(
                    0,
                    self.update_status,
                    f"Hoàn tất hàng đợi: {succeeded} thành công, {failed} lỗi (xem tab Nhật ký).",
                    1.0 if succeeded > 0 else 0.0,
                )
        except Exception as e:
            err_msg = str(e)
            self.after(0, self.update_status, f"Thất bại: {err_msg}", 0)
            self.append_log(f"Fatal Error: {err_msg}")
        finally:
            self.active_process = None
            self._set_busy(False)

    @staticmethod
    def _compute_download_ratio(pct_str: str, dl_s: str, tot_s: str, est_s: str) -> float:
        try:
            dl = float(dl_s)
            tot = float(tot_s) if tot_s not in ("", "NA", "None") else float(est_s)
            if tot > 0:
                return min(max(dl / tot, 0.0), 1.0)
        except (ValueError, TypeError):
            pass

        cleaned = pct_str.strip().rstrip("%").strip()
        try:
            return min(max(float(cleaned) / 100.0, 0.0), 1.0)
        except ValueError:
            return 0.0


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HLD.Media.Multitools.App")
        except Exception:
            pass
    app = AdvancedDownloaderApp()
    app.mainloop()
