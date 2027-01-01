<p align="center">
  <img src="assets/logotype.png" alt="MultiStep — Rhythm Game Multitool" width="560">
</p>

<p align="center">
  <strong>Windows desktop multitool for rhythm game charts and media workflows.</strong><br>
  Detect multi-BPM tempos and StepMania offsets, convert audio and video, and fetch media through <code>yt-dlp</code>.
</p>

---

## Tools Included

### BPM Analyzer
- Drop `mp3`, `mp4`, `ogg`, `wav`, or `flac` files (or whole folders) to scan them all at once.
- Finds single-BPM and multi-BPM songs and gives you a starting StepMania `#OFFSET`, plus a **Sync Check** fingerprint viewer.
- Switch between **Half**, **Normal**, and **Double** BPM, click any row in the timeline to copy its BPM, or copy the `#OFFSET` value and `#BPMS` tag straight into your simfile.

### BG Video (StepMania Sync & Xvid Export)
- Drop your hand-cut simfile audio and the full source video to automatically align and cut the video to match — including **middle cuts/splices**.
- Auto-suggests StepMania `#OFFSET` (editable) and trims the front to Beat 0, exporting silent `1280×720` `30 fps` progressive Xvid AVI (`1500 kbps`, `Advanced Simple Profile`, `XVID`) with one-click `#BGCHANGES` copy.

### Local Converter
- **Video → Editor MP4**: transcodes local video into editing-ready MP4 (`libx264 -crf 23`, `aac 192k`).
- **OGG → WAV**: converts `.ogg` audio to uncompressed 16-bit PCM `.wav` (`pcm_s16le`).
- Drag-and-drop auto-detects video vs. `.ogg` files and switches presets automatically.

### Media Fetch (`yt-dlp` Wrapper)
- Desktop frontend for `yt-dlp` supporting any URL `yt-dlp` handles.
- Choose video (`mp4`, Best / 1080p / 720p / 480p) or audio-only extraction (`mp3`, `wav`), with optional post-fetch transcoding for video editors.
- Remembers your output folder and includes one-click `yt-dlp` updates and portable FFmpeg installation.

---

## Interface

- **Languages:** English, Polish (Polski), and Japanese (日本語) with runtime switching.
- **Themes:** Dark and Light modes.

<p align="center">
  <img src="assets/screenshot_bpm.png" alt="MultiStep BPM Analyzer tab" width="760">
</p>

<details>
  <summary>More screenshots (BG Video, Local Converter &amp; Media Fetch)</summary>
  <p align="center">
    <img src="assets/screenshot_bgvideo.png" alt="MultiStep BG Video tab" width="760"><br><br>
    <img src="assets/screenshot_convert.png" alt="MultiStep Local Converter tab" width="760"><br><br>
    <img src="assets/screenshot_fetch.png" alt="MultiStep Media Fetch tab" width="760">
  </p>
</details>

---

## Run from Source

Requires Python 3.10+ on Windows.

```powershell
.\.venv\Scripts\python.exe main.py
```

## Build Standalone Executable

```powershell
.\.venv\Scripts\python.exe build_exe.py
```

Builds a single-file Windows executable with the MultiStep app icon at `dist\MultiStep.exe`.

---

## License & Third-Party Notices

MultiStep is licensed under the [MIT License](LICENSE).

Uses `yt-dlp` (The Unlicense), `CustomTkinter` (CC0-1.0), `tkinterdnd2` (MIT), `Pillow` (MIT-CMU), `darkdetect` (BSD-3-Clause), `NumPy` (BSD-3-Clause), and `PyInstaller` (GPL-2.0+ with bootloader exception). `FFmpeg` (GPL-3.0 for GPL builds) is invoked externally and is not bundled in this repository or executable. See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for details.
