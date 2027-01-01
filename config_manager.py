"""
Configuration manager for MultiStep.
Persists user preferences across sessions.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict


class ConfigManager:
    """Manages application settings stored in a JSON configuration file."""

    DEFAULT_SETTINGS: Dict[str, Any] = {
        "download_dir": str(Path.home() / "Downloads"),
        "media_type": "video",          # "video" or "audio"
        "video_quality": "best",        # "best", "1080p", "720p", "480p"
        "audio_format": "mp3",          # "mp3", "m4a", "wav", "flac"
        "convert_for_editor": False,    # post-download ffmpeg conversion
        "auto_send_bpm": False,         # auto-send fetched MP3/WAV to BPM Analyzer
        "theme": "Dark",                # "Dark", "Light", "System"
        "language": "pl",               # "en", "pl", "ja"
        "tab_order": ["convert", "bpm", "download"],
        "keep_original_after_convert": True,
        "custom_ffmpeg_path": ""
    }

    def __init__(self, app_name: str = "MultiStep"):
        self.app_name = app_name
        self.config_dir = self._resolve_config_dir()
        self.config_file = self.config_dir / "config.json"
        self._settings = self.DEFAULT_SETTINGS.copy()
        self.load()

    def _resolve_config_dir(self) -> Path:
        """Determines proper configuration directory based on OS."""
        if os.name == "nt":
            appdata = os.environ.get("APPDATA")
            if appdata:
                config_path = Path(appdata) / self.app_name
            else:
                config_path = Path.home() / f".{self.app_name.lower()}"
        else:
            config_path = Path.home() / ".config" / self.app_name.lower()

        try:
            config_path.mkdir(parents=True, exist_ok=True)
        except Exception:
            # Fallback to current working directory if permissions fail
            config_path = Path(".")
        return config_path

    def load(self) -> Dict[str, Any]:
        """Loads configuration from file if it exists."""
        if self.config_file.exists():
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self._settings.update(data)
            except Exception as e:
                print(f"[ConfigManager] Error reading config: {e}. Using defaults.")

        # Ensure download directory is valid, fallback to user Downloads if missing
        dl_dir = self._settings.get("download_dir")
        if not dl_dir or not os.path.exists(dl_dir):
            default_dl = str(Path.home() / "Downloads")
            self._settings["download_dir"] = default_dl
            if not os.path.exists(default_dl):
                try:
                    os.makedirs(default_dl, exist_ok=True)
                except Exception:
                    pass

        # Ensure tab_order is a valid permutation of the 3 tabs
        default_tabs = ["convert", "bpm", "download"]
        saved_tabs = self._settings.get("tab_order")
        if (
            not isinstance(saved_tabs, list)
            or len(saved_tabs) != len(default_tabs)
            or set(saved_tabs) != set(default_tabs)
        ):
            self._settings["tab_order"] = list(default_tabs)

        return self._settings

    def save(self) -> bool:
        """Persists current settings to disk."""
        try:
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(self._settings, f, indent=2, ensure_ascii=False)
            return True
        except Exception as e:
            print(f"[ConfigManager] Error saving config: {e}")
            return False

    def get(self, key: str, default: Any = None) -> Any:
        """Retrieves a configuration value."""
        # Ensure tab_order is a valid permutation of the 3 tabs
        default_tabs = ["convert", "bpm", "download"]
        saved_tabs = self._settings.get("tab_order")
        if (
            not isinstance(saved_tabs, list)
            or len(saved_tabs) != len(default_tabs)
            or set(saved_tabs) != set(default_tabs)
        ):
            self._settings["tab_order"] = list(default_tabs)

        return self._settings.get(key, default if default is not None else self.DEFAULT_SETTINGS.get(key))

    def set(self, key: str, value: Any, auto_save: bool = True) -> None:
        """Sets a configuration value and optionally saves."""
        self._settings[key] = value
        if auto_save:
            self.save()

    def get_all(self) -> Dict[str, Any]:
        """Returns a copy of all current settings."""
        # Ensure tab_order is a valid permutation of the 3 tabs
        default_tabs = ["convert", "bpm", "download"]
        saved_tabs = self._settings.get("tab_order")
        if (
            not isinstance(saved_tabs, list)
            or len(saved_tabs) != len(default_tabs)
            or set(saved_tabs) != set(default_tabs)
        ):
            self._settings["tab_order"] = list(default_tabs)

        return self._settings.copy()
