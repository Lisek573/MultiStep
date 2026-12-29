"""
Main entry point for MultiStep — Rhythm Game Multitool.
"""

import ctypes
import os
import shutil
import sys
from tkinter import messagebox


def enable_high_dpi_awareness():
    """Enables Windows Per-Monitor High DPI awareness for crisp fonts."""
    if os.name == "nt":
        try:
            # Set DPI Awareness to PerMonitorV2 (value 2) or System (value 1)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def check_ffmpeg_available() -> bool:
    """Verifies that ffmpeg is discoverable."""
    return shutil.which("ffmpeg") is not None


def main():
    enable_high_dpi_awareness()

    if not check_ffmpeg_available():
        print("[Warning] FFmpeg was not detected in PATH.")

    from gui import App
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
