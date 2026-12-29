"""
Downloader and Transcoder Engine for YT-DLP GUI.
Wraps yt-dlp and ffmpeg with real-time callbacks and threading support.
"""

import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import yt_dlp
from dependency_manager import DependencyManager


class DownloaderLogger:
    """Redirects yt-dlp log messages to a callback function."""

    def __init__(self, log_callback: Optional[Callable[[str], None]] = None):
        self.log_callback = log_callback

    def debug(self, msg: str):
        if msg.startswith("[debug] "):
            return
        if self.log_callback:
            self.log_callback(msg)

    def info(self, msg: str):
        if self.log_callback:
            self.log_callback(msg)

    def warning(self, msg: str):
        if self.log_callback:
            self.log_callback(f"[Warning] {msg}")

    def error(self, msg: str):
        if self.log_callback:
            self.log_callback(f"[Error] {msg}")


class MediaDownloader:
    """Handles downloading media via yt-dlp and post-conversion via ffmpeg."""

    def __init__(
        self,
        on_progress: Optional[Callable[[float, str, str, str], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        on_complete: Optional[Callable[[bool, Optional[str], str], None]] = None,
    ):
        """
        Args:
            on_progress: Callable(percentage: float 0-100, status_text: str, speed_text: str, eta_text: str)
            on_log: Callable(message: str)
            on_complete: Callable(success: bool, final_filepath: Optional[str], summary_message: str)
        """
        self.on_progress = on_progress
        self.on_log = on_log
        self.on_complete = on_complete
        self.is_cancelled = False
        self._current_process: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None

    def log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)

    def update_progress(self, percent: float, status: str = "", speed: str = "", eta: str = "") -> None:
        if self.on_progress:
            self.on_progress(percent, status, speed, eta)

    def notify_complete(self, success: bool, filepath: Optional[str], message: str) -> None:
        if self.on_complete:
            self.on_complete(success, filepath, message)

    def cancel(self) -> None:
        """Signals cancellation to active download or conversion."""
        self.is_cancelled = True
        self.log("⚠️ Cancellation requested...")
        if self._current_process and self._current_process.poll() is None:
            try:
                self._current_process.terminate()
            except Exception as e:
                self.log(f"Error terminating ffmpeg process: {e}")

    def start_download_async(
        self,
        url: str,
        download_dir: str,
        media_type: str = "video",
        video_quality: str = "best",
        audio_format: str = "mp3",
        convert_for_editor: bool = False,
    ) -> None:
        """Starts the download process in a background thread."""
        self.is_cancelled = False
        self._thread = threading.Thread(
            target=self._run_download,
            args=(url, download_dir, media_type, video_quality, audio_format, convert_for_editor),
            daemon=True,
        )
        self._thread.start()

    def start_convert_async(
        self,
        input_filepath: str,
        output_filepath: Optional[str] = None,
        mode: str = "video_mp4",
    ) -> None:
        """Starts standalone media conversion in a background thread."""
        self.is_cancelled = False
        self._thread = threading.Thread(
            target=self._run_convert_standalone,
            args=(input_filepath, output_filepath, mode),
            daemon=True,
        )
        self._thread.start()

    def _progress_hook(self, d: Dict[str, Any]) -> None:
        """yt-dlp progress hook callback."""
        if self.is_cancelled:
            raise yt_dlp.utils.DownloadCancelled("Download cancelled by user.")

        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            if total > 0:
                percent = (downloaded / total) * 100.0
            else:
                percent_str = d.get("_percent_str", "0%").replace("%", "").strip()
                try:
                    percent = float(percent_str)
                except ValueError:
                    percent = 0.0

            speed = d.get("_speed_str", "").strip()
            eta = d.get("_eta_str", "").strip()
            filename = os.path.basename(d.get("filename", "media"))

            self.update_progress(percent, f"Downloading: {filename}", speed, f"ETA: {eta}" if eta else "")
        elif status == "finished":
            self.update_progress(100.0, "Download finished. Processing...", "", "")

    def _run_download(
        self,
        url: str,
        download_dir: str,
        media_type: str,
        video_quality: str,
        audio_format: str,
        convert_for_editor: bool,
    ) -> None:
        """Executes download task."""
        try:
            self.log(f"--- Starting Download Task ---")
            self.log(f"Target URL: {url}")
            self.log(f"Output Directory: {download_dir}")
            self.log(f"Mode: {media_type.capitalize()} | Convert for Editor: {convert_for_editor}")

            if not os.path.exists(download_dir):
                os.makedirs(download_dir, exist_ok=True)

            outtmpl = os.path.join(download_dir, "%(title)s.%(ext)s")

            ffmpeg_path = DependencyManager.find_ffmpeg()
            if ffmpeg_path:
                self.log(f"FFmpeg engine: {ffmpeg_path}")
            else:
                self.log("⚠️ FFmpeg not detected! Format merging may be limited.")

            ydl_opts: Dict[str, Any] = {
                "outtmpl": outtmpl,
                "progress_hooks": [self._progress_hook],
                "logger": DownloaderLogger(self.log),
                "noplaylist": True,
                "windowsfilenames": True,
            }
            if ffmpeg_path:
                ydl_opts["ffmpeg_location"] = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path

            if media_type == "video":
                # Quality specification
                if video_quality == "1080p":
                    format_spec = "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
                elif video_quality == "720p":
                    format_spec = "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
                elif video_quality == "480p":
                    format_spec = "bestvideo[height<=480]+bestaudio/best[height<=480]/best"
                else:  # "best"
                    format_spec = "bestvideo+bestaudio/best"

                ydl_opts["format"] = format_spec
                ydl_opts["merge_output_format"] = "mp4"
            else:  # "audio"
                ydl_opts["format"] = "bestaudio/best"
                ydl_opts["postprocessors"] = [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": audio_format,
                        "preferredquality": "192",
                    }
                ]

            self.update_progress(0.0, "Querying media metadata...", "", "")

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if not info:
                    raise RuntimeError("Failed to retrieve media information from URL.")

                downloaded_file = ydl.prepare_filename(info)

                # Adjust extension if merged format or audio postprocessed
                if media_type == "video":
                    base_path, _ = os.path.splitext(downloaded_file)
                    downloaded_file = f"{base_path}.mp4"
                else:
                    base_path, _ = os.path.splitext(downloaded_file)
                    downloaded_file = f"{base_path}.{audio_format}"

            if not os.path.exists(downloaded_file):
                # Search if name was sanitized or changed slightly
                base = os.path.splitext(downloaded_file)[0]
                possible = [f for f in os.listdir(download_dir) if f.startswith(os.path.basename(base))]
                if possible:
                    downloaded_file = os.path.join(download_dir, possible[0])

            self.log(f"✅ Download completed: {downloaded_file}")

            # Optional post-download conversion for video editor
            final_file = downloaded_file
            if media_type == "video" and convert_for_editor:
                if self.is_cancelled:
                    raise yt_dlp.utils.DownloadCancelled("Operation cancelled.")
                
                self.log(f"🎬 Starting video re-encoding for video editor compatibility...")
                converted_file = self._convert_with_ffmpeg(downloaded_file)
                if converted_file and os.path.exists(converted_file):
                    final_file = converted_file
                    self.log(f"✅ Editable file ready: {final_file}")

            self.update_progress(100.0, "Completed successfully!", "", "")
            self.notify_complete(True, final_file, f"Successfully processed: {os.path.basename(final_file)}")

        except yt_dlp.utils.DownloadCancelled:
            self.log("🛑 Download was cancelled by user.")
            self.update_progress(0.0, "Cancelled", "", "")
            self.notify_complete(False, None, "Operation cancelled by user.")
        except Exception as e:
            self.log(f"❌ Error during processing: {e}")
            self.update_progress(0.0, "Error occurred", "", "")
            self.notify_complete(False, None, str(e))

    def _run_ffmpeg_process(
        self,
        cmd: list,
        output_path: str,
        start_status: str,
        progress_prefix: str,
    ) -> str:
        """Runs an ffmpeg command with progress parsing and cancellation support."""
        self.log(f"Executing: {' '.join(cmd)}")
        self.update_progress(10.0, start_status, "", "")

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

        self._current_process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

        # Parse duration and time for progress estimation
        duration_sec = 0.0
        time_regex = re.compile(r"time=(\d+):(\d+):(\d+\.\d+)")
        duration_regex = re.compile(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)")

        if self._current_process.stdout:
            for line in self._current_process.stdout:
                line_str = line.strip()
                if not line_str:
                    continue

                if "Duration:" in line_str and duration_sec == 0.0:
                    m = duration_regex.search(line_str)
                    if m:
                        h, mins, s = m.groups()
                        duration_sec = int(h) * 3600 + int(mins) * 60 + float(s)

                if "time=" in line_str:
                    m = time_regex.search(line_str)
                    if m and duration_sec > 0:
                        h, mins, s = m.groups()
                        current_sec = int(h) * 3600 + int(mins) * 60 + float(s)
                        pct = min(99.0, max(1.0, (current_sec / duration_sec) * 100.0))
                        self.update_progress(pct, f"{progress_prefix}: {pct:.1f}%", "", "")
                    self.log(line_str)
                elif any(k in line_str for k in ["Error", "error", "Invalid", "Conversion failed"]):
                    self.log(f"[FFmpeg] {line_str}")

        self._current_process.wait()
        returncode = self._current_process.returncode
        self._current_process = None

        if self.is_cancelled:
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except Exception:
                    pass
            raise yt_dlp.utils.DownloadCancelled("Encoding cancelled by user.")

        if returncode != 0:
            raise RuntimeError(f"FFmpeg encoding failed with exit code {returncode}.")

        return output_path

    def _convert_with_ffmpeg(self, input_path: str, output_path: Optional[str] = None) -> Optional[str]:
        """
        Runs: ffmpeg -i '<input>' -c:v libx264 -crf 23 -c:a aac -b:a 192k -y '<output>'
        """
        if not output_path:
            base, _ = os.path.splitext(input_path)
            output_path = f"{base}_editable.mp4"

        ffmpeg_cmd = DependencyManager.find_ffmpeg()
        if not ffmpeg_cmd:
            raise FileNotFoundError(
                "FFmpeg executable not found. Please place ffmpeg.exe next to the app or click 'Auto-Download FFmpeg'."
            )

        cmd = [
            ffmpeg_cmd,
            "-i", input_path,
            "-c:v", "libx264",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "192k",
            "-y",
            output_path,
        ]

        return self._run_ffmpeg_process(
            cmd=cmd,
            output_path=output_path,
            start_status="Re-encoding for editor (libx264 / AAC)...",
            progress_prefix="Encoding video",
        )

    def _convert_ogg_to_wav_with_ffmpeg(self, input_path: str, output_path: Optional[str] = None) -> Optional[str]:
        """
        Runs: ffmpeg -i '<input>' -c:a pcm_s16le -y '<output>.wav'
        """
        if not output_path:
            base, ext = os.path.splitext(input_path)
            if ext.lower() == ".wav":
                output_path = f"{base}_converted.wav"
            else:
                output_path = f"{base}.wav"

        ffmpeg_cmd = DependencyManager.find_ffmpeg()
        if not ffmpeg_cmd:
            raise FileNotFoundError(
                "FFmpeg executable not found. Please place ffmpeg.exe next to the app or click 'Auto-Download FFmpeg'."
            )

        cmd = [
            ffmpeg_cmd,
            "-i", input_path,
            "-c:a", "pcm_s16le",
            "-y",
            output_path,
        ]

        return self._run_ffmpeg_process(
            cmd=cmd,
            output_path=output_path,
            start_status="Converting OGG to WAV (PCM 16-bit)...",
            progress_prefix="Converting audio",
        )

    def _run_convert_standalone(
        self,
        input_filepath: str,
        output_filepath: Optional[str],
        mode: str = "video_mp4",
    ) -> None:
        """Executes standalone conversion for a local video or audio file."""
        try:
            self.log(f"--- Starting Standalone Transcode Task ({mode}) ---")
            self.log(f"Source File: {input_filepath}")
            if not os.path.exists(input_filepath):
                raise FileNotFoundError(f"Source file does not exist: {input_filepath}")

            if mode == "ogg_wav":
                converted_file = self._convert_ogg_to_wav_with_ffmpeg(input_filepath, output_filepath)
            else:
                converted_file = self._convert_with_ffmpeg(input_filepath, output_filepath)

            self.update_progress(100.0, "Conversion complete!", "", "")
            self.log(f"✅ Converted file ready: {converted_file}")
            self.notify_complete(True, converted_file, f"Converted: {os.path.basename(converted_file)}")

        except yt_dlp.utils.DownloadCancelled:
            self.log("🛑 Conversion was cancelled by user.")
            self.update_progress(0.0, "Cancelled", "", "")
            self.notify_complete(False, None, "Conversion cancelled by user.")
        except Exception as e:
            self.log(f"❌ Conversion failed: {e}")
            self.update_progress(0.0, "Error occurred", "", "")
            self.notify_complete(False, None, str(e))
