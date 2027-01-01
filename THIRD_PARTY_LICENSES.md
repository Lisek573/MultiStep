# Third-Party Licenses & Notices

MultiStep uses the following open-source projects and external tools. All bundled dependencies are compatible with distributing MultiStep under the MIT License.

---

## Bundled Python Dependencies

### yt-dlp
- **License:** The Unlicense (Public Domain Dedication)
- **Project:** https://github.com/yt-dlp/yt-dlp
- **Notes:** yt-dlp is dedicated to the public domain under The Unlicense. MultiStep also allows downloading official standalone `yt-dlp.exe` updates from the upstream GitHub Releases page.

### CustomTkinter
- **License:** Creative Commons Zero v1.0 Universal (CC0-1.0)
- **Project:** https://github.com/TomSchimansky/CustomTkinter

### tkinterdnd2
- **License:** MIT License (wraps the tkDnD Tk extension, BSD-style license)
- **Project:** https://github.com/Eliav2/tkinterdnd2

### Pillow
- **License:** MIT-CMU License
- **Project:** https://github.com/python-pillow/Pillow

### darkdetect
- **License:** BSD-3-Clause License
- **Project:** https://github.com/albertosottile/darkdetect

### NumPy
- **License:** BSD-3-Clause License
- **Project:** https://github.com/numpy/numpy

### PyInstaller (Build Tool)
- **License:** GPL-2.0-or-later with Bootloader Exception
- **Project:** https://github.com/pyinstaller/pyinstaller
- **Notes:** PyInstaller's special bootloader exception explicitly permits distributing compiled executables under non-GPL licenses (including MIT).

---

## External Runtime Dependency (Not Bundled)

### FFmpeg
- **License:** GNU General Public License v3.0 (GPL-3.0) when using GPL builds (such as the optional in-app download from `yt-dlp/FFmpeg-Builds`)
- **Upstream Project:** https://ffmpeg.org/
- **Windows Builds Source:** https://github.com/yt-dlp/FFmpeg-Builds
- **Notes:** FFmpeg binaries are **not** included in this repository or inside `MultiStep.exe`. MultiStep invokes an externally installed `ffmpeg.exe` process via the command line. If FFmpeg is not present on the user's system, MultiStep offers an optional one-click download of the official GPL build from `yt-dlp/FFmpeg-Builds`.

---

## Algorithm & Visualization Attribution

### +9ms or Null? (nine-or-null)
- **License:** MIT License
- **Copyright:** Copyright (c) 2023 Telperion
- **Project:** https://github.com/telperion/nine-or-null
- **Notes:** MultiStep's Sync Fingerprint rising-edge spectrogram visualization is inspired by Telperion's `+9ms or Null?` (`nine-or-null`) and beware's beat digest concept.

```text
MIT License

Copyright (c) 2023 Telperion
```
