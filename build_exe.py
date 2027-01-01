"""
PyInstaller Build Script to create standalone Windows executable (.exe).
"""

import os
import shutil
import subprocess
import sys


def build():
    print("=== Building MultiStep Executable ===")

    dist_dir = os.path.join(os.getcwd(), "dist")
    build_dir = os.path.join(os.getcwd(), "build")

    # Command parameters
    cmd = [
        sys.executable,
        "-m", "PyInstaller",
        "--noconsole",
        "--onefile",
        "--name", "MultiStep",
        "--icon", "assets/app_icon.ico",
        "--add-data", "orange_theme.json;.",
        "--add-data", "LICENSE;.",
        "--add-data", "THIRD_PARTY_LICENSES.md;.",
        "--add-data", "assets/app_icon.ico;assets",
        "--add-data", "assets/logo.png;assets",
        "--collect-all", "tkinterdnd2",
        "--collect-all", "customtkinter",
        "--collect-all", "yt_dlp",
        "--clean",
        "main.py",
    ]

    print(f"Executing: {' '.join(cmd)}")
    result = subprocess.run(cmd)

    if result.returncode == 0:
        exe_path = os.path.join(dist_dir, "MultiStep.exe")
        print("\n=======================================================")
        print("[SUCCESS] BUILD COMPLETE!")
        print(f"Standalone Windows Executable created at:")
        print(f"-> {exe_path}")
        print("=======================================================\n")
    else:
        print(f"\n[ERROR] Build failed with return code {result.returncode}")
        sys.exit(result.returncode)


if __name__ == "__main__":
    build()
