"""
Dependency Manager for YT-DLP GUI.
Manages resolution, detection, and in-app updating of yt-dlp and ffmpeg.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional, Tuple

import yt_dlp


def get_app_dir() -> Path:
    """Directory where the running executable or main script lives."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def get_user_bin_dir() -> Path:
    """Directory in AppData for managed binaries (%APPDATA%\\MultiStep\\bin)."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            path = Path(appdata) / "MultiStep" / "bin"
        else:
            path = Path.home() / ".multistep" / "bin"
    else:
        path = Path.home() / ".local" / "share" / "multistep" / "bin"

    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return path


class DependencyManager:
    """Handles locating and auto-updating yt-dlp and ffmpeg binaries."""

    YTDLP_LATEST_RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
    YTDLP_EXE_DOWNLOAD_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
    FFMPEG_ZIP_DOWNLOAD_URL = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"

    @classmethod
    def find_ffmpeg(cls) -> Optional[str]:
        """
        Searches for ffmpeg.exe in:
        1. App directory (portable mode alongside the .exe)
        2. %APPDATA%/YtDlpGui/bin/ffmpeg.exe
        3. System PATH
        """
        # 1. Alongside .exe
        local_exe = get_app_dir() / "ffmpeg.exe"
        if local_exe.exists():
            return str(local_exe)

        # 2. In user AppData bin
        bin_exe = get_user_bin_dir() / "ffmpeg.exe"
        if bin_exe.exists():
            return str(bin_exe)

        # 3. System PATH
        path_which = shutil.which("ffmpeg")
        if path_which:
            return path_which

        return None

    @classmethod
    def find_ytdlp_binary(cls) -> Optional[str]:
        """
        Searches for external yt-dlp.exe:
        1. In user AppData bin
        2. Alongside .exe
        3. In system PATH
        """
        bin_exe = get_user_bin_dir() / "yt-dlp.exe"
        if bin_exe.exists():
            return str(bin_exe)

        local_exe = get_app_dir() / "yt-dlp.exe"
        if local_exe.exists():
            return str(local_exe)

        path_which = shutil.which("yt-dlp")
        if path_which:
            return path_which

        return None

    @classmethod
    def get_current_ytdlp_version(cls) -> str:
        """Returns the version of yt-dlp currently active."""
        external_bin = cls.find_ytdlp_binary()
        if external_bin:
            try:
                creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                out = subprocess.check_output(
                    [external_bin, "--version"],
                    text=True,
                    creationflags=creationflags,
                    timeout=5,
                ).strip()
                return f"{out} (Updated)"
            except Exception:
                pass
        return getattr(yt_dlp.version, "__version__", "bundled")

    @classmethod
    def check_latest_ytdlp_version(cls) -> Optional[str]:
        """Queries GitHub for the latest release tag name of yt-dlp."""
        try:
            req = urllib.request.Request(
                cls.YTDLP_LATEST_RELEASE_API,
                headers={"User-Agent": "YtDlpGui-Updater"}
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("tag_name")
        except Exception as e:
            print(f"[DependencyManager] Check update error: {e}")
            return None

    @classmethod
    def update_ytdlp_async(
        cls,
        on_progress: Optional[Callable[[float, str], None]] = None,
        on_complete: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        """Downloads latest yt-dlp.exe in a background thread."""
        def _worker():
            try:
                target_dir = get_user_bin_dir()
                target_file = target_dir / "yt-dlp.exe"
                temp_file = target_dir / "yt-dlp.tmp"

                if on_progress:
                    on_progress(10.0, "Connecting to GitHub...")

                req = urllib.request.Request(
                    cls.YTDLP_EXE_DOWNLOAD_URL,
                    headers={"User-Agent": "YtDlpGui-Updater"}
                )

                with urllib.request.urlopen(req, timeout=30) as resp:
                    total_size = int(resp.headers.get("content-length", 0))
                    downloaded = 0
                    chunk_size = 64 * 1024

                    with open(temp_file, "wb") as f:
                        while True:
                            chunk = resp.read(chunk_size)
                            if not chunk:
                                break
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total_size > 0 and on_progress:
                                pct = min(95.0, (downloaded / total_size) * 100.0)
                                on_progress(pct, f"Downloading: {downloaded / 1024 / 1024:.1f} MB / {total_size / 1024 / 1024:.1f} MB")

                if temp_file.exists():
                    if target_file.exists():
                        try:
                            target_file.unlink()
                        except Exception:
                            pass
                    temp_file.replace(target_file)

                # Verify downloaded binary
                creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                ver = subprocess.check_output(
                    [str(target_file), "--version"],
                    text=True,
                    creationflags=creationflags,
                    timeout=5,
                ).strip()

                if on_progress:
                    on_progress(100.0, f"Updated to {ver}!")
                if on_complete:
                    on_complete(True, ver)

            except Exception as e:
                print(f"[DependencyManager] Update failed: {e}")
                if on_complete:
                    on_complete(False, str(e))

        threading.Thread(target=_worker, daemon=True).start()

    @classmethod
    def download_ffmpeg_async(
        cls,
        on_progress: Optional[Callable[[float, str], None]] = None,
        on_complete: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        """Downloads portable FFmpeg build in a background thread and extracts to AppData bin."""
        def _worker():
            try:
                target_dir = get_user_bin_dir()
                temp_zip = target_dir / "ffmpeg.zip"

                if on_progress:
                    on_progress(5.0, "Connecting to FFmpeg builds...")

                req = urllib.request.Request(
                    cls.FFMPEG_ZIP_DOWNLOAD_URL,
                    headers={"User-Agent": "YtDlpGui-Downloader"}
                )

                with urllib.request.urlopen(req, timeout=60) as resp:
                    total_size = int(resp.headers.get("content-length", 0))
                    downloaded = 0
                    chunk_size = 128 * 1024

                    with open(temp_zip, "wb") as f:
                        while True:
                            chunk = resp.read(chunk_size)
                            if not chunk:
                                break
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total_size > 0 and on_progress:
                                pct = min(90.0, (downloaded / total_size) * 100.0)
                                on_progress(pct, f"Downloading FFmpeg: {downloaded / 1024 / 1024:.1f} MB")

                if on_progress:
                    on_progress(92.0, "Extracting ffmpeg.exe...")

                with zipfile.ZipFile(temp_zip, "r") as z:
                    for member in z.namelist():
                        filename = os.path.basename(member)
                        if filename in ("ffmpeg.exe", "ffprobe.exe"):
                            source = z.open(member)
                            target_dest = target_dir / filename
                            with open(target_dest, "wb") as out_f:
                                shutil.copyfileobj(source, out_f)

                if temp_zip.exists():
                    try:
                        temp_zip.unlink()
                    except Exception:
                        pass

                ffmpeg_exe = target_dir / "ffmpeg.exe"
                if ffmpeg_exe.exists():
                    if on_progress:
                        on_progress(100.0, "FFmpeg installed successfully!")
                    if on_complete:
                        on_complete(True, str(ffmpeg_exe))
                else:
                    raise FileNotFoundError("ffmpeg.exe could not be extracted from the archive.")

            except Exception as e:
                print(f"[DependencyManager] FFmpeg download failed: {e}")
                if on_complete:
                    on_complete(False, str(e))

        threading.Thread(target=_worker, daemon=True).start()
