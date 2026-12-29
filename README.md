# MultiStep — YT-DLP & FFmpeg Media Downloader & Transcoder (Windows GUI)

A modern, native Windows desktop application that wraps `yt-dlp` and `ffmpeg` to download videos/audios and re-encode them into editor-friendly formats (`libx264`, `crf 23`, `aac 192k`).

---

## Features

- **🎬 Video Download**: Equivalent to `yt-dlp -f bestvideo+bestaudio --merge-output-format mp4 "<URL>"` with optional quality constraints (1080p, 720p, 480p).
- **🎵 Audio Only**: Extract high-quality MP3 (192k), M4A (AAC), WAV, or FLAC.
- **📁 Persistent Folder Selection**: Remembers your preferred destination folder across application restarts.
- **✂️ Video Editor Transcoding**:
  - Automatically re-encodes downloaded video using:
    `ffmpeg -i input.mp4 -c:v libx264 -crf 23 -c:a aac -b:a 192k output_editable.mp4`
  - Guarantees instant compatibility with editing software (Premiere Pro, DaVinci Resolve, Vegas Pro).
- **🎞️ Standalone Local File Converter**: Convert local video files to editor-friendly MP4, or quickly convert `.ogg` audio files to 16-bit PCM `.wav`, with drag & drop auto-detection.
- **🎵 BPM & Offset Analyzer**: Scan `mp3`, `mp4`, `ogg`, `wav`, and `flac` files or folders (with drag & drop) to detect single or multi-BPM tempo changes, 1st beat timestamp, and suggested `#OFFSET` / `#BPMS`, with one-click copy buttons and `½× / 1× / 2×` scaling.
- **📥 Native Drag & Drop**: Drag links from your browser straight into the URL box, and drop video files into the Converter tab.
- **🌐 Multi-Language**: Polish (Polski), Japanese (日本語), and English (English) with instant runtime switcher.
- **🎨 Custom Themes**: Black & Orange (Dark) + Lisia Nora website warm ivory/amber palette (Light).
- **🔄 Auto-Updates**: In-app 1-click update for `yt-dlp` engine and auto-detection/download of portable FFmpeg.

---

## How to Run Directly

Using the included virtual environment:
```powershell
.\.venv\Scripts\python.exe main.py
```

---

## How to Build Standalone Windows Executable (.exe)

```powershell
.\.venv\Scripts\python.exe build_exe.py
```

The resulting executable with the custom orange arrow icon will be at:
`dist\MultiStep.exe`

---

## License & Third-Party Notices

MultiStep is licensed under the [MIT License](LICENSE).

This project uses `yt-dlp` (The Unlicense), `CustomTkinter` (CC0-1.0), `tkinterdnd2` (MIT), `Pillow` (MIT-CMU), `darkdetect` (BSD-3-Clause), `NumPy` (BSD-3-Clause), and `PyInstaller` (GPL-2.0+ with bootloader exception). `FFmpeg` (GPL-3.0 for GPL builds) is invoked as an external tool and is not bundled in this repository or executable. See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for full details and links.
