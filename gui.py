"""
MultiStep — Rhythm Game Multitool (Windows GUI).
Built with CustomTkinter and TkinterDnD.
- Fetch (yt-dlp): URL media fetch with optional editor-ready MP4 transcoding
- Convert: Local Video -> Editor MP4 and OGG -> WAV presets
- BPM Analyzer: Multi-BPM timeline, 1st-beat, and StepMania #OFFSET/#BPMS detection
- Localization: English, Polish, Japanese; Dark and Light themes
"""

import os
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Callable, Dict, List, Optional

import customtkinter as ctk
from PIL import Image
from tkinterdnd2 import TkinterDnD, DND_ALL, DND_FILES, DND_TEXT

from bg_video_sync import (
    AUDIO_EXTENSIONS,
    AlignmentPlan,
    BgVideoExporter,
    VIDEO_EXTENSIONS,
    align_audio_to_video,
    format_bgchanges_tag,
    format_timestamp,
)
from bpm_analyzer import (
    BpmAnalyzerRunner,
    SUPPORTED_EXTENSIONS,
    TrackBpmResult,
    analyze_file,
    collect_supported_files,
    format_bpm_value,
    generate_sync_fingerprint_for_result,
    _format_mmss,
)
from config_manager import ConfigManager
from dependency_manager import DependencyManager
from downloader import MediaDownloader
from locales import I18n, MESSAGES


def get_resource_path(relative_path: str) -> str:
    """Get absolute path to resource, works for dev and PyInstaller bundle."""
    try:
        base_path = sys._MEIPASS  # type: ignore
    except Exception:
        base_path = os.path.abspath(os.path.dirname(__file__))
    return os.path.join(base_path, relative_path)


class Tooltip:
    """Lightweight theme-aware hover tooltip matching the Lisia Nora palette."""

    def __init__(self, widget, text_fn: Callable[[], str], delay_ms: int = 350):
        self.widget = widget
        self.text_fn = text_fn
        self.delay_ms = delay_ms
        self._after_id: Optional[str] = None
        self._tip_win: Optional[tk.Toplevel] = None
        self._bind_widget(widget)

    def _bind_widget(self, w):
        targets = []
        if hasattr(w, "_buttons_dict") and isinstance(w._buttons_dict, dict):
            targets.extend(w._buttons_dict.values())
        elif hasattr(w, "_textbox"):
            targets.append(w._textbox)
        else:
            targets.append(w)

        for t in targets:
            try:
                t.bind("<Enter>", self._schedule, add="+")
                t.bind("<Leave>", self._hide, add="+")
                t.bind("<ButtonPress>", self._hide, add="+")
                t.bind("<Destroy>", self._hide, add="+")
            except Exception:
                pass

    def _schedule(self, _event=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self):
        self._after_id = None
        text = (self.text_fn() or "").strip()
        if not text:
            return
        try:
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        except Exception:
            return

        is_dark = ctk.get_appearance_mode() == "Dark"
        bg = "#201E19" if is_dark else "#FDFCF8"
        fg = "#F3EADC" if is_dark else "#311C0F"
        border = "#554225" if is_dark else "#DFCAB2"

        self._hide()
        win = tk.Toplevel(self.widget)
        win.wm_overrideredirect(True)
        try:
            win.wm_attributes("-topmost", True)
        except Exception:
            pass
        outer = tk.Frame(win, bg=border, padx=1, pady=1)
        outer.pack()
        lbl = tk.Label(
            outer,
            text=text,
            justify="left",
            bg=bg,
            fg=fg,
            font=("Segoe UI", 9),
            wraplength=290,
            padx=9,
            pady=6,
        )
        lbl.pack()
        win.update_idletasks()
        # Keep tooltip inside screen bounds
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        tw = win.winfo_reqwidth()
        th = win.winfo_reqheight()
        if x + tw > sw - 12:
            x = max(12, sw - tw - 12)
        if y + th > sh - 12:
            y = max(12, self.widget.winfo_rooty() - th - 6)
        win.wm_geometry(f"+{x}+{y}")
        self._tip_win = win

    def _hide(self, _event=None):
        self._cancel()
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except Exception:
                pass
            self._tip_win = None


class App(ctk.CTk, TkinterDnD.DnDWrapper):
    """Main Application Window with Drag & Drop and Localization."""

    def __init__(self):
        super().__init__()
        self.TkdndVersion = TkinterDnD._require(self)

        self.config_manager = ConfigManager()
        saved_lang = self.config_manager.get("language", "pl")
        self.i18n = I18n(saved_lang)

        # Apply custom theme (orange / Lisia Nora palette)
        theme_path = get_resource_path("orange_theme.json")
        if os.path.exists(theme_path):
            try:
                ctk.set_default_color_theme(theme_path)
            except Exception as e:
                print(f"Failed to load orange_theme.json: {e}")

        saved_appearance = self.config_manager.get("theme", "Dark")
        ctk.set_appearance_mode(saved_appearance)

        self.downloader = MediaDownloader(
            on_progress=self._on_progress,
            on_log=self._on_log,
            on_complete=self._on_complete,
        )

        self._last_result_file: Optional[str] = None
        self._active_job_kind: Optional[str] = None
        self._is_working = False
        self.current_ytdlp_ver = DependencyManager.get_current_ytdlp_version()

        # BPM Analyzer state
        self._bpm_results: Dict[str, TrackBpmResult] = {}
        self._selected_bpm_iid: Optional[str] = None
        self._bpm_multiplier: float = 1.0
        self._bpm_tree_raw_values: Dict[str, tuple] = {}
        self._bpm_timeline_raw_values: Dict[str, tuple] = {}
        self._bpm_timeline_row_bpms: Dict[str, str] = {}
        self._elide_after_id: Optional[str] = None
        self._bpm_run_id: int = 0
        self.bpm_runner = BpmAnalyzerRunner(
            on_track_done=self._on_bpm_track_done,
            on_progress=self._on_bpm_progress,
            on_complete=self._on_bpm_complete,
        )

        # BG Video Sync state
        self._bgv_plan: Optional[AlignmentPlan] = None
        self._bgv_align_run_id: int = 0
        self._bgv_offset_run_id: int = 0
        self._bgv_custom_output_path: Optional[str] = None
        self._bgv_user_edited_offset: bool = False
        self._bgv_setting_offset_programmatically: bool = False
        self.bgv_exporter = BgVideoExporter(
            on_progress=self._on_bgv_export_progress,
            on_log=self._on_log,
            on_complete=self._on_complete,
        )

        # Window Setup — clean app name only
        self.title(self.i18n.t("app_title"))
        self.geometry("1040x760")
        self.minsize(860, 660)

        # Set Window Icon (prefer new assets/app_icon.ico, fallback to icon.ico)
        for icon_rel in (os.path.join("assets", "app_icon.ico"), "icon.ico"):
            icon_path = get_resource_path(icon_rel)
            if os.path.exists(icon_path):
                try:
                    self.iconbitmap(icon_path)
                    break
                except Exception as e:
                    print(f"[Icon] Error setting window icon ({icon_rel}): {e}")

        # Configure layout
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_body()
        self._build_status_and_progress()
        self._setup_drag_and_drop()
        self._attach_tooltips()
        self._refresh_localized_texts()

    # ----------------------------------------------------
    # UI Building
    # ----------------------------------------------------

    def _build_header(self):
        """Compact 56px top bar following the Lisia Nora app header pattern."""
        header_wrap = ctk.CTkFrame(
            self,
            corner_radius=0,
            fg_color=("#FAF0D7", "#1C1913"),
            border_width=0,
        )
        header_wrap.grid(row=0, column=0, sticky="ew", padx=0, pady=0)
        header_wrap.grid_columnconfigure(0, weight=1)

        header_bar = ctk.CTkFrame(header_wrap, height=56, fg_color="transparent")
        header_bar.grid(row=0, column=0, sticky="ew", padx=16, pady=0)
        header_bar.grid_propagate(False)
        header_bar.grid_columnconfigure(1, weight=1)

        # Left: Logo + App Name only (no subtitle clutter)
        brand_row = ctk.CTkFrame(header_bar, fg_color="transparent")
        brand_row.grid(row=0, column=0, sticky="w", pady=11)

        self._logo_ctk_img = None
        logo_path = get_resource_path(os.path.join("assets", "logo.png"))
        if os.path.exists(logo_path):
            try:
                logo_pil = Image.open(logo_path).convert("RGBA")
                self._logo_ctk_img = ctk.CTkImage(
                    light_image=logo_pil,
                    dark_image=logo_pil,
                    size=(36, 26),
                )
                logo_lbl = ctk.CTkLabel(brand_row, image=self._logo_ctk_img, text="")
                logo_lbl.pack(side="left", padx=(0, 10))
            except Exception as e:
                print(f"[Logo] Failed to load header logo: {e}")

        self.title_lbl = ctk.CTkLabel(
            brand_row,
            text=self.i18n.t("app_title"),
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=("#311C0F", "#F3EADC"),
        )
        self.title_lbl.pack(side="left")

        # Right: Credits link + Compact Language & Theme selectors
        right_controls = ctk.CTkFrame(header_bar, fg_color="transparent")
        right_controls.grid(row=0, column=2, sticky="e", pady=11)

        self.credits_btn = ctk.CTkButton(
            right_controls,
            text=self.i18n.t("btn_credits"),
            width=66,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            hover_color=("#F1E2CF", "#2B2822"),
            text_color=("#775D4F", "#B9AB95"),
            font=ctk.CTkFont(size=12, weight="bold"),
            cursor="hand2",
            command=self._open_credits_popup,
        )
        self.credits_btn.pack(side="left", padx=(0, 8))

        self.lang_option = ctk.CTkOptionMenu(
            right_controls,
            values=["Polski", "English", "日本語"],
            width=92,
            height=32,
            command=self._on_language_changed,
        )
        current_lang = self.config_manager.get("language", "pl")
        lang_map_inv = {"pl": "Polski", "en": "English", "ja": "日本語"}
        self.lang_option.set(lang_map_inv.get(current_lang, "Polski"))
        self.lang_option.pack(side="left", padx=(0, 8))

        self.theme_option = ctk.CTkOptionMenu(
            right_controls,
            values=["Dark", "Light", "System"],
            width=84,
            height=32,
            command=self._on_theme_changed,
        )
        self.theme_option.set(self.config_manager.get("theme", "Dark"))
        self.theme_option.pack(side="left")

        # 1px bottom header border (--headerBorder)
        header_border = ctk.CTkFrame(
            header_wrap,
            height=1,
            corner_radius=0,
            fg_color=("#E6C354", "#554225"),
        )
        header_border.grid(row=1, column=0, sticky="ew")

    def _build_body(self):
        """Builds a single zero-jump card with reorderable segmented tab bar and stacked tab frames."""
        self._build_ffmpeg_banner()

        self._tab_order: List[str] = list(
            self.config_manager.get("tab_order", ["convert", "bpm", "bgvideo", "download"])
        )
        self._tab_key_to_i18n: Dict[str, str] = {
            "convert": "tab_convert",
            "bpm": "tab_bpm",
            "bgvideo": "tab_bgvideo",
            "download": "tab_download",
        }
        self._active_tab: str = self._tab_order[0]
        self._tab_buttons: Dict[str, ctk.CTkButton] = {}
        self._drag_tab_key: Optional[str] = None
        self._drag_start_x: int = 0
        self._drag_origin_btn_x: int = 4
        self._drag_moved: bool = False
        self._tab_btn_w: int = 142
        self._tab_slot_xs: List[int] = [4, 150, 296, 442]

        self.main_card = ctk.CTkFrame(
            self,
            corner_radius=14,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#201E19"),
        )
        self.main_card.grid(row=2, column=0, sticky="nsew", padx=20, pady=(10, 6))
        self.main_card.grid_columnconfigure(0, weight=1)
        self.main_card.grid_rowconfigure(1, weight=1)

        # Row 0: Centered fixed-size .seg tab bar (place() prevents any layout spasm during drag)
        tab_header = ctk.CTkFrame(self.main_card, fg_color="transparent")
        tab_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        tab_header.grid_columnconfigure(0, weight=1)

        self.tab_bar_track = ctk.CTkFrame(
            tab_header,
            width=588,
            height=40,
            corner_radius=10,
            fg_color=("#F1E2CF", "#2B2822"),
        )
        self.tab_bar_track.grid(row=0, column=0)
        self.tab_bar_track.pack_propagate(False)
        self.tab_bar_track.grid_propagate(False)

        # Row 1: Stacked tab frames — all gridded at (0,0) simultaneously so tkraise() causes zero layout jump
        self.tab_stack = ctk.CTkFrame(self.main_card, fg_color="transparent")
        self.tab_stack.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.tab_stack.grid_columnconfigure(0, weight=1)
        self.tab_stack.grid_rowconfigure(0, weight=1)

        self.tab_convert = ctk.CTkFrame(self.tab_stack, fg_color="transparent")
        self.tab_bpm = ctk.CTkFrame(self.tab_stack, fg_color="transparent")
        self.tab_bgvideo = ctk.CTkFrame(self.tab_stack, fg_color="transparent")
        self.tab_download = ctk.CTkFrame(self.tab_stack, fg_color="transparent")
        self._tab_frames: Dict[str, ctk.CTkFrame] = {
            "convert": self.tab_convert,
            "bpm": self.tab_bpm,
            "bgvideo": self.tab_bgvideo,
            "download": self.tab_download,
        }
        for frame in self._tab_frames.values():
            frame.grid(row=0, column=0, sticky="nsew")

        self._build_convert_tab()
        self._build_bpm_tab()
        self._build_bgvideo_tab()
        self._build_download_tab()

        self._init_tab_bar()
        self._select_tab(self._active_tab)

    def _init_tab_bar(self):
        """Creates draggable segmented tab buttons once and places them in self._tab_order."""
        self._tab_buttons.clear()
        for key in self._tab_order:
            btn = ctk.CTkButton(
                self.tab_bar_track,
                text=self.i18n.t(self._tab_key_to_i18n[key]),
                width=self._tab_btn_w,
                height=32,
                corner_radius=8,
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda k=key: self._on_tab_click(k),
            )
            self._tab_buttons[key] = btn
            self._bind_tab_drag(btn, key)

        self._place_tab_buttons()
        self._style_tab_buttons()

    def _bind_tab_drag(self, btn: ctk.CTkButton, key: str):
        """Binds pointer press/motion/release on a tab button and its internal widgets for drag reordering."""
        targets = [btn]
        for attr in ("_canvas", "_text_label"):
            inner = getattr(btn, attr, None)
            if inner is not None:
                targets.append(inner)
        for w in targets:
            w.bind("<ButtonPress-1>", lambda e, k=key: self._on_tab_drag_start(e, k), add="+")
            w.bind("<B1-Motion>", self._on_tab_drag_motion, add="+")
            w.bind("<ButtonRelease-1>", self._on_tab_drag_end, add="+")

    def _place_tab_buttons(self, skip_key: Optional[str] = None):
        """Positions tab buttons with place() — zero geometry propagation, zero flicker."""
        for idx, key in enumerate(self._tab_order):
            if key == skip_key:
                continue
            self._tab_buttons[key].place(x=self._tab_slot_xs[idx], y=4)

    def _on_tab_click(self, key: str):
        """Switches tab on normal click (ignored right after a drag reorder)."""
        if self._drag_moved:
            return
        self._select_tab(key)

    def _on_tab_drag_start(self, event, key: str):
        self._drag_tab_key = key
        self._drag_start_x = event.x_root
        self._drag_origin_btn_x = self._tab_slot_xs[self._tab_order.index(key)]
        self._drag_moved = False

    def _on_tab_drag_motion(self, event):
        if self._drag_tab_key is None:
            return
        try:
            scale = max(0.5, float(self.tab_bar_track._get_widget_scaling()))
        except Exception:
            scale = 1.0
        dx = (event.x_root - self._drag_start_x) / scale
        if not self._drag_moved and abs(dx) < 10:
            return

        dragged_btn = self._tab_buttons[self._drag_tab_key]
        if not self._drag_moved:
            self._drag_moved = True
            self._select_tab(self._drag_tab_key)
            dragged_btn.lift()
            try:
                self.tab_bar_track.configure(cursor="sb_h_double_arrow")
            except Exception:
                pass

        # Smoothly slide the dragged tab inside the fixed track
        new_x = max(self._tab_slot_xs[0], min(self._tab_slot_xs[-1], self._drag_origin_btn_x + dx))
        dragged_btn.place(x=new_x, y=4)

        # Swap slots only when dragged tab center crosses a slot midpoint
        center_x = new_x + (self._tab_btn_w / 2.0)
        target_idx = min(
            len(self._tab_slot_xs) - 1,
            max(0, int((center_x - 4) // (self._tab_btn_w + 4))),
        )

        cur_idx = self._tab_order.index(self._drag_tab_key)
        if target_idx != cur_idx:
            self._tab_order.pop(cur_idx)
            self._tab_order.insert(target_idx, self._drag_tab_key)
            self._place_tab_buttons(skip_key=self._drag_tab_key)
            dragged_btn.lift()

    def _on_tab_drag_end(self, _event):
        if self._drag_tab_key is None:
            return
        moved = self._drag_moved
        self._drag_tab_key = None
        try:
            self.tab_bar_track.configure(cursor="")
        except Exception:
            pass
        if moved:
            self._place_tab_buttons()
            self.config_manager.set("tab_order", list(self._tab_order))
            # Clear flag on next tick so CTkButton's release command doesn't double-trigger
            self.after(20, lambda: setattr(self, "_drag_moved", False))

    def _style_tab_buttons(self):
        """Highlights the active tab with elevated panel surface (.seg > .on)."""
        for key, btn in self._tab_buttons.items():
            if key == self._active_tab:
                btn.configure(
                    fg_color=("#FDFCF8", "#3D382E"),
                    hover_color=("#FFFFFF", "#474136"),
                    text_color=("#311C0F", "#F3EADC"),
                )
            else:
                btn.configure(
                    fg_color="transparent",
                    hover_color=("#E8D5BD", "#343028"),
                    text_color=("#775D4F", "#B9AB95"),
                )

    def _select_tab(self, key: str):
        """Switches active tab with zero geometry recalculation."""
        if key not in self._tab_frames:
            return
        self._active_tab = key
        self._tab_frames[key].tkraise()
        self._style_tab_buttons()

    def _build_ffmpeg_banner(self):
        """Displays warning banner if FFmpeg is not found, offering 1-click download."""
        if DependencyManager.find_ffmpeg() is not None:
            return

        self.ffmpeg_banner = ctk.CTkFrame(
            self,
            corner_radius=6,
            fg_color=("#FFF3CD", "#332600"),
            border_width=1,
            border_color=("#FFE69C", "#664D00")
        )
        self.ffmpeg_banner.grid(row=1, column=0, sticky="ew", padx=20, pady=(6, 2))
        self.ffmpeg_banner.grid_columnconfigure(0, weight=1)

        self.ffmpeg_banner_lbl = ctk.CTkLabel(
            self.ffmpeg_banner,
            text=self.i18n.t("ffmpeg_missing_banner"),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=("#664D00", "#FFDA6A"),
            anchor="w"
        )
        self.ffmpeg_banner_lbl.grid(row=0, column=0, sticky="w", padx=12, pady=6)

        self.download_ffmpeg_btn = ctk.CTkButton(
            self.ffmpeg_banner,
            text=self.i18n.t("btn_download_ffmpeg"),
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("#E89A24", "#F97316"),
            hover_color=("#D48714", "#EA580C"),
            command=self._start_ffmpeg_download,
        )
        self.download_ffmpeg_btn.grid(row=0, column=1, sticky="e", padx=12, pady=6)

    def _build_download_tab(self):
        """Constructs URL download controls."""
        tab = self.tab_download
        tab.grid_columnconfigure(0, minsize=122)
        tab.grid_columnconfigure(1, weight=1)

        # 0. Simple tab description
        self.download_desc_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("tab_desc_download"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
            anchor="w",
        )
        self.download_desc_lbl.grid(row=0, column=0, columnspan=3, sticky="ew", padx=10, pady=(2, 10))

        # 1. URL Row
        self.url_lbl = ctk.CTkLabel(tab, text=self.i18n.t("url_label"), font=ctk.CTkFont(size=13, weight="bold"))
        self.url_lbl.grid(row=1, column=0, sticky="w", padx=10, pady=(4, 5))

        url_frame = ctk.CTkFrame(tab, fg_color="transparent")
        url_frame.grid(row=1, column=1, sticky="ew", padx=10, pady=(4, 5), columnspan=2)
        url_frame.grid_columnconfigure(0, weight=1)

        self.url_entry = ctk.CTkEntry(
            url_frame,
            placeholder_text=self.i18n.t("url_placeholder"),
            height=36,
        )
        self.url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.paste_btn = ctk.CTkButton(
            url_frame,
            text=self.i18n.t("btn_paste"),
            width=72,
            height=36,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._paste_clipboard,
        )
        self.paste_btn.grid(row=0, column=1, padx=(0, 6))

        self.clear_btn = ctk.CTkButton(
            url_frame,
            text=self.i18n.t("btn_clear"),
            width=68,
            height=36,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=lambda: self.url_entry.delete(0, tk.END),
        )
        self.clear_btn.grid(row=0, column=2)

        # 2. Mode Selector: Video vs Audio
        self.mode_lbl = ctk.CTkLabel(tab, text=self.i18n.t("download_type"), font=ctk.CTkFont(size=13, weight="bold"))
        self.mode_lbl.grid(row=2, column=0, sticky="w", padx=10, pady=12)

        type_frame = ctk.CTkFrame(tab, fg_color="transparent")
        type_frame.grid(row=2, column=1, sticky="w", padx=10, pady=12, columnspan=2)

        saved_mode = self.config_manager.get("media_type", "video")
        self.mode_var = tk.StringVar(value="video" if saved_mode == "video" else "audio")
        self.mode_seg = ctk.CTkSegmentedButton(
            type_frame,
            values=["video", "audio"],
            variable=self.mode_var,
            command=self._on_mode_toggled,
            width=220,
            height=32,
        )
        self.mode_seg.pack(side="left")

        # Format / Quality dropdown (fixed label width prevents horizontal jump)
        self.quality_frame = ctk.CTkFrame(type_frame, fg_color="transparent")
        self.quality_frame.pack(side="left", padx=(20, 0))

        self.quality_label = ctk.CTkLabel(
            self.quality_frame,
            text=self.i18n.t("quality_label_video"),
            font=ctk.CTkFont(size=12),
            width=96,
            anchor="w",
        )
        self.quality_label.pack(side="left", padx=(0, 6))

        self.quality_menu = ctk.CTkOptionMenu(
            self.quality_frame,
            values=["Best (Source)", "1080p", "720p", "480p"],
            width=145,
            command=self._on_quality_changed,
        )
        self.quality_menu.pack(side="left")

        # 3. Save Directory Selection Row
        self.dir_lbl = ctk.CTkLabel(tab, text=self.i18n.t("save_folder"), font=ctk.CTkFont(size=13, weight="bold"))
        self.dir_lbl.grid(row=3, column=0, sticky="w", padx=10, pady=12)

        dir_frame = ctk.CTkFrame(tab, fg_color="transparent")
        dir_frame.grid(row=3, column=1, sticky="ew", padx=10, pady=12, columnspan=2)
        dir_frame.grid_columnconfigure(0, weight=1)

        self.dir_entry = ctk.CTkEntry(dir_frame, height=34)
        self.dir_entry.insert(0, self.config_manager.get("download_dir"))
        self.dir_entry.configure(state="readonly")
        self.dir_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.browse_btn = ctk.CTkButton(
            dir_frame,
            text=self.i18n.t("btn_browse"),
            width=88,
            height=34,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._browse_directory,
        )
        self.browse_btn.grid(row=0, column=1, padx=(0, 6))

        self.open_folder_btn = ctk.CTkButton(
            dir_frame,
            text=self.i18n.t("btn_open_folder"),
            width=72,
            height=34,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._open_current_directory,
        )
        self.open_folder_btn.grid(row=0, column=2)

        # 4. Conversion Option
        self.opt_lbl = ctk.CTkLabel(tab, text=self.i18n.t("options_label"), font=ctk.CTkFont(size=13, weight="bold"))
        self.opt_lbl.grid(row=4, column=0, sticky="nw", padx=10, pady=12)

        opt_frame = ctk.CTkFrame(tab, fg_color="transparent")
        opt_frame.grid(row=4, column=1, sticky="w", padx=10, pady=8, columnspan=2)

        self.convert_editor_var = tk.BooleanVar(
            value=self.config_manager.get("convert_for_editor", False)
        )
        self.convert_editor_check = ctk.CTkCheckBox(
            opt_frame,
            text=self.i18n.t("chk_convert_editor"),
            variable=self.convert_editor_var,
            command=self._on_convert_editor_toggled,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.convert_editor_check.pack(anchor="w", pady=(0, 4))

        self.convert_hint_lbl = ctk.CTkLabel(
            opt_frame,
            text=self.i18n.t("convert_hint"),
            font=ctk.CTkFont(size=11),
            text_color=("#6D5D4B", "#A3A3A3"),
        )
        self.convert_hint_lbl.pack(anchor="w")

        self.auto_send_bpm_var = tk.BooleanVar(
            value=self.config_manager.get("auto_send_bpm", False)
        )
        self.auto_send_bpm_check = ctk.CTkCheckBox(
            opt_frame,
            text=self.i18n.t("chk_auto_send_bpm"),
            variable=self.auto_send_bpm_var,
            command=self._on_auto_send_bpm_toggled,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.auto_send_bpm_check.pack(anchor="w", pady=(8, 0))

        # 5. Download Action Button
        btn_frame = ctk.CTkFrame(tab, fg_color="transparent")
        btn_frame.grid(row=5, column=0, columnspan=3, sticky="ew", padx=10, pady=(16, 10))
        btn_frame.grid_columnconfigure((0, 1), weight=1)

        self.action_btn = ctk.CTkButton(
            btn_frame,
            text=self.i18n.t("btn_download"),
            height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._toggle_download_action,
        )
        self.action_btn.pack(fill="x", expand=True)

        # 6. Quiet yt-dlp engine footer inside Fetch tab (keeps top header clean)
        engine_row = ctk.CTkFrame(tab, fg_color="transparent")
        engine_row.grid(row=6, column=0, columnspan=3, sticky="ew", padx=10, pady=(8, 4))
        engine_row.grid_columnconfigure(0, weight=1)

        self.engine_lbl = ctk.CTkLabel(
            engine_row,
            text=self.i18n.t("engine_status", ver=self.current_ytdlp_ver),
            font=ctk.CTkFont(size=11),
            text_color=("#775D4F", "#B9AB95"),
        )
        self.engine_lbl.pack(side="left")

        self.update_engine_btn = ctk.CTkButton(
            engine_row,
            text=self.i18n.t("btn_update_ytdlp"),
            width=120,
            height=28,
            corner_radius=8,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._start_ytdlp_update,
        )
        self.update_engine_btn.pack(side="right")

    def _build_convert_tab(self):
        """Constructs standalone local file converter controls (Video→MP4 & OGG→WAV) with Drag & Drop."""
        tab = self.tab_convert
        tab.grid_columnconfigure(0, minsize=122)
        tab.grid_columnconfigure(1, weight=1)

        # Row 0: Simple tab description
        self.convert_desc_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("tab_desc_convert"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
            anchor="w",
        )
        self.convert_desc_lbl.grid(row=0, column=0, columnspan=3, sticky="ew", padx=10, pady=(2, 10))

        # Row 1: Conversion Mode Selector
        self.convert_mode_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("convert_mode_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.convert_mode_lbl.grid(row=1, column=0, sticky="w", padx=10, pady=(4, 6))

        self.convert_mode_var = tk.StringVar(value="video_mp4")
        self.convert_mode_seg = ctk.CTkSegmentedButton(
            tab,
            values=["video_mp4", "ogg_wav"],
            variable=self.convert_mode_var,
            command=self._on_convert_mode_toggled,
            width=360,
            height=32,
        )
        self.convert_mode_seg.grid(row=1, column=1, columnspan=2, sticky="w", padx=10, pady=(4, 6))

        # Row 2: Mode description
        self.convert_info_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("convert_info"),
            font=ctk.CTkFont(size=11),
            text_color=("#775D4F", "#B9AB95"),
            justify="left",
        )
        self.convert_info_lbl.grid(row=2, column=0, columnspan=3, sticky="w", padx=10, pady=(4, 10))

        # Row 3: Drag and Drop Box Frame
        self.drop_frame = ctk.CTkFrame(
            tab,
            height=80,
            corner_radius=12,
            border_width=1,
            fg_color=("#F8F1E3", "#181612"),
            border_color=("#DFCAB2", "#454034"),
        )
        self.drop_frame.grid(row=3, column=0, columnspan=3, sticky="ew", padx=10, pady=(0, 10))
        self.drop_frame.grid_columnconfigure(0, weight=1)
        self.drop_frame.grid_propagate(False)

        self.drop_icon_lbl = ctk.CTkLabel(
            self.drop_frame,
            text=self.i18n.t("drop_zone_prompt"),
            font=ctk.CTkFont(size=13),
            text_color=("#775D4F", "#B9AB95"),
            cursor="hand2",
        )
        self.drop_icon_lbl.place(relx=0.5, rely=0.5, anchor="center")
        self.drop_frame.bind("<Button-1>", lambda e: self._browse_convert_file())
        self.drop_icon_lbl.bind("<Button-1>", lambda e: self._browse_convert_file())

        # Row 4: File Input Row
        self.file_lbl = ctk.CTkLabel(tab, text=self.i18n.t("source_video"), font=ctk.CTkFont(size=13, weight="bold"))
        self.file_lbl.grid(row=4, column=0, sticky="w", padx=10, pady=8)

        file_frame = ctk.CTkFrame(tab, fg_color="transparent")
        file_frame.grid(row=4, column=1, sticky="ew", padx=10, pady=8, columnspan=2)
        file_frame.grid_columnconfigure(0, weight=1)

        self.convert_file_entry = ctk.CTkEntry(
            file_frame,
            placeholder_text=self.i18n.t("convert_placeholder"),
            height=36,
        )
        self.convert_file_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.browse_file_btn = ctk.CTkButton(
            file_frame,
            text=self.i18n.t("btn_choose_video"),
            width=125,
            height=36,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._browse_convert_file,
        )
        self.browse_file_btn.grid(row=0, column=1)

        # Row 5: Output target
        self.out_lbl = ctk.CTkLabel(tab, text=self.i18n.t("output_target"), font=ctk.CTkFont(size=13, weight="bold"))
        self.out_lbl.grid(row=5, column=0, sticky="w", padx=10, pady=8)

        self.convert_target_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("target_desc_empty"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
        )
        self.convert_target_lbl.grid(row=5, column=1, sticky="w", padx=10, pady=8)

        # Row 6: Convert button
        self.convert_btn = ctk.CTkButton(
            tab,
            text=self.i18n.t("btn_convert"),
            height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start_standalone_convert,
        )
        self.convert_btn.grid(row=6, column=0, columnspan=3, sticky="ew", padx=10, pady=(14, 10))

    def _build_bgvideo_tab(self):
        """Constructs StepMania BG Video Sync & Xvid AVI Exporter tab."""
        tab = self.tab_bgvideo
        tab.grid_columnconfigure(0, minsize=122)
        tab.grid_columnconfigure(1, weight=1)
        tab.grid_rowconfigure(4, weight=1)

        # Row 0: Tab description
        self.bgv_desc_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("tab_desc_bgvideo"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
            anchor="w",
        )
        self.bgv_desc_lbl.grid(row=0, column=0, columnspan=3, sticky="ew", padx=10, pady=(2, 8))

        # Row 1: Cut Audio Input
        self.bgv_audio_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("bgv_audio_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.bgv_audio_lbl.grid(row=1, column=0, sticky="w", padx=10, pady=5)

        audio_row = ctk.CTkFrame(tab, fg_color="transparent")
        audio_row.grid(row=1, column=1, columnspan=2, sticky="ew", padx=10, pady=5)
        audio_row.grid_columnconfigure(0, weight=1)

        self.bgv_audio_entry = ctk.CTkEntry(
            audio_row,
            placeholder_text=self.i18n.t("bgv_audio_placeholder"),
            height=34,
        )
        self.bgv_audio_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.bgv_audio_entry.bind("<FocusOut>", self._on_bgv_audio_entry_commit)
        self.bgv_audio_entry.bind("<Return>", self._on_bgv_audio_entry_commit)

        self.bgv_choose_audio_btn = ctk.CTkButton(
            audio_row,
            text=self.i18n.t("bgv_btn_choose_audio"),
            width=128,
            height=34,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._browse_bgv_audio,
        )
        self.bgv_choose_audio_btn.grid(row=0, column=1)

        # Row 2: Source Video Input
        self.bgv_video_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("bgv_video_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.bgv_video_lbl.grid(row=2, column=0, sticky="w", padx=10, pady=5)

        video_row = ctk.CTkFrame(tab, fg_color="transparent")
        video_row.grid(row=2, column=1, columnspan=2, sticky="ew", padx=10, pady=5)
        video_row.grid_columnconfigure(0, weight=1)

        self.bgv_video_entry = ctk.CTkEntry(
            video_row,
            placeholder_text=self.i18n.t("bgv_video_placeholder"),
            height=34,
        )
        self.bgv_video_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.bgv_video_entry.bind("<FocusOut>", self._on_bgv_video_entry_commit)
        self.bgv_video_entry.bind("<Return>", self._on_bgv_video_entry_commit)

        self.bgv_choose_video_btn = ctk.CTkButton(
            video_row,
            text=self.i18n.t("bgv_btn_choose_video"),
            width=128,
            height=34,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._browse_bgv_video,
        )
        self.bgv_choose_video_btn.grid(row=0, column=1)

        # Row 3: StepMania #OFFSET + Live Beat-0 Trim Hint + Re-align + Preset Badge
        self.bgv_offset_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("bgv_offset_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.bgv_offset_lbl.grid(row=3, column=0, sticky="w", padx=10, pady=6)

        offset_row = ctk.CTkFrame(tab, fg_color="transparent")
        offset_row.grid(row=3, column=1, columnspan=2, sticky="ew", padx=10, pady=6)
        offset_row.grid_columnconfigure(1, weight=1)

        self.bgv_offset_var = tk.StringVar(value="0.000")
        self.bgv_offset_var.trace_add("write", self._on_bgv_offset_changed)

        self.bgv_offset_entry = ctk.CTkEntry(
            offset_row,
            textvariable=self.bgv_offset_var,
            width=110,
            height=32,
            font=ctk.CTkFont(family="Consolas", size=13, weight="bold"),
        )
        self.bgv_offset_entry.grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.bgv_offset_hint_lbl = ctk.CTkLabel(
            offset_row,
            text=self.i18n.t("bgv_offset_zero_hint"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
            anchor="w",
        )
        self.bgv_offset_hint_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 8))

        self.bgv_redetect_btn = ctk.CTkButton(
            offset_row,
            text=self.i18n.t("bgv_btn_redetect"),
            width=96,
            height=30,
            corner_radius=8,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._redetect_bgv_all,
        )
        self.bgv_redetect_btn.grid(row=0, column=2, sticky="e")

        # Row 4: Detected Cuts & Sync Preview Card
        preview_card = ctk.CTkFrame(
            tab,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#F8F1E3", "#181612"),
        )
        preview_card.grid(row=4, column=0, columnspan=3, sticky="nsew", padx=10, pady=(4, 6))
        preview_card.grid_columnconfigure(0, weight=1)
        preview_card.grid_rowconfigure(1, weight=1)

        preview_hdr = ctk.CTkFrame(preview_card, fg_color="transparent")
        preview_hdr.grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 4))
        preview_hdr.grid_columnconfigure(0, weight=1)

        self.bgv_summary_lbl = ctk.CTkLabel(
            preview_hdr,
            text=self.i18n.t("bgv_summary_empty"),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("#311C0F", "#F3EADC"),
            anchor="w",
        )
        self.bgv_summary_lbl.grid(row=0, column=0, sticky="ew")

        self.bgv_preset_lbl = ctk.CTkLabel(
            preview_hdr,
            text=self.i18n.t("bgv_preset_badge"),
            font=ctk.CTkFont(size=11),
            text_color=("#775D4F", "#B9AB95"),
            anchor="e",
        )
        self.bgv_preset_lbl.grid(row=0, column=1, sticky="e", padx=(10, 0))

        tree_wrap = ctk.CTkFrame(preview_card, fg_color="transparent")
        tree_wrap.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        tree_wrap.grid_columnconfigure(0, weight=1)
        tree_wrap.grid_rowconfigure(0, weight=1)

        self.bgv_tree = ttk.Treeview(
            tree_wrap,
            columns=("idx", "audio", "video", "dur", "match"),
            show="headings",
            style="MultiStep.Timeline.Treeview",
            height=5,
        )
        self.bgv_tree.heading("idx", text=self.i18n.t("bgv_col_idx"), anchor="center")
        self.bgv_tree.heading("audio", text=self.i18n.t("bgv_col_audio"), anchor="w")
        self.bgv_tree.heading("video", text=self.i18n.t("bgv_col_video"), anchor="w")
        self.bgv_tree.heading("dur", text=self.i18n.t("bgv_col_dur"), anchor="e")
        self.bgv_tree.heading("match", text=self.i18n.t("bgv_col_match"), anchor="e")

        self.bgv_tree.column("idx", width=44, minwidth=36, stretch=False, anchor="center")
        self.bgv_tree.column("audio", width=210, minwidth=140, stretch=True, anchor="w")
        self.bgv_tree.column("video", width=210, minwidth=140, stretch=True, anchor="w")
        self.bgv_tree.column("dur", width=96, minwidth=72, stretch=False, anchor="e")
        self.bgv_tree.column("match", width=86, minwidth=68, stretch=False, anchor="e")
        self.bgv_tree.grid(row=0, column=0, sticky="nsew")

        bgv_scroll = ctk.CTkScrollbar(tree_wrap, command=self.bgv_tree.yview)
        bgv_scroll.grid(row=0, column=1, sticky="ns")
        self.bgv_tree.configure(yscrollcommand=bgv_scroll.set)

        # Row 5: Output Target
        self.bgv_output_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("bgv_output_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.bgv_output_lbl.grid(row=5, column=0, sticky="w", padx=10, pady=4)

        out_row = ctk.CTkFrame(tab, fg_color="transparent")
        out_row.grid(row=5, column=1, columnspan=2, sticky="ew", padx=10, pady=4)
        out_row.grid_columnconfigure(0, weight=1)

        self.bgv_target_lbl = ctk.CTkLabel(
            out_row,
            text=self.i18n.t("bgv_output_empty"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
            anchor="w",
        )
        self.bgv_target_lbl.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.bgv_save_as_btn = ctk.CTkButton(
            out_row,
            text=self.i18n.t("bgv_btn_save_as"),
            width=110,
            height=30,
            corner_radius=8,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            font=ctk.CTkFont(size=12),
            command=self._browse_bgv_output,
        )
        self.bgv_save_as_btn.grid(row=0, column=1, sticky="e")

        # Row 6: Export + Copy #BGCHANGES
        btn_row = ctk.CTkFrame(tab, fg_color="transparent")
        btn_row.grid(row=6, column=0, columnspan=3, sticky="ew", padx=10, pady=(8, 8))
        btn_row.grid_columnconfigure(0, weight=1)

        self.bgv_export_btn = ctk.CTkButton(
            btn_row,
            text=self.i18n.t("bgv_btn_export"),
            height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start_bgv_export,
        )
        self.bgv_export_btn.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.bgv_copy_tag_btn = ctk.CTkButton(
            btn_row,
            text=self.i18n.t("bgv_btn_copy_bgchanges"),
            width=170,
            height=44,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._copy_bgv_bgchanges,
        )
        self.bgv_copy_tag_btn.grid(row=0, column=1, sticky="e")

        self._apply_treeview_theme()

    # ----------------------------------------------------
    # BG Video Sync Handlers
    # ----------------------------------------------------

    def _browse_bgv_audio(self):
        chosen = filedialog.askopenfilename(
            title=self.i18n.t("bgv_audio_label"),
            filetypes=[
                ("Audio Files", "*.ogg *.mp3 *.wav *.flac *.m4a *.aac *.opus"),
                ("All Files", "*.*"),
            ],
        )
        if chosen:
            self._set_bgv_audio(os.path.normpath(chosen))

    def _browse_bgv_video(self):
        chosen = filedialog.askopenfilename(
            title=self.i18n.t("bgv_video_label"),
            filetypes=[
                ("Video Files", "*.mp4 *.mkv *.webm *.avi *.mov *.m4v *.flv *.ts *.wmv"),
                ("All Files", "*.*"),
            ],
        )
        if chosen:
            self._set_bgv_video(os.path.normpath(chosen))

    def _browse_bgv_output(self):
        default_path = self._get_bgv_output_path()
        init_dir = os.path.dirname(default_path) if default_path else self.config_manager.get("download_dir")
        init_file = os.path.basename(default_path) if default_path else "bg.avi"
        chosen = filedialog.asksaveasfilename(
            title=self.i18n.t("bgv_output_label"),
            initialdir=init_dir,
            initialfile=init_file,
            defaultextension=".avi",
            filetypes=[("Xvid AVI Video", "*.avi"), ("All Files", "*.*")],
        )
        if chosen:
            self._bgv_custom_output_path = os.path.normpath(chosen)
            self._update_bgv_output_label()

    def _on_bgv_drop(self, event):
        """Accepts audio, video, or both dropped together onto the BG Video tab."""
        items = self._parse_drag_data_list(getattr(event, "data", ""))
        dropped_audio = None
        dropped_video = None
        for path in items:
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(path)[1].lower()
            if ext in AUDIO_EXTENSIONS and dropped_audio is None:
                dropped_audio = os.path.normpath(path)
            elif ext in VIDEO_EXTENSIONS and dropped_video is None:
                dropped_video = os.path.normpath(path)
        if dropped_audio:
            self._set_bgv_audio(dropped_audio, trigger_align=(dropped_video is None))
        if dropped_video:
            self._set_bgv_video(dropped_video)

    def _set_bgv_audio(self, filepath: str, trigger_align: bool = True):
        self._bgv_last_audio_path = filepath
        self.bgv_audio_entry.delete(0, tk.END)
        self.bgv_audio_entry.insert(0, filepath)
        self._bgv_custom_output_path = None
        self._bgv_user_edited_offset = False
        self._update_bgv_output_label()
        self._suggest_bgv_offset_async(filepath)
        if trigger_align:
            self._trigger_bgv_alignment()

    def _set_bgv_video(self, filepath: str):
        self._bgv_last_video_path = filepath
        self.bgv_video_entry.delete(0, tk.END)
        self.bgv_video_entry.insert(0, filepath)
        self._update_bgv_output_label()
        self._trigger_bgv_alignment()

    def _on_bgv_audio_entry_commit(self, _event=None):
        path = self.bgv_audio_entry.get().strip()
        if path == getattr(self, "_bgv_last_audio_path", None):
            return
        self._bgv_last_audio_path = path
        self._bgv_custom_output_path = None
        self._update_bgv_output_label()
        if path and os.path.isfile(path):
            self._bgv_user_edited_offset = False
            self._suggest_bgv_offset_async(path)
            self._trigger_bgv_alignment()
        else:
            self._bgv_plan = None
            self._refresh_bgv_preview_table()

    def _on_bgv_video_entry_commit(self, _event=None):
        path = self.bgv_video_entry.get().strip()
        if path == getattr(self, "_bgv_last_video_path", None):
            return
        self._bgv_last_video_path = path
        self._update_bgv_output_label()
        if path and os.path.isfile(path):
            self._trigger_bgv_alignment()
        else:
            self._bgv_plan = None
            self._refresh_bgv_preview_table()

    def _get_bgv_output_path(self) -> Optional[str]:
        if self._bgv_custom_output_path:
            return self._bgv_custom_output_path
        audio_path = self.bgv_audio_entry.get().strip()
        video_path = self.bgv_video_entry.get().strip()
        if audio_path:
            base, _ = os.path.splitext(audio_path)
            candidate = f"{base}.avi"
            if video_path and os.path.normcase(os.path.abspath(candidate)) == os.path.normcase(os.path.abspath(video_path)):
                candidate = f"{base}_bg.avi"
            return candidate
        if video_path:
            base, _ = os.path.splitext(video_path)
            return f"{base}_bg.avi"
        return None

    def _update_bgv_output_label(self):
        out_path = self._get_bgv_output_path()
        if out_path:
            self.bgv_target_lbl.configure(text=out_path)
        else:
            self.bgv_target_lbl.configure(text=self.i18n.t("bgv_output_empty"))

    def _parse_bgv_offset(self) -> Optional[float]:
        raw = self.bgv_offset_var.get().strip().replace(",", ".")
        if not raw:
            return 0.0
        try:
            return float(raw)
        except ValueError:
            return None

    def _on_bgv_offset_changed(self, *_args):
        if not self._bgv_setting_offset_programmatically:
            self._bgv_user_edited_offset = True
        self._update_bgv_offset_hint()
        self._refresh_bgv_preview_table()

    def _update_bgv_offset_hint(self):
        if not hasattr(self, "bgv_offset_hint_lbl"):
            return
        val = self._parse_bgv_offset()
        if val is None:
            self.bgv_offset_hint_lbl.configure(text=self.i18n.t("bgv_offset_invalid"))
        elif val < -1e-4:
            self.bgv_offset_hint_lbl.configure(text=self.i18n.t("bgv_offset_trim_hint", sec=-val))
        elif val > 1e-4:
            self.bgv_offset_hint_lbl.configure(text=self.i18n.t("bgv_offset_pad_hint", sec=val))
        else:
            self.bgv_offset_hint_lbl.configure(text=self.i18n.t("bgv_offset_zero_hint"))

    def _suggest_bgv_offset_async(self, audio_path: str):
        """Uses BPM Analyzer in the background to suggest StepMania #OFFSET for the cut audio."""
        self._bgv_offset_run_id += 1
        run_id = self._bgv_offset_run_id
        self.bgv_offset_hint_lbl.configure(text=self.i18n.t("bgv_offset_suggesting"))

        def _worker():
            res = analyze_file(audio_path)

            def _apply():
                if run_id != self._bgv_offset_run_id:
                    return
                if not res.error and not self._bgv_user_edited_offset:
                    self._bgv_setting_offset_programmatically = True
                    try:
                        self.bgv_offset_var.set(f"{res.suggested_offset_sec:.3f}")
                    finally:
                        self._bgv_setting_offset_programmatically = False
                self._update_bgv_offset_hint()
                self._refresh_bgv_preview_table()

            self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _redetect_bgv_all(self):
        audio_path = self.bgv_audio_entry.get().strip()
        if audio_path and os.path.isfile(audio_path):
            self._bgv_user_edited_offset = False
            self._suggest_bgv_offset_async(audio_path)
        self._trigger_bgv_alignment()

    def _trigger_bgv_alignment(self):
        """Runs audio-to-video cut alignment in a background thread whenever both files are set."""
        audio_path = self.bgv_audio_entry.get().strip()
        video_path = self.bgv_video_entry.get().strip()
        if not (audio_path and os.path.isfile(audio_path) and video_path and os.path.isfile(video_path)):
            self._bgv_plan = None
            self._refresh_bgv_preview_table()
            return

        self._bgv_align_run_id += 1
        run_id = self._bgv_align_run_id
        self._bgv_plan = None
        for item in self.bgv_tree.get_children():
            self.bgv_tree.delete(item)
        self.bgv_summary_lbl.configure(text=self.i18n.t("bgv_summary_aligning"))

        def _status_cb(msg: str):
            self.after(0, lambda: self.bgv_summary_lbl.configure(text=msg) if run_id == self._bgv_align_run_id else None)

        def _worker():
            plan = align_audio_to_video(audio_path, video_path, on_status=_status_cb)

            def _apply():
                if run_id != self._bgv_align_run_id:
                    return
                self._bgv_plan = plan
                self._refresh_bgv_preview_table()

            self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_bgv_preview_table(self):
        """Populates the detected cuts table after applying the current #OFFSET."""
        if not hasattr(self, "bgv_tree"):
            return
        for item in self.bgv_tree.get_children():
            self.bgv_tree.delete(item)

        plan = self._bgv_plan
        if plan is None:
            self.bgv_summary_lbl.configure(text=self.i18n.t("bgv_summary_empty"))
            return
        if plan.error:
            self.bgv_summary_lbl.configure(text=f"Error: {plan.error}")
            return

        offset_val = self._parse_bgv_offset()
        if offset_val is None:
            offset_val = 0.0

        export_segs, total_dur = plan.build_export_segments(offset_val)
        video_segs = [s for s in export_segs if not s.is_black_pad]
        middle_cuts = max(0, len(video_segs) - 1)

        if not plan.video_has_audio:
            self.bgv_summary_lbl.configure(
                text=self.i18n.t("bgv_summary_no_audio", dur=format_timestamp(total_dur))
            )
        else:
            summary = self.i18n.t(
                "bgv_summary_ready",
                segs=len(export_segs),
                cuts=middle_cuts,
                dur=format_timestamp(total_dur),
                conf=plan.mean_confidence * 100.0,
            )
            if plan.warning:
                summary = f"{summary} — {plan.warning}"
            self.bgv_summary_lbl.configure(text=summary)

        for idx, seg in enumerate(export_segs):
            tag = "even" if idx % 2 == 0 else "odd"
            if seg.is_black_pad:
                a_span = f"{seg.audio_start:+.3f}s → {seg.audio_end:+.3f}s" if seg.audio_start < 0 else f"{format_timestamp(seg.audio_start)} → {format_timestamp(seg.audio_end)}"
                v_span = self.i18n.t("bgv_black_pad")
                match_txt = "—"
            else:
                a_span = f"{format_timestamp(seg.audio_start)} → {format_timestamp(seg.audio_end)}"
                v_span = f"{format_timestamp(seg.video_start)} → {format_timestamp(seg.video_end)}"
                match_txt = f"{seg.confidence * 100:.0f}%" if plan.video_has_audio else "—"
            self.bgv_tree.insert(
                "",
                "end",
                values=(str(idx + 1), a_span, v_span, f"{seg.duration:.2f}s", match_txt),
                tags=(tag,),
            )

    def _copy_bgv_bgchanges(self):
        out_path = self._get_bgv_output_path()
        if not out_path:
            return
        tag = format_bgchanges_tag(out_path)
        self.clipboard_clear()
        self.clipboard_append(tag)
        self.status_lbl.configure(text=self.i18n.t("bpm_copied", val=tag))

    def _on_bgv_export_progress(self, percent: float, status_text: str):
        self._on_progress(percent, status_text, "", "")

    def _cancel_active_job(self):
        """Cancels whichever background job (Download, Convert, or BG Video Export) is active."""
        if self._active_job_kind == "bgvideo":
            self.bgv_exporter.cancel()
        else:
            self.downloader.cancel()
        stopping = self.i18n.t("btn_stopping")
        for btn_name in ("action_btn", "convert_btn", "bgv_export_btn"):
            btn = getattr(self, btn_name, None)
            if btn is not None:
                btn.configure(text=stopping, state="disabled")

    def _start_bgv_export(self):
        """Starts or cancels StepMania BG Video Xvid AVI export."""
        if self._is_working:
            self._cancel_active_job()
            return

        audio_path = self.bgv_audio_entry.get().strip()
        video_path = self.bgv_video_entry.get().strip()
        if not (audio_path and os.path.isfile(audio_path) and video_path and os.path.isfile(video_path)):
            messagebox.showwarning(
                self.i18n.t("dialog_missing_file_title"),
                self.i18n.t("bgv_missing_files_msg"),
            )
            return

        offset_val = self._parse_bgv_offset()
        if offset_val is None:
            messagebox.showwarning(
                self.i18n.t("dialog_missing_file_title"),
                self.i18n.t("bgv_offset_invalid"),
            )
            return

        output_path = self._get_bgv_output_path()
        if not output_path:
            return

        # If alignment hasn't finished yet, run it inline on the export thread first
        plan = self._bgv_plan
        if plan is None or plan.error or plan.audio_path != audio_path or plan.video_path != video_path:
            self._active_job_kind = "bgvideo"
            self.bgv_exporter.reset_cancel()
            self._set_working_state(True, self.i18n.t("bgv_btn_cancel"))
            self.complete_actions_frame.pack_forget()
            self.progress_bar.set(0.05)
            self.status_lbl.configure(text=self.i18n.t("bgv_summary_aligning"))
            self.stats_lbl.configure(text="")

            def _align_then_export():
                fresh_plan = align_audio_to_video(audio_path, video_path)
                self.after(0, lambda: (setattr(self, "_bgv_plan", fresh_plan), self._refresh_bgv_preview_table()))
                if self.bgv_exporter.is_cancelled:
                    self._on_complete(False, None, "Export cancelled by user.")
                    return
                if fresh_plan.error:
                    self._on_complete(False, None, fresh_plan.error)
                    return
                self.bgv_exporter.start_export(fresh_plan, offset_val, output_path)

            threading.Thread(target=_align_then_export, daemon=True).start()
            return

        self._active_job_kind = "bgvideo"
        self._set_working_state(True, self.i18n.t("bgv_btn_cancel"))
        self.complete_actions_frame.pack_forget()
        self.progress_bar.set(0.05)
        self.status_lbl.configure(text="Encoding StepMania BG Video (Xvid)...")
        self.stats_lbl.configure(text="")
        self.bgv_exporter.start_export(plan, offset_val, output_path)

    def _build_bpm_tab(self):
        """Constructs MixMeister-inspired BPM, 1st-Beat, Offset & Multi-BPM Analyzer tab."""
        tab = self.tab_bpm
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(2, weight=1)

        # Row 0: Simple tab description
        self.bpm_desc_lbl = ctk.CTkLabel(
            tab,
            text=self.i18n.t("tab_desc_bpm"),
            font=ctk.CTkFont(size=12),
            text_color=("#775D4F", "#B9AB95"),
            anchor="w",
        )
        self.bpm_desc_lbl.grid(row=0, column=0, sticky="ew", padx=10, pady=(2, 6))

        # Row 1: Toolbar (Add Files, Add Folder, Clear, Stop + Drag hint)
        toolbar = ctk.CTkFrame(tab, fg_color="transparent")
        toolbar.grid(row=1, column=0, sticky="ew", padx=8, pady=(2, 4))
        toolbar.grid_columnconfigure(3, weight=1)

        self.bpm_add_files_btn = ctk.CTkButton(
            toolbar,
            text=self.i18n.t("bpm_btn_add_files"),
            width=110,
            height=34,
            corner_radius=10,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._browse_bpm_files,
        )
        self.bpm_add_files_btn.grid(row=0, column=0, padx=(0, 6))

        self.bpm_add_folder_btn = ctk.CTkButton(
            toolbar,
            text=self.i18n.t("bpm_btn_add_folder"),
            width=115,
            height=34,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._browse_bpm_folder,
        )
        self.bpm_add_folder_btn.grid(row=0, column=1, padx=(0, 6))

        self.bpm_clear_btn = ctk.CTkButton(
            toolbar,
            text=self.i18n.t("bpm_btn_clear"),
            width=72,
            height=34,
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
            command=self._clear_bpm_list,
        )
        self.bpm_clear_btn.grid(row=0, column=2, padx=(0, 8))

        self.bpm_drop_hint_lbl = ctk.CTkLabel(
            toolbar,
            text=self.i18n.t("bpm_drop_hint"),
            font=ctk.CTkFont(size=11),
            text_color=("#775D4F", "#B9AB95"),
            anchor="e",
        )
        self.bpm_drop_hint_lbl.grid(row=0, column=3, sticky="ew", padx=(4, 6))

        self.bpm_stop_btn = ctk.CTkButton(
            toolbar,
            text=self.i18n.t("bpm_btn_stop"),
            width=95,
            height=34,
            corner_radius=10,
            fg_color=("#AC3037", "#AA363A"),
            hover_color=("#8F252B", "#8F252B"),
            text_color="#FFFFFF",
            command=self._stop_bpm_scan,
        )
        self.bpm_stop_btn.grid(row=0, column=4)
        self.bpm_stop_btn.grid_remove()

        # Row 2: Side-by-side split — Track list on the left, Selected track details & BPM Timeline on the right
        split_frame = ctk.CTkFrame(tab, fg_color="transparent")
        split_frame.grid(row=2, column=0, sticky="nsew", padx=8, pady=4)
        split_frame.grid_rowconfigure(0, weight=1)
        split_frame.grid_columnconfigure(0, weight=10, uniform="bpm_panes")
        split_frame.grid_columnconfigure(1, weight=11, uniform="bpm_panes")

        # Left pane: Results Table (borderless Treeview + native CustomTkinter scrollbar)
        table_frame = ctk.CTkFrame(
            split_frame,
            corner_radius=12,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#181612"),
        )
        table_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 4), pady=0)
        table_frame.grid_columnconfigure(0, weight=1)
        table_frame.grid_rowconfigure(0, weight=1)

        columns = ("title", "bpm", "offset")
        self.bpm_tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="browse",
            style="MultiStep.Treeview",
            height=6,
        )
        self.bpm_tree.heading("title", text=self.i18n.t("bpm_col_title"), anchor="center")
        self.bpm_tree.heading("bpm", text=self.i18n.t("bpm_col_bpm"), anchor="center")
        self.bpm_tree.heading("offset", text=self.i18n.t("bpm_col_offset"), anchor="center")

        self.bpm_tree.column("title", width=200, minwidth=100, anchor="center", stretch=True)
        self.bpm_tree.column("bpm", width=148, minwidth=100, anchor="center", stretch=True)
        self.bpm_tree.column("offset", width=78, minwidth=68, anchor="center", stretch=True)

        self.bpm_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        self.bpm_tree.bind("<<TreeviewSelect>>", self._on_bpm_row_selected)
        self.bpm_tree.bind("<Configure>", self._schedule_table_elision)
        self.bpm_tree.bind("<ButtonRelease-1>", self._schedule_table_elision, add="+")

        self.bpm_tree_scroll = ctk.CTkScrollbar(
            table_frame,
            orientation="vertical",
            width=12,
            fg_color="transparent",
            button_color=("#D6C2AA", "#4A4438"),
            button_hover_color=("#BFA88D", "#5E5748"),
            command=self.bpm_tree.yview,
        )
        self.bpm_tree.configure(yscrollcommand=self.bpm_tree_scroll.set)
        self.bpm_tree_scroll.grid(row=0, column=1, sticky="ns", pady=6, padx=(2, 4))

        # Right pane: Full-height BPM Timeline table on top, summary text + copy/scale buttons below
        detail_frame = ctk.CTkFrame(
            split_frame,
            corner_radius=12,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#181612"),
        )
        detail_frame.grid(row=0, column=1, sticky="nsew", padx=(4, 0), pady=0)
        detail_frame.grid_columnconfigure(0, weight=1)
        detail_frame.grid_rowconfigure(0, weight=1)

        # Row 0: Full-height BPM Timeline Table (inset inside detail_frame so rounded border stays intact,
        # while keeping the same 6px total top/left inset as bpm_tree on the left)
        timeline_table_frame = ctk.CTkFrame(
            detail_frame,
            corner_radius=0,
            border_width=0,
            fg_color="transparent",
        )
        timeline_table_frame.grid(row=0, column=0, sticky="nsew", padx=4, pady=(4, 4))
        timeline_table_frame.grid_columnconfigure(0, weight=1)
        timeline_table_frame.grid_rowconfigure(0, weight=1)

        tl_columns = ("num", "time", "measure", "beat", "bpm")
        self.bpm_timeline_tree = ttk.Treeview(
            timeline_table_frame,
            columns=tl_columns,
            show="headings",
            selectmode="browse",
            style="MultiStep.Timeline.Treeview",
            height=6,
            cursor="hand2",
        )
        self.bpm_timeline_tree.heading("num", text="#", anchor="center")
        self.bpm_timeline_tree.heading("time", text=self.i18n.t("bpm_tl_col_time"), anchor="center")
        self.bpm_timeline_tree.heading("measure", text=self.i18n.t("bpm_tl_col_measure"), anchor="center")
        self.bpm_timeline_tree.heading("beat", text=self.i18n.t("bpm_tl_col_beat"), anchor="center")
        self.bpm_timeline_tree.heading("bpm", text=self.i18n.t("bpm_col_bpm"), anchor="center")

        self.bpm_timeline_tree.column("num", width=42, minwidth=34, anchor="center", stretch=True)
        self.bpm_timeline_tree.column("time", width=155, minwidth=115, anchor="center", stretch=True)
        self.bpm_timeline_tree.column("measure", width=105, minwidth=75, anchor="center", stretch=True)
        self.bpm_timeline_tree.column("beat", width=72, minwidth=60, anchor="center", stretch=True)
        self.bpm_timeline_tree.column("bpm", width=80, minwidth=70, anchor="center", stretch=True)

        self.bpm_timeline_tree.grid(row=0, column=0, sticky="nsew", padx=(2, 0), pady=(2, 0))
        self.bpm_timeline_tree.bind("<ButtonRelease-1>", self._on_bpm_timeline_clicked)
        self.bpm_timeline_tree.bind("<Configure>", self._schedule_table_elision)
        self.bpm_timeline_tree.bind("<ButtonRelease-1>", self._schedule_table_elision, add="+")

        self.bpm_timeline_scroll = ctk.CTkScrollbar(
            timeline_table_frame,
            orientation="vertical",
            width=12,
            fg_color="transparent",
            button_color=("#D6C2AA", "#4A4438"),
            button_hover_color=("#BFA88D", "#5E5748"),
            command=self.bpm_timeline_tree.yview,
        )
        self.bpm_timeline_tree.configure(yscrollcommand=self.bpm_timeline_scroll.set)
        self.bpm_timeline_scroll.grid(row=0, column=1, sticky="ns", pady=(2, 0), padx=(2, 0))

        self._apply_treeview_theme()

        # Row 1: BPM + Offset summary text (first below the BPM Timeline table)
        self.bpm_detail_summary_lbl = ctk.CTkLabel(
            detail_frame,
            text=self.i18n.t("bpm_detail_empty"),
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
            justify="left",
            wraplength=440,
        )
        self.bpm_detail_summary_lbl.grid(row=1, column=0, sticky="ew", padx=10, pady=(2, 4))

        def _update_detail_wrap(event):
            scale = detail_frame._get_widget_scaling() if hasattr(detail_frame, "_get_widget_scaling") else 1.0
            logical_w = event.width / max(0.5, scale)
            self.bpm_detail_summary_lbl.configure(wraplength=max(200, int(logical_w - 24)))

        detail_frame.bind("<Configure>", _update_detail_wrap)

        # Row 2: Copy buttons on the left + 0.5x/1x/2x scale selector on the right
        copy_row = ctk.CTkFrame(detail_frame, fg_color="transparent")
        copy_row.grid(row=2, column=0, sticky="ew", padx=10, pady=(2, 8))

        btn_kwargs = dict(
            height=30,
            corner_radius=8,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("#FDFCF8", "#2B2822"),
            hover_color=("#F1E2CF", "#38342C"),
            text_color=("#311C0F", "#F3EADC"),
        )

        self.bpm_copy_offset_btn = ctk.CTkButton(
            copy_row,
            text=self.i18n.t("bpm_btn_copy_offset"),
            width=106,
            command=self._copy_selected_offset,
            state="disabled",
            **btn_kwargs,
        )
        self.bpm_copy_offset_btn.pack(side="left", padx=(0, 6))

        self.bpm_copy_sm_btn = ctk.CTkButton(
            copy_row,
            text=self.i18n.t("bpm_btn_copy_sm"),
            width=102,
            command=self._copy_selected_sm,
            state="disabled",
            **btn_kwargs,
        )
        self.bpm_copy_sm_btn.pack(side="left", padx=(0, 6))

        self.bpm_sync_check_btn = ctk.CTkButton(
            copy_row,
            text=self.i18n.t("bpm_btn_sync_check"),
            width=96,
            command=self._open_sync_fingerprint_popup,
            state="disabled",
            **btn_kwargs,
        )
        self.bpm_sync_check_btn.pack(side="left")

        # Half / Normal / Double multiplier selector for half/double-time adjustment
        self.bpm_mult_var = tk.StringVar(value="normal")
        self.bpm_mult_seg = ctk.CTkSegmentedButton(
            copy_row,
            values=["half", "normal", "double"],
            variable=self.bpm_mult_var,
            command=self._on_bpm_multiplier_changed,
            height=28,
        )
        self.bpm_mult_seg.pack(side="right", padx=(6, 0))
        self._apply_bpm_mult_labels()

    def _apply_treeview_theme(self):
        """Styles the ttk.Treeview to match CustomTkinter Dark or Light appearance."""
        if not hasattr(self, "bpm_tree"):
            return
        mode = ctk.get_appearance_mode()
        is_dark = mode == "Dark"
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        if is_dark:
            bg = "#181612"
            alt_bg = "#201D18"
            fg = "#F3EADC"
            head_bg = "#2B2822"
            head_fg = "#EDBA67"
            head_sep = "#12100C"
            sel_bg = "#EFAA43"
            sel_fg = "#241808"
        else:
            bg = "#FDFCF8"
            alt_bg = "#F5ECE0"
            fg = "#311C0F"
            head_bg = "#F1E2CF"
            head_fg = "#311C0F"
            head_sep = "#BFA78C"
            sel_bg = "#F6922E"
            sel_fg = "#311C0F"

        # Match font size and generous row height across both tables, with visible column grab handles
        for style_name in ("MultiStep.Treeview", "MultiStep.Timeline.Treeview"):
            style.layout(
                style_name,
                [(f"{style_name}.treearea", {"sticky": "nswe"})],
            )
            style.configure(
                style_name,
                background=bg,
                foreground=fg,
                fieldbackground=bg,
                borderwidth=0,
                highlightthickness=0,
                relief="flat",
                rowheight=32,
                font=("Segoe UI", 11),
            )
            style.configure(
                f"{style_name}.Heading",
                background=head_bg,
                foreground=head_fg,
                bordercolor=head_sep,
                darkcolor=head_sep,
                lightcolor=head_sep,
                borderwidth=1,
                relief="solid",
                padding=(8, 8),
                font=("Segoe UI", 11, "bold"),
            )
            style.map(
                style_name,
                background=[("selected", sel_bg)],
                foreground=[("selected", sel_fg)],
            )
            style.map(
                f"{style_name}.Heading",
                background=[("active", head_bg)],
                bordercolor=[("active", head_sep)],
            )

        if hasattr(self, "bpm_timeline_tree"):
            self.bpm_timeline_tree.tag_configure("odd", background=bg, foreground=fg)
            self.bpm_timeline_tree.tag_configure("even", background=alt_bg, foreground=fg)
        if hasattr(self, "bgv_tree"):
            self.bgv_tree.tag_configure("odd", background=bg, foreground=fg)
            self.bgv_tree.tag_configure("even", background=alt_bg, foreground=fg)

    def _apply_bpm_mult_labels(self):
        """Updates localized Half / Normal / Double labels on the BPM scale segmented button."""
        if not hasattr(self, "bpm_mult_seg"):
            return
        try:
            self.bpm_mult_seg._buttons_dict["half"].configure(text=self.i18n.t("bpm_mult_half"))
            self.bpm_mult_seg._buttons_dict["normal"].configure(text=self.i18n.t("bpm_mult_normal"))
            self.bpm_mult_seg._buttons_dict["double"].configure(text=self.i18n.t("bpm_mult_double"))
        except Exception:
            pass

    def _elide_text(self, text: str, max_px: int) -> str:
        """Truncates text to fit within max_px using Segoe UI 11 metrics, appending '...'."""
        if not text or max_px <= 12:
            return text
        if not hasattr(self, "_table_measure_font"):
            self._table_measure_font = tkfont.Font(family="Segoe UI", size=11)
        f = self._table_measure_font
        if f.measure(text) <= max_px:
            return text
        ellipsis = "..."
        ell_w = f.measure(ellipsis)
        if max_px <= ell_w:
            return ellipsis
        target = max_px - ell_w
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if f.measure(text[:mid]) <= target:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + ellipsis

    def _elide_row_values(self, tree: ttk.Treeview, raw_values: tuple) -> tuple:
        cols = tree["columns"]
        out = []
        for col, val in zip(cols, raw_values):
            col_w = int(tree.column(col, "width"))
            out.append(self._elide_text(str(val), col_w - 14))
        return tuple(out)

    def _refresh_table_elision(self, tree: ttk.Treeview, raw_map: Dict[str, tuple]):
        if not tree or not raw_map:
            return
        for iid, raw_vals in list(raw_map.items()):
            if tree.exists(iid):
                elided = self._elide_row_values(tree, raw_vals)
                if tuple(tree.item(iid, "values")) != elided:
                    tree.item(iid, values=elided)

    def _schedule_table_elision(self, _event=None):
        if self._elide_after_id is not None:
            try:
                self.after_cancel(self._elide_after_id)
            except Exception:
                pass
        self._elide_after_id = self.after(30, self._run_table_elision)

    def _run_table_elision(self):
        self._elide_after_id = None
        if hasattr(self, "bpm_tree"):
            self._refresh_table_elision(self.bpm_tree, self._bpm_tree_raw_values)
        if hasattr(self, "bpm_timeline_tree"):
            self._refresh_table_elision(self.bpm_timeline_tree, self._bpm_timeline_raw_values)

    def _build_status_and_progress(self):
        """Constructs bottom status bar, progress indicators, and collapsible log console."""
        bottom_frame = ctk.CTkFrame(self, fg_color="transparent")
        bottom_frame.grid(row=3, column=0, sticky="nsew", padx=20, pady=(0, 15))
        bottom_frame.grid_columnconfigure(0, weight=1)

        # Status text and speed/ETA indicators
        status_row = ctk.CTkFrame(bottom_frame, fg_color="transparent")
        status_row.pack(fill="x", pady=(5, 4))

        self.status_lbl = ctk.CTkLabel(
            status_row,
            text=self.i18n.t("status_ready"),
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self.status_lbl.pack(side="left")

        self.stats_lbl = ctk.CTkLabel(
            status_row,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=("#6D5D4B", "#A3A3A3"),
            anchor="e",
        )
        self.stats_lbl.pack(side="right")

        # Progress bar
        self.progress_bar = ctk.CTkProgressBar(bottom_frame, height=12)
        self.progress_bar.set(0.0)
        self.progress_bar.pack(fill="x", pady=(0, 8))

        # Quick action row (shown on complete)
        self.complete_actions_frame = ctk.CTkFrame(bottom_frame, fg_color="transparent")
        self.complete_actions_frame.pack(fill="x", pady=(0, 8))

        self.open_result_btn = ctk.CTkButton(
            self.complete_actions_frame,
            text=self.i18n.t("btn_open_file"),
            width=110,
            height=30,
            corner_radius=5,
            fg_color="#237032",
            hover_color="#1b5927",
            text_color="#FFFFFF",
            command=self._open_result_file,
        )
        self.open_result_btn.pack(side="left", padx=(0, 8))

        self.open_result_folder_btn = ctk.CTkButton(
            self.complete_actions_frame,
            text=self.i18n.t("btn_show_in_folder"),
            width=130,
            height=30,
            corner_radius=5,
            fg_color=("#EADBCE", "#2A2A2A"),
            hover_color=("#D8CBBA", "#383838"),
            text_color=("#2E251A", "#F3F4F6"),
            command=self._open_result_folder,
        )
        self.open_result_folder_btn.pack(side="left", padx=(0, 8))

        self.check_bpm_btn = ctk.CTkButton(
            self.complete_actions_frame,
            text=self.i18n.t("btn_check_bpm"),
            width=112,
            height=30,
            corner_radius=5,
            fg_color=("#F6922E", "#EFAA43"),
            hover_color=("#E07E1C", "#D9952E"),
            text_color=("#311C0F", "#241808"),
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._send_last_result_to_bpm,
        )
        self.check_bpm_btn.pack(side="left")
        self.complete_actions_frame.pack_forget()

        # Log toggle button & Log text area
        log_header = ctk.CTkFrame(bottom_frame, fg_color="transparent")
        log_header.pack(fill="x", pady=(2, 4))

        self.log_toggle_btn = ctk.CTkButton(
            log_header,
            text=self.i18n.t("btn_show_log"),
            width=160,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="transparent",
            text_color=("#6D5D4B", "#A3A3A3"),
            hover_color=("#EFE6D6", "#262626"),
            anchor="w",
            command=self._toggle_log_view,
        )
        self.log_toggle_btn.pack(side="left")

        self.copy_log_btn = ctk.CTkButton(
            log_header,
            text=self.i18n.t("btn_copy_log"),
            width=80,
            height=22,
            font=ctk.CTkFont(size=10),
            fg_color="transparent",
            text_color=("#6D5D4B", "#A3A3A3"),
            hover_color=("#EFE6D6", "#262626"),
            command=self._copy_log,
        )

        self.log_textbox = ctk.CTkTextbox(
            bottom_frame,
            height=130,
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="word",
        )
        self._log_visible = False

    # ----------------------------------------------------
    # Drag and Drop Setup & Handlers
    # ----------------------------------------------------

    def _setup_drag_and_drop(self):
        """Enables OLE drag-and-drop on URL entry and Convert tab."""
        try:
            # 1. URL Entry Drop Registration
            self.url_entry.drop_target_register(DND_ALL)
            self.url_entry.dnd_bind("<<Drop>>", self._on_url_drop)
            if hasattr(self.url_entry, "_entry"):
                self.url_entry._entry.drop_target_register(DND_ALL)
                self.url_entry._entry.dnd_bind("<<Drop>>", self._on_url_drop)

            # 2. Convert Tab Drop Zone & Entry Registration
            self.drop_frame.drop_target_register(DND_ALL)
            self.drop_frame.dnd_bind("<<Drop>>", self._on_video_drop)
            self.drop_icon_lbl.drop_target_register(DND_ALL)
            self.drop_icon_lbl.dnd_bind("<<Drop>>", self._on_video_drop)

            self.convert_file_entry.drop_target_register(DND_ALL)
            self.convert_file_entry.dnd_bind("<<Drop>>", self._on_video_drop)
            if hasattr(self.convert_file_entry, "_entry"):
                self.convert_file_entry._entry.drop_target_register(DND_ALL)
                self.convert_file_entry._entry.dnd_bind("<<Drop>>", self._on_video_drop)

            self.tab_convert.drop_target_register(DND_ALL)
            self.tab_convert.dnd_bind("<<Drop>>", self._on_video_drop)

            # 3. BPM Tab Drop Registration (files or folders)
            for widget in (self.tab_bpm, self.bpm_tree, self.bpm_drop_hint_lbl):
                widget.drop_target_register(DND_ALL)
                widget.dnd_bind("<<Drop>>", self._on_bpm_drop)

            # 4. BG Video Tab Drop Registration
            bgv_targets = [
                self.tab_bgvideo,
                self.bgv_audio_entry,
                self.bgv_video_entry,
                self.bgv_tree,
            ]
            if hasattr(self.bgv_audio_entry, "_entry"):
                bgv_targets.append(self.bgv_audio_entry._entry)
            if hasattr(self.bgv_video_entry, "_entry"):
                bgv_targets.append(self.bgv_video_entry._entry)
            for widget in bgv_targets:
                widget.drop_target_register(DND_ALL)
                widget.dnd_bind("<<Drop>>", self._on_bgv_drop)

            # Hover visual feedback on drop zone
            self.drop_frame.dnd_bind("<<DropEnter>>", lambda e: self.drop_frame.configure(border_width=2, border_color=("#F6922E", "#EFAA43"), fg_color=("#F1E2CF", "#2B2822")))
            self.drop_frame.dnd_bind("<<DropLeave>>", lambda e: self.drop_frame.configure(border_width=1, border_color=("#DFCAB2", "#454034"), fg_color=("#F8F1E3", "#181612")))
            self.drop_icon_lbl.dnd_bind("<<DropEnter>>", lambda e: self.drop_frame.configure(border_width=2, border_color=("#F6922E", "#EFAA43"), fg_color=("#F1E2CF", "#2B2822")))
            self.drop_icon_lbl.dnd_bind("<<DropLeave>>", lambda e: self.drop_frame.configure(border_width=1, border_color=("#DFCAB2", "#454034"), fg_color=("#F8F1E3", "#181612")))

        except Exception as e:
            print(f"[DragAndDrop] Registration warning: {e}")

    def _parse_drag_data(self, data: str) -> str:
        """Strips curly braces, extracts clean file path or URL."""
        items = self._parse_drag_data_list(data)
        return items[0] if items else ""

    def _parse_drag_data_list(self, data: str) -> List[str]:
        """Splits TkinterDnD drop payload into a list of clean paths/strings."""
        if not data:
            return []
        try:
            items = self.tk.splitlist(data)
            if items:
                return [it.strip() for it in items if it and it.strip()]
        except Exception:
            pass
        cleaned = data.strip()
        if cleaned.startswith("{") and cleaned.endswith("}"):
            cleaned = cleaned[1:-1].strip()
        return [cleaned] if cleaned else []

    def _on_url_drop(self, event):
        """Triggered when URL or text is dropped onto URL input."""
        raw_data = getattr(event, "data", "")
        cleaned = self._parse_drag_data(raw_data)

        # Check if dropped item is an internet shortcut file (.url)
        if os.path.isfile(cleaned) and cleaned.lower().endswith(".url"):
            try:
                with open(cleaned, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if line.strip().startswith("URL="):
                            cleaned = line.strip().split("URL=", 1)[1].strip()
                            break
            except Exception:
                pass

        if cleaned:
            self.url_entry.delete(0, tk.END)
            self.url_entry.insert(0, cleaned)
            self._log_message(f"URL dropped: {cleaned}")

    def _on_video_drop(self, event):
        """Triggered when a media file is dropped onto Convert tab / drop box."""
        raw_data = getattr(event, "data", "")
        cleaned = self._parse_drag_data(raw_data)
        if cleaned and os.path.exists(cleaned):
            norm = os.path.normpath(cleaned)
            self._set_convert_source_file(norm, auto_detect_mode=True)
            self._log_message(f"File dropped: {norm}")
            # Reset hover border
            self.drop_frame.configure(border_width=1, border_color=("#DFCAB2", "#454034"), fg_color=("#F8F1E3", "#181612"))

    def _set_convert_source_file(self, filepath: str, auto_detect_mode: bool = False):
        """Populates convert file entry, optionally auto-switching mode for .ogg or video files."""
        self.convert_file_entry.delete(0, tk.END)
        self.convert_file_entry.insert(0, filepath)

        if auto_detect_mode:
            _, ext = os.path.splitext(filepath)
            ext_lower = ext.lower()
            if ext_lower == ".ogg" and self.convert_mode_var.get() != "ogg_wav":
                self.convert_mode_var.set("ogg_wav")
                self._sync_convert_mode_ui()
            elif ext_lower in (".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".ts", ".m4v") and self.convert_mode_var.get() != "video_mp4":
                self.convert_mode_var.set("video_mp4")
                self._sync_convert_mode_ui()

        self._update_convert_target_label()

    def _on_convert_mode_toggled(self, choice: str):
        """Handles switching between Video→Editor MP4 and OGG→WAV."""
        self._sync_convert_mode_ui()

    def _sync_convert_mode_ui(self):
        """Updates Convert tab labels, placeholders, and button text for the active mode."""
        is_ogg = self.convert_mode_var.get() == "ogg_wav"
        self.convert_mode_lbl.configure(text=self.i18n.t("convert_mode_label"))
        try:
            self.convert_mode_seg._buttons_dict["video_mp4"].configure(text=self.i18n.t("convert_mode_video"))
            self.convert_mode_seg._buttons_dict["ogg_wav"].configure(text=self.i18n.t("convert_mode_ogg_wav"))
        except Exception:
            pass

        if is_ogg:
            self.convert_info_lbl.configure(text=self.i18n.t("convert_info_ogg_wav"))
            self.drop_icon_lbl.configure(text=self.i18n.t("drop_zone_prompt_ogg"))
            self.file_lbl.configure(text=self.i18n.t("source_audio_ogg"))
            self.convert_file_entry.configure(placeholder_text=self.i18n.t("convert_placeholder_ogg"))
            self.browse_file_btn.configure(text=self.i18n.t("btn_choose_ogg"))
        else:
            self.convert_info_lbl.configure(text=self.i18n.t("convert_info"))
            self.drop_icon_lbl.configure(text=self.i18n.t("drop_zone_prompt"))
            self.file_lbl.configure(text=self.i18n.t("source_video"))
            self.convert_file_entry.configure(placeholder_text=self.i18n.t("convert_placeholder"))
            self.browse_file_btn.configure(text=self.i18n.t("btn_choose_video"))

        if not self._is_working:
            self.convert_btn.configure(
                text=self.i18n.t("btn_convert_ogg_wav" if is_ogg else "btn_convert")
            )

        self._update_convert_target_label()

    def _update_convert_target_label(self):
        """Updates the target output filename preview based on active conversion mode."""
        is_ogg = self.convert_mode_var.get() == "ogg_wav"
        curr_file = self.convert_file_entry.get().strip()
        if curr_file:
            base, ext = os.path.splitext(curr_file)
            if is_ogg:
                target_name = f"{os.path.basename(base)}_converted.wav" if ext.lower() == ".wav" else f"{os.path.basename(base)}.wav"
            else:
                target_name = f"{os.path.basename(base)}_editable.mp4"
            self.convert_target_lbl.configure(text=self.i18n.t("target_desc_filled", path=target_name))
        else:
            self.convert_target_lbl.configure(
                text=self.i18n.t("target_desc_empty_ogg" if is_ogg else "target_desc_empty")
            )

    # ----------------------------------------------------
    # Localization & Dynamic Refresh
    # ----------------------------------------------------

    def _on_language_changed(self, choice: str):
        """Handles user selecting a different language from dropdown."""
        lang_map = {"Polski": "pl", "English": "en", "日本語": "ja"}
        code = lang_map.get(choice, "pl")
        self.i18n.set_language(code)
        self.config_manager.set("language", code)
        self._refresh_localized_texts()

    def _attach_tooltips(self):
        """Attaches theme-aware, localized hover tooltips to key controls."""
        self._tooltips = [
            Tooltip(self.credits_btn, lambda: self.i18n.t("tt_credits")),
            Tooltip(self.lang_option, lambda: self.i18n.t("tt_lang")),
            Tooltip(self.theme_option, lambda: self.i18n.t("tt_theme")),
            *[Tooltip(btn, lambda: self.i18n.t("tt_tab_drag")) for btn in self._tab_buttons.values()],
            Tooltip(self.convert_mode_seg, lambda: self.i18n.t("tt_convert_preset")),
            Tooltip(self.drop_frame, lambda: self.i18n.t("tt_convert_drop")),
            Tooltip(self.drop_icon_lbl, lambda: self.i18n.t("tt_convert_drop")),
            Tooltip(self.convert_btn, lambda: self.i18n.t("tt_convert_btn")),
            Tooltip(self.bpm_add_files_btn, lambda: self.i18n.t("tt_bpm_add_files")),
            Tooltip(self.bpm_add_folder_btn, lambda: self.i18n.t("tt_bpm_add_folder")),
            Tooltip(self.bpm_mult_seg, lambda: self.i18n.t("tt_bpm_mult")),
            Tooltip(self.bpm_copy_offset_btn, lambda: self.i18n.t("tt_bpm_copy_offset")),
            Tooltip(self.bpm_copy_sm_btn, lambda: self.i18n.t("tt_bpm_copy_sm")),
            Tooltip(self.bpm_sync_check_btn, lambda: self.i18n.t("tt_bpm_sync_check")),
            Tooltip(self.bpm_timeline_tree, lambda: self.i18n.t("tt_bpm_timeline")),
            Tooltip(self.url_entry, lambda: self.i18n.t("tt_fetch_url")),
            Tooltip(self.mode_seg, lambda: self.i18n.t("tt_fetch_mode")),
            Tooltip(self.convert_editor_check, lambda: self.i18n.t("tt_fetch_editor")),
            Tooltip(self.auto_send_bpm_check, lambda: self.i18n.t("tt_fetch_auto_bpm")),
            Tooltip(self.update_engine_btn, lambda: self.i18n.t("tt_fetch_update")),
            Tooltip(self.bgv_audio_entry, lambda: self.i18n.t("tt_bgv_audio")),
            Tooltip(self.bgv_video_entry, lambda: self.i18n.t("tt_bgv_video")),
            Tooltip(self.bgv_offset_entry, lambda: self.i18n.t("tt_bgv_offset")),
            Tooltip(self.bgv_redetect_btn, lambda: self.i18n.t("tt_bgv_redetect")),
            Tooltip(self.bgv_export_btn, lambda: self.i18n.t("tt_bgv_export")),
            Tooltip(self.bgv_copy_tag_btn, lambda: self.i18n.t("tt_bgv_copy_tag")),
        ]

    def _refresh_localized_texts(self):
        """Updates all UI widget texts to the active locale."""
        self.title(self.i18n.t("app_title"))
        self.title_lbl.configure(text=self.i18n.t("app_title"))
        self.engine_lbl.configure(text=self.i18n.t("engine_status", ver=self.current_ytdlp_ver))
        self.update_engine_btn.configure(text=self.i18n.t("btn_update_ytdlp"))

        if hasattr(self, "ffmpeg_banner_lbl"):
            self.ffmpeg_banner_lbl.configure(text=self.i18n.t("ffmpeg_missing_banner"))
            self.download_ffmpeg_btn.configure(text=self.i18n.t("btn_download_ffmpeg"))

        # Custom tab buttons & descriptions
        for key, btn in self._tab_buttons.items():
            btn.configure(text=self.i18n.t(self._tab_key_to_i18n[key]))
        self.convert_desc_lbl.configure(text=self.i18n.t("tab_desc_convert"))
        self.bpm_desc_lbl.configure(text=self.i18n.t("tab_desc_bpm"))
        self.bgv_desc_lbl.configure(text=self.i18n.t("tab_desc_bgvideo"))
        self.download_desc_lbl.configure(text=self.i18n.t("tab_desc_download"))

        # Download tab
        self.url_lbl.configure(text=self.i18n.t("url_label"))
        self.url_entry.configure(placeholder_text=self.i18n.t("url_placeholder"))
        self.paste_btn.configure(text=self.i18n.t("btn_paste"))
        self.clear_btn.configure(text=self.i18n.t("btn_clear"))
        self.mode_lbl.configure(text=self.i18n.t("download_type"))

        # Mode segmented button values & texts
        is_video = self.mode_var.get() == "video"
        self.mode_seg.configure(values=["video", "audio"])
        try:
            self.mode_seg._buttons_dict["video"].configure(text=self.i18n.t("type_video"))
            self.mode_seg._buttons_dict["audio"].configure(text=self.i18n.t("type_audio"))
        except Exception:
            pass

        self._sync_quality_menu()
        self.dir_lbl.configure(text=self.i18n.t("save_folder"))
        self.browse_btn.configure(text=self.i18n.t("btn_browse"))
        self.open_folder_btn.configure(text=self.i18n.t("btn_open_folder"))
        self.opt_lbl.configure(text=self.i18n.t("options_label"))
        self.convert_editor_check.configure(text=self.i18n.t("chk_convert_editor"))
        self.convert_hint_lbl.configure(text=self.i18n.t("convert_hint"))

        if not self._is_working:
            self.action_btn.configure(text=self.i18n.t("btn_download"))
            self.status_lbl.configure(text=self.i18n.t("status_ready"))

        # Convert tab
        self.out_lbl.configure(text=self.i18n.t("output_target"))
        self._sync_convert_mode_ui()

        # BPM tab
        if hasattr(self, "bpm_add_files_btn"):
            self.bpm_add_files_btn.configure(text=self.i18n.t("bpm_btn_add_files"))
            self.bpm_add_folder_btn.configure(text=self.i18n.t("bpm_btn_add_folder"))
            self.bpm_clear_btn.configure(text=self.i18n.t("bpm_btn_clear"))
            self.bpm_stop_btn.configure(text=self.i18n.t("bpm_btn_stop"))
            self.bpm_drop_hint_lbl.configure(text=self.i18n.t("bpm_drop_hint"))
            self.bpm_tree.heading("title", text=self.i18n.t("bpm_col_title"))
            self.bpm_tree.heading("bpm", text=self.i18n.t("bpm_col_bpm"))
            self.bpm_tree.heading("offset", text=self.i18n.t("bpm_col_offset"))
            if hasattr(self, "bpm_timeline_tree"):
                self.bpm_timeline_tree.heading("time", text=self.i18n.t("bpm_tl_col_time"))
                self.bpm_timeline_tree.heading("measure", text=self.i18n.t("bpm_tl_col_measure"))
                self.bpm_timeline_tree.heading("beat", text=self.i18n.t("bpm_tl_col_beat"))
                self.bpm_timeline_tree.heading("bpm", text=self.i18n.t("bpm_col_bpm"))
            self.bpm_copy_offset_btn.configure(text=self.i18n.t("bpm_btn_copy_offset"))
            self.bpm_copy_sm_btn.configure(text=self.i18n.t("bpm_btn_copy_sm"))
            if hasattr(self, "bpm_sync_check_btn"):
                self.bpm_sync_check_btn.configure(text=self.i18n.t("bpm_btn_sync_check"))
            self._apply_bpm_mult_labels()
            self._render_selected_bpm_details()

        # BG Video tab
        if hasattr(self, "bgv_audio_lbl"):
            self.bgv_audio_lbl.configure(text=self.i18n.t("bgv_audio_label"))
            self.bgv_video_lbl.configure(text=self.i18n.t("bgv_video_label"))
            self.bgv_audio_entry.configure(placeholder_text=self.i18n.t("bgv_audio_placeholder"))
            self.bgv_video_entry.configure(placeholder_text=self.i18n.t("bgv_video_placeholder"))
            self.bgv_choose_audio_btn.configure(text=self.i18n.t("bgv_btn_choose_audio"))
            self.bgv_choose_video_btn.configure(text=self.i18n.t("bgv_btn_choose_video"))
            self.bgv_offset_lbl.configure(text=self.i18n.t("bgv_offset_label"))
            self.bgv_redetect_btn.configure(text=self.i18n.t("bgv_btn_redetect"))
            self.bgv_preset_lbl.configure(text=self.i18n.t("bgv_preset_badge"))
            self.bgv_tree.heading("idx", text=self.i18n.t("bgv_col_idx"))
            self.bgv_tree.heading("audio", text=self.i18n.t("bgv_col_audio"))
            self.bgv_tree.heading("video", text=self.i18n.t("bgv_col_video"))
            self.bgv_tree.heading("dur", text=self.i18n.t("bgv_col_dur"))
            self.bgv_tree.heading("match", text=self.i18n.t("bgv_col_match"))
            self.bgv_output_lbl.configure(text=self.i18n.t("bgv_output_label"))
            self.bgv_save_as_btn.configure(text=self.i18n.t("bgv_btn_save_as"))
            self.bgv_copy_tag_btn.configure(text=self.i18n.t("bgv_btn_copy_bgchanges"))
            if not self._is_working:
                self.bgv_export_btn.configure(text=self.i18n.t("bgv_btn_export"))
            self._update_bgv_offset_hint()
            self._update_bgv_output_label()
            self._refresh_bgv_preview_table()

        # Header & Fetch extra controls
        if hasattr(self, "credits_btn"):
            self.credits_btn.configure(text=self.i18n.t("btn_credits"))
        if hasattr(self, "auto_send_bpm_check"):
            self.auto_send_bpm_check.configure(text=self.i18n.t("chk_auto_send_bpm"))

        # Bottom
        self.open_result_btn.configure(text=self.i18n.t("btn_open_file"))
        self.open_result_folder_btn.configure(text=self.i18n.t("btn_show_in_folder"))
        if hasattr(self, "check_bpm_btn"):
            self.check_bpm_btn.configure(text=self.i18n.t("btn_check_bpm"))
        self.log_toggle_btn.configure(text=self.i18n.t("btn_hide_log" if self._log_visible else "btn_show_log"))
        self.copy_log_btn.configure(text=self.i18n.t("btn_copy_log"))

    # ----------------------------------------------------
    # Event Handlers & Helper Methods
    # ----------------------------------------------------

    def _paste_clipboard(self):
        """Pastes URL from Windows clipboard."""
        try:
            clipboard_text = self.clipboard_get().strip()
            if clipboard_text:
                self.url_entry.delete(0, tk.END)
                self.url_entry.insert(0, clipboard_text)
        except Exception:
            pass

    def _browse_directory(self):
        """Opens folder picker and remembers chosen path."""
        current_dir = self.config_manager.get("download_dir")
        chosen = filedialog.askdirectory(
            initialdir=current_dir,
            title=self.i18n.t("save_folder"),
        )
        if chosen:
            chosen_normalized = os.path.normpath(chosen)
            self.config_manager.set("download_dir", chosen_normalized)
            self.dir_entry.configure(state="normal")
            self.dir_entry.delete(0, tk.END)
            self.dir_entry.insert(0, chosen_normalized)
            self.dir_entry.configure(state="readonly")
            self._log_message(f"Save folder changed to: {chosen_normalized}")

    def _open_current_directory(self):
        """Opens current download directory in Windows Explorer."""
        target_dir = self.config_manager.get("download_dir")
        if os.path.exists(target_dir):
            os.startfile(target_dir)
        else:
            messagebox.showwarning(
                self.i18n.t("dialog_folder_not_found_title"),
                self.i18n.t("dialog_folder_not_found_msg", path=target_dir)
            )

    def _browse_convert_file(self):
        """Opens file picker for standalone conversion."""
        is_ogg = self.convert_mode_var.get() == "ogg_wav"
        if is_ogg:
            title = self.i18n.t("source_audio_ogg")
            filetypes = [
                ("OGG Audio", "*.ogg"),
                ("Audio Files", "*.ogg *.opus *.mp3 *.flac *.m4a *.wav"),
                ("All Files", "*.*"),
            ]
        else:
            title = self.i18n.t("source_video")
            filetypes = [
                ("Video Files", "*.mp4 *.mkv *.webm *.mov *.avi *.flv *.ts *.m4v"),
                ("OGG Audio", "*.ogg"),
                ("All Files", "*.*"),
            ]

        chosen = filedialog.askopenfilename(title=title, filetypes=filetypes)
        if chosen:
            norm = os.path.normpath(chosen)
            self._set_convert_source_file(norm, auto_detect_mode=True)

    def _on_mode_toggled(self, choice: str):
        """Switches between Video and Audio modes."""
        is_video = choice == "video"
        self.config_manager.set("media_type", "video" if is_video else "audio")
        self._sync_quality_menu()

    def _sync_quality_menu(self):
        """Updates quality menu items and video-only option state depending on Video or Audio mode."""
        is_video = self.mode_var.get() == "video"
        if is_video:
            self.quality_label.configure(text=self.i18n.t("quality_label_video"))
            best_text = self.i18n.t("opt_best")
            self.quality_menu.configure(values=[best_text, "1080p", "720p", "480p"])
            saved_q = self.config_manager.get("video_quality", "best")
            label_map = {"best": best_text, "1080p": "1080p", "720p": "720p", "480p": "480p"}
            self.quality_menu.set(label_map.get(saved_q, best_text))
        else:
            self.quality_label.configure(text=self.i18n.t("quality_label_audio"))
            self.quality_menu.configure(values=["MP3 (192k)", "WAV"])
            saved_a = self.config_manager.get("audio_format", "mp3")
            label_map = {"mp3": "MP3 (192k)", "wav": "WAV"}
            if saved_a not in label_map:
                saved_a = "mp3"
                self.config_manager.set("audio_format", saved_a)
            self.quality_menu.set(label_map[saved_a])

        if hasattr(self, "convert_editor_check"):
            self.convert_editor_check.configure(state="normal" if (is_video and not self._is_working) else "disabled")
        if hasattr(self, "auto_send_bpm_check"):
            self.auto_send_bpm_check.configure(state="normal" if ((not is_video) and not self._is_working) else "disabled")

    def _on_quality_changed(self, choice: str):
        """Stores quality / format preferences."""
        is_video = self.mode_var.get() == "video"
        if is_video:
            val = "best" if choice == self.i18n.t("opt_best") or "Best" in choice else choice
            self.config_manager.set("video_quality", val)
        else:
            val = choice.split()[0].lower()
            self.config_manager.set("audio_format", val)

    def _on_convert_editor_toggled(self):
        """Saves editor conversion preference."""
        val = self.convert_editor_var.get()
        self.config_manager.set("convert_for_editor", val)

    def _on_auto_send_bpm_toggled(self):
        """Saves auto-send-to-BPM preference for fetched audio."""
        val = self.auto_send_bpm_var.get()
        self.config_manager.set("auto_send_bpm", val)

    def _on_theme_changed(self, choice: str):
        """Applies and saves theme preference."""
        ctk.set_appearance_mode(choice)
        self.config_manager.set("theme", choice)
        self._apply_treeview_theme()

    # ----------------------------------------------------
    # BPM Analyzer Handlers
    # ----------------------------------------------------

    def _browse_bpm_files(self):
        """Opens multi-file picker for BPM analysis."""
        files = filedialog.askopenfilenames(
            title=self.i18n.t("bpm_btn_add_files"),
            filetypes=[
                ("Audio & Video (MP3, MP4, OGG, WAV, FLAC)", "*.mp3 *.mp4 *.ogg *.wav *.flac"),
                ("All Files", "*.*"),
            ],
        )
        if files:
            self._enqueue_bpm_paths(list(files))

    def _browse_bpm_folder(self):
        """Opens folder picker to scan all supported files inside."""
        folder = filedialog.askdirectory(title=self.i18n.t("bpm_btn_add_folder"))
        if folder:
            self._enqueue_bpm_paths([folder])

    def _on_bpm_drop(self, event):
        """Handles dropping one or more files/folders onto the BPM tab."""
        raw_data = getattr(event, "data", "")
        paths = self._parse_drag_data_list(raw_data)
        if paths:
            self._enqueue_bpm_paths(paths)

    def _enqueue_bpm_paths(self, paths: List[str]):
        """Collects supported files and starts async BPM scan."""
        files = collect_supported_files(paths)
        if not files:
            self.status_lbl.configure(text=self.i18n.t("bpm_no_supported_files"))
            return

        self.bpm_stop_btn.configure(state="normal")
        self.bpm_stop_btn.grid()
        self.progress_bar.set(0.0)
        self.stats_lbl.configure(text="")
        self.complete_actions_frame.pack_forget()
        self._log_message(f"Starting BPM scan for {len(files)} file(s)...")
        self._bpm_run_id = self.bpm_runner.start_batch_async(files)

    def _stop_bpm_scan(self):
        """Cancels an active BPM batch scan."""
        self._bpm_run_id = self.bpm_runner.cancel()
        self.bpm_stop_btn.configure(state="normal")
        self.bpm_stop_btn.grid_remove()
        self.status_lbl.configure(text=self.i18n.t("status_cancelled"))

    def _clear_bpm_list(self):
        """Clears the BPM table and details panel."""
        self._bpm_run_id = self.bpm_runner.cancel()
        self.bpm_stop_btn.configure(state="normal")
        self.bpm_stop_btn.grid_remove()
        for item in self.bpm_tree.get_children():
            self.bpm_tree.delete(item)
        self._bpm_results.clear()
        self._bpm_tree_raw_values.clear()
        self._selected_bpm_iid = None
        self._render_selected_bpm_details()

    def _on_bpm_progress(self, run_id: int, pct: float, cur: int, total: int, filename: str):
        def _update():
            if run_id != self._bpm_run_id:
                return
            self.progress_bar.set(pct / 100.0)
            self.status_lbl.configure(
                text=self.i18n.t("bpm_scanning", cur=cur, total=total, name=filename)
            )
        self.after(0, _update)

    def _on_bpm_track_done(self, run_id: int, idx: int, total: int, result: TrackBpmResult):
        def _insert():
            if run_id != self._bpm_run_id:
                return
            iid = result.filepath
            self._bpm_results[iid] = result
            bpm_str = self._format_bpm_for_table(result)
            off_str = "—" if result.error else f"{result.suggested_offset_sec:.3f}"
            raw_values = (result.title, bpm_str, off_str)
            self._bpm_tree_raw_values[iid] = raw_values
            values = self._elide_row_values(self.bpm_tree, raw_values)

            if self.bpm_tree.exists(iid):
                self.bpm_tree.item(iid, values=values)
            else:
                self.bpm_tree.insert("", tk.END, iid=iid, values=values)

            if result.error:
                self._log_message(f"BPM error ({result.title}): {result.error}")
            else:
                seg_info = f" [{len(result.segments)} segments]" if result.is_multi_bpm else ""
                self._log_message(
                    f"BPM {result.title}: {result.primary_bpm:.2f} BPM{seg_info}, "
                    f"1st beat {result.first_beat_sec:.3f}s, offset {result.suggested_offset_sec:.3f}"
                )

            # Auto-select first track if nothing selected yet
            if self._selected_bpm_iid is None or self._selected_bpm_iid == iid:
                self.bpm_tree.selection_set(iid)
                self._selected_bpm_iid = iid
                self._render_selected_bpm_details()

            pct = ((idx + 1) / max(1, total)) * 100.0
            self.progress_bar.set(pct / 100.0)
        self.after(0, _insert)

    def _on_bpm_complete(self, run_id: int, success: bool, cancelled: bool, detail: str):
        def _done():
            if run_id != self._bpm_run_id:
                return
            self.bpm_stop_btn.configure(state="normal")
            self.bpm_stop_btn.grid_remove()
            if success:
                self.progress_bar.set(1.0)
                self.status_lbl.configure(text=self.i18n.t("bpm_scan_done", count=len(self._bpm_results)))
            elif cancelled:
                self.status_lbl.configure(text=self.i18n.t("status_cancelled"))
            else:
                self.status_lbl.configure(text=detail or self.i18n.t("status_error"))
        self.after(0, _done)

    def _format_bpm_for_table(self, res: TrackBpmResult) -> str:
        if res.error:
            return "Error"
        m = self._bpm_multiplier
        p = res.primary_bpm * m
        if res.is_multi_bpm and abs(res.max_bpm - res.min_bpm) >= 1.0:
            return f"{format_bpm_value(p)} ({res.min_bpm * m:.1f}–{res.max_bpm * m:.1f})"
        return format_bpm_value(p)

    def _on_bpm_multiplier_changed(self, choice: str):
        mult_map = {"half": 0.5, "normal": 1.0, "double": 2.0}
        self._bpm_multiplier = mult_map.get(choice, 1.0)
        # Refresh BPM column for all rows
        for iid, res in self._bpm_results.items():
            if self.bpm_tree.exists(iid):
                off_str = "—" if res.error else f"{res.suggested_offset_sec:.3f}"
                raw_vals = (res.title, self._format_bpm_for_table(res), off_str)
                self._bpm_tree_raw_values[iid] = raw_vals
                self.bpm_tree.item(
                    iid,
                    values=self._elide_row_values(self.bpm_tree, raw_vals),
                )
        self._render_selected_bpm_details()

    def _on_bpm_row_selected(self, _event=None):
        sel = self.bpm_tree.selection()
        self._selected_bpm_iid = sel[0] if sel else None
        self._render_selected_bpm_details()

    def _render_selected_bpm_details(self):
        """Updates the details summary, copy button states, and BPM timeline box."""
        if not hasattr(self, "bpm_detail_summary_lbl"):
            return
        res = self._bpm_results.get(self._selected_bpm_iid) if self._selected_bpm_iid else None

        copy_btns = (
            self.bpm_copy_offset_btn,
            self.bpm_copy_sm_btn,
            self.bpm_sync_check_btn,
        )

        self._bpm_timeline_row_bpms = {}
        self._bpm_timeline_raw_values = {}
        for item in self.bpm_timeline_tree.get_children():
            self.bpm_timeline_tree.delete(item)

        if not res:
            self.bpm_detail_summary_lbl.configure(text=self.i18n.t("bpm_detail_empty"))
            for btn in copy_btns:
                btn.configure(state="disabled")
            return

        if res.error:
            self.bpm_detail_summary_lbl.configure(text=f"Error ({res.title}): {res.error}")
            for btn in copy_btns:
                btn.configure(state="disabled")
            return

        m = self._bpm_multiplier
        bpm_val = res.primary_bpm * m
        summary = (
            f"{self.i18n.t('bpm_lbl_bpm')} {format_bpm_value(bpm_val)}   |   "
            f"{self.i18n.t('bpm_lbl_offset')} {res.suggested_offset_sec:.3f}"
        )
        self.bpm_detail_summary_lbl.configure(text=summary)
        for btn in copy_btns:
            btn.configure(state="normal")

        seg_beats = res.compute_segment_beats(multiplier=m)
        if res.is_multi_bpm:
            for idx, (seg, beat_pos, measure, beat_in_m) in enumerate(seg_beats, start=1):
                seg_bpm = format_bpm_value(seg.bpm * m)
                tag = "odd" if idx % 2 == 1 else "even"
                raw_vals = (
                    str(idx),
                    f"{_format_mmss(seg.start_sec)}–{_format_mmss(seg.end_sec)}",
                    f"M{measure} B{beat_in_m:.3f}",
                    f"{beat_pos:.3f}",
                    seg_bpm,
                )
                iid = self.bpm_timeline_tree.insert(
                    "",
                    "end",
                    values=self._elide_row_values(self.bpm_timeline_tree, raw_vals),
                    tags=(tag,),
                )
                self._bpm_timeline_raw_values[iid] = raw_vals
                self._bpm_timeline_row_bpms[iid] = seg_bpm
        else:
            seg = res.segments[0] if res.segments else None
            end_str = _format_mmss(seg.end_sec) if seg else _format_mmss(res.duration_sec)
            bpm_str = format_bpm_value(bpm_val)
            raw_vals = (
                "1",
                f"0:00.000–{end_str}",
                "M0 B0.000",
                "0.000",
                bpm_str,
            )
            iid = self.bpm_timeline_tree.insert(
                "",
                "end",
                values=self._elide_row_values(self.bpm_timeline_tree, raw_vals),
                tags=("odd",),
            )
            self._bpm_timeline_raw_values[iid] = raw_vals
            self._bpm_timeline_row_bpms[iid] = bpm_str

    def _on_bpm_timeline_clicked(self, event):
        """Copies the clicked timeline row's BPM number to clipboard."""
        if not self._bpm_timeline_row_bpms or not hasattr(self, "bpm_timeline_tree"):
            return
        region = self.bpm_timeline_tree.identify_region(event.x, event.y)
        if region not in ("cell", "tree"):
            return
        row_iid = self.bpm_timeline_tree.identify_row(event.y)
        if not row_iid or row_iid not in self._bpm_timeline_row_bpms:
            return
        self.bpm_timeline_tree.selection_set(row_iid)
        self._copy_to_clipboard(self._bpm_timeline_row_bpms[row_iid])

    def _copy_to_clipboard(self, text: str, preview: Optional[str] = None):
        self.clipboard_clear()
        self.clipboard_append(text)
        shown = preview if preview is not None else text
        msg = self.i18n.t("bpm_copied", val=shown)
        self.status_lbl.configure(text=msg)
        self._log_message(msg)

    def _copy_selected_offset(self):
        res = self._bpm_results.get(self._selected_bpm_iid) if self._selected_bpm_iid else None
        if res and not res.error:
            val = f"{res.suggested_offset_sec:.3f}"
            self._copy_to_clipboard(val)

    def _copy_selected_sm(self):
        res = self._bpm_results.get(self._selected_bpm_iid) if self._selected_bpm_iid else None
        if res and not res.error:
            payload = res.format_sm_bpms(multiplier=self._bpm_multiplier)
            self._copy_to_clipboard(payload, "#BPMS")

    def _toggle_log_view(self):
        """Expands or collapses log viewer."""
        if self._log_visible:
            self.log_textbox.pack_forget()
            self.copy_log_btn.pack_forget()
            self.log_toggle_btn.configure(text=self.i18n.t("btn_show_log"))
            self._log_visible = False
        else:
            self.copy_log_btn.pack(side="right")
            self.log_textbox.pack(fill="x", pady=(2, 0))
            self.log_toggle_btn.configure(text=self.i18n.t("btn_hide_log"))
            self._log_visible = True

    def _copy_log(self):
        """Copies log textbox content to clipboard."""
        text = self.log_textbox.get("1.0", tk.END).strip()
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._log_message(self.i18n.t("log_copied"))

    def _log_message(self, message: str):
        """Appends message to log console."""
        self.log_textbox.insert(tk.END, f"{message}\n")
        self.log_textbox.see(tk.END)

    def _toggle_download_action(self):
        """Starts or cancels download task."""
        if self._is_working:
            self._cancel_active_job()
            return

        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning(
                self.i18n.t("dialog_missing_url_title"),
                self.i18n.t("dialog_missing_url_msg"),
            )
            return

        download_dir = self.config_manager.get("download_dir")
        is_video = self.mode_var.get() == "video"
        media_type = "video" if is_video else "audio"
        video_quality = self.config_manager.get("video_quality", "best")
        audio_format = self.config_manager.get("audio_format", "mp3")
        if audio_format not in ("mp3", "wav"):
            audio_format = "mp3"
        convert_for_editor = self.convert_editor_var.get() if is_video else False

        self._active_job_kind = "download"
        self._set_working_state(True, self.i18n.t("btn_cancel_download"))
        self.complete_actions_frame.pack_forget()
        self.progress_bar.set(0.0)
        self.status_lbl.configure(text=self.i18n.t("status_starting_dl"))
        self.stats_lbl.configure(text="")

        self.downloader.start_download_async(
            url=url,
            download_dir=download_dir,
            media_type=media_type,
            video_quality=video_quality,
            audio_format=audio_format,
            convert_for_editor=convert_for_editor,
        )

    def _start_standalone_convert(self):
        """Starts standalone video or OGG-to-WAV conversion."""
        if self._is_working:
            self._cancel_active_job()
            return

        input_path = self.convert_file_entry.get().strip()
        if not input_path or not os.path.exists(input_path):
            messagebox.showwarning(
                self.i18n.t("dialog_missing_file_title"),
                self.i18n.t("dialog_missing_file_msg"),
            )
            return

        mode = self.convert_mode_var.get()
        self._active_job_kind = "convert"
        self._set_working_state(True, self.i18n.t("btn_cancel_convert"))
        self.complete_actions_frame.pack_forget()
        self.progress_bar.set(0.0)
        status_key = "status_convert_starting_ogg" if mode == "ogg_wav" else "status_convert_starting"
        self.status_lbl.configure(text=self.i18n.t(status_key))
        self.stats_lbl.configure(text="")

        self.downloader.start_convert_async(input_path, mode=mode)

    def _set_working_state(self, working: bool, cancel_text: str = ""):
        """Toggles controls between working and idle states."""
        self._is_working = working
        if working:
            self.action_btn.configure(
                text=cancel_text or self.i18n.t("btn_cancel_download"),
                fg_color=("#AC3037", "#AA363A"),
                hover_color=("#8F252B", "#8F252B"),
                text_color="#FFFFFF",
                state="normal",
            )
            self.convert_btn.configure(
                text=cancel_text or self.i18n.t("btn_cancel_convert"),
                fg_color=("#AC3037", "#AA363A"),
                hover_color=("#8F252B", "#8F252B"),
                text_color="#FFFFFF",
                state="normal",
            )
            if hasattr(self, "bgv_export_btn"):
                self.bgv_export_btn.configure(
                    text=cancel_text or self.i18n.t("bgv_btn_cancel"),
                    fg_color=("#AC3037", "#AA363A"),
                    hover_color=("#8F252B", "#8F252B"),
                    text_color="#FFFFFF",
                    state="normal",
                )
        else:
            self.action_btn.configure(
                text=self.i18n.t("btn_download"),
                fg_color=("#F6922E", "#EFAA43"),
                hover_color=("#E07E1C", "#D9952E"),
                text_color=("#311C0F", "#241808"),
                state="normal",
            )
            convert_btn_key = "btn_convert_ogg_wav" if self.convert_mode_var.get() == "ogg_wav" else "btn_convert"
            self.convert_btn.configure(
                text=self.i18n.t(convert_btn_key),
                fg_color=("#F6922E", "#EFAA43"),
                hover_color=("#E07E1C", "#D9952E"),
                text_color=("#311C0F", "#241808"),
                state="normal",
            )
            if hasattr(self, "bgv_export_btn"):
                self.bgv_export_btn.configure(
                    text=self.i18n.t("bgv_btn_export"),
                    fg_color=("#F6922E", "#EFAA43"),
                    hover_color=("#E07E1C", "#D9952E"),
                    text_color=("#311C0F", "#241808"),
                    state="normal",
                )

    # ----------------------------------------------------
    # Downloader Callbacks (Thread-Safe via root.after)
    # ----------------------------------------------------

    def _on_progress(self, percent: float, status_text: str, speed_text: str, eta_text: str):
        def _update():
            self.progress_bar.set(percent / 100.0)
            if status_text:
                self.status_lbl.configure(text=status_text)
            stats = []
            if speed_text:
                stats.append(speed_text)
            if eta_text:
                stats.append(eta_text)
            self.stats_lbl.configure(text=" | ".join(stats))
        self.after(0, _update)

    def _on_log(self, message: str):
        self.after(0, lambda: self._log_message(message))

    def _on_complete(self, success: bool, filepath: Optional[str], summary: str):
        def _update():
            self._set_working_state(False)
            if success and filepath:
                self._last_result_file = filepath
                self.status_lbl.configure(text=summary)
                self.progress_bar.set(1.0)
                ext = os.path.splitext(filepath)[1].lower()
                if hasattr(self, "check_bpm_btn"):
                    if ext in SUPPORTED_EXTENSIONS:
                        self.check_bpm_btn.pack(side="left")
                    else:
                        self.check_bpm_btn.pack_forget()
                self.complete_actions_frame.pack(fill="x", pady=(0, 8))

                # Auto-send fetched MP3/WAV straight to BPM Analyzer when enabled
                if (
                    self._active_job_kind == "download"
                    and self.mode_var.get() == "audio"
                    and self.auto_send_bpm_var.get()
                    and ext in (".mp3", ".wav")
                    and os.path.exists(filepath)
                ):
                    self._send_file_to_bpm(filepath)
            else:
                self.status_lbl.configure(text=summary)
                self.complete_actions_frame.pack_forget()
            self._active_job_kind = None
        self.after(0, _update)

    def _send_last_result_to_bpm(self):
        """Sends the last fetched or converted file directly to the BPM Analyzer tab."""
        if self._last_result_file and os.path.exists(self._last_result_file):
            self._send_file_to_bpm(self._last_result_file)
        else:
            messagebox.showwarning(
                self.i18n.t("dialog_file_not_found_title"),
                self.i18n.t("dialog_file_not_found_msg"),
            )

    def _send_file_to_bpm(self, filepath: str):
        """Switches to the BPM Analyzer tab and immediately analyzes the given file."""
        self._select_tab("bpm")
        self._enqueue_bpm_paths([filepath])

    def _open_sync_fingerprint_popup(self):
        """Opens a nine-or-null style Sync Fingerprint viewer for the selected BPM track."""
        res = self._bpm_results.get(self._selected_bpm_iid) if self._selected_bpm_iid else None
        if not res or res.error:
            return

        if hasattr(self, "_sync_win") and self._sync_win is not None and self._sync_win.winfo_exists():
            try:
                self._sync_win.destroy()
            except Exception:
                pass

        win = ctk.CTkToplevel(self)
        self._sync_win = win
        win.title(f"{self.i18n.t('sync_popup_title')} — {res.title}")
        win.geometry("680x605")
        win.minsize(680, 595)
        win.transient(self)
        win.lift()
        win.focus_force()
        win.bind("<Escape>", lambda _e: win.destroy())

        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=14)

        img_lbl = ctk.CTkLabel(
            body,
            text=self.i18n.t("sync_popup_loading"),
            width=640,
            height=460,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=("#F1E2CF", "#181612"),
            corner_radius=10,
        )
        img_lbl.pack(pady=(0, 8))

        hint_lbl = ctk.CTkLabel(
            body,
            text=self.i18n.t("sync_popup_hint"),
            font=ctk.CTkFont(size=11),
            text_color=("#775D4F", "#B9AB95"),
            wraplength=620,
            justify="center",
        )
        hint_lbl.pack(pady=(0, 10))

        close_btn = ctk.CTkButton(
            body,
            text=self.i18n.t("sync_popup_close"),
            width=110,
            height=32,
            corner_radius=8,
            command=win.destroy,
        )
        close_btn.pack()

        mult = self._bpm_multiplier
        dark_mode = ctk.get_appearance_mode() == "Dark"

        def _worker():
            try:
                pil_img, _bias, _conf, _beats = generate_sync_fingerprint_for_result(
                    res, multiplier=mult, dark_mode=dark_mode
                )
                def _show():
                    if not win.winfo_exists():
                        return
                    ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(640, 460))
                    win._sync_ctk_img = ctk_img  # keep reference alive
                    img_lbl.configure(image=ctk_img, text="")
                self.after(0, _show)
            except Exception as exc:
                err_msg = str(exc)
                def _err(msg=err_msg):
                    if win.winfo_exists():
                        img_lbl.configure(text=f"Error: {msg}")
                self.after(0, _err)

        threading.Thread(target=_worker, daemon=True).start()

    def _load_credits_text(self) -> str:
        """Builds the Credits & Licenses text from LICENSE and THIRD_PARTY_LICENSES.md."""
        parts = [
            "MultiStep — Rhythm Game Multitool",
            "Licensed under the MIT License.",
            "Created by the community, for the community. Maintained by Lisek. Source available at https://github.com/Lisek573/MultiStep/",
            "",
            "============================================================",
            "",
        ]
        tp_path = get_resource_path("THIRD_PARTY_LICENSES.md")
        if os.path.isfile(tp_path):
            try:
                with open(tp_path, "r", encoding="utf-8") as f:
                    parts.append(f.read().strip())
            except Exception:
                parts.append(self._fallback_licenses_text())
        else:
            parts.append(self._fallback_licenses_text())

        lic_path = get_resource_path("LICENSE")
        if os.path.isfile(lic_path):
            try:
                with open(lic_path, "r", encoding="utf-8") as f:
                    parts.extend(["", "============================================================", "", f.read().strip()])
            except Exception:
                pass
        return "\n".join(parts)

    @staticmethod
    def _fallback_licenses_text() -> str:
        return (
            "Third-Party Libraries & Tools:\n"
            "- yt-dlp (The Unlicense) — https://github.com/yt-dlp/yt-dlp\n"
            "- CustomTkinter (CC0-1.0) — https://github.com/TomSchimansky/CustomTkinter\n"
            "- tkinterdnd2 (MIT) — https://github.com/Eliav2/tkinterdnd2\n"
            "- Pillow (MIT-CMU) — https://github.com/python-pillow/Pillow\n"
            "- darkdetect (BSD-3-Clause) — https://github.com/albertosottile/darkdetect\n"
            "- NumPy (BSD-3-Clause) — https://github.com/numpy/numpy\n"
            "- PyInstaller (GPL-2.0+ with Bootloader Exception) — https://github.com/pyinstaller/pyinstaller\n"
            "- FFmpeg (GPL-3.0 external binary, not bundled) — https://ffmpeg.org/\n"
            "- +9ms or Null? / nine-or-null (MIT License, Copyright (c) 2023 Telperion) — https://github.com/telperion/nine-or-null"
        )

    def _open_credits_popup(self):
        """Opens a closable in-app popup showing MultiStep credits and open-source licenses."""
        if hasattr(self, "_credits_win") and self._credits_win is not None and self._credits_win.winfo_exists():
            self._credits_win.focus()
            return

        win = ctk.CTkToplevel(self)
        self._credits_win = win
        win.title(self.i18n.t("credits_title"))
        win.geometry("620x500")
        win.minsize(480, 380)
        win.transient(self)
        win.lift()
        win.focus_force()
        win.bind("<Escape>", lambda _e: win.destroy())

        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=14)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)

        hdr = ctk.CTkLabel(
            body,
            text=self.i18n.t("credits_title"),
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        box = ctk.CTkTextbox(
            body,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            wrap="word",
            corner_radius=10,
            border_width=1,
            border_color=("#DFCAB2", "#454034"),
            fg_color=("#FDFCF8", "#181612"),
        )
        box.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        box.insert("1.0", self._load_credits_text())
        box.configure(state="disabled")

        close_btn = ctk.CTkButton(
            body,
            text=self.i18n.t("credits_close"),
            width=110,
            height=34,
            corner_radius=8,
            command=win.destroy,
        )
        close_btn.grid(row=2, column=0)

    def _open_result_file(self):
        """Launches the created/downloaded file in the default player."""
        if self._last_result_file and os.path.exists(self._last_result_file):
            os.startfile(self._last_result_file)
        else:
            messagebox.showwarning(
                self.i18n.t("dialog_file_not_found_title"),
                self.i18n.t("dialog_file_not_found_msg")
            )

    def _open_result_folder(self):
        """Highlights the downloaded file in Windows Explorer."""
        if self._last_result_file and os.path.exists(self._last_result_file):
            subprocess.run(["explorer", "/select,", os.path.normpath(self._last_result_file)])
        else:
            self._open_current_directory()

    def _start_ytdlp_update(self):
        """Starts background check and update of yt-dlp binary."""
        if self._is_working:
            return

        self.update_engine_btn.configure(state="disabled", text=self.i18n.t("btn_stopping"))
        self.status_lbl.configure(text=self.i18n.t("updating_ytdlp"))
        self.progress_bar.set(0.1)

        def _on_progress(pct, msg):
            self.after(0, lambda: (self.progress_bar.set(pct / 100.0), self.status_lbl.configure(text=msg)))

        def _on_complete(success, info):
            def _done():
                self.update_engine_btn.configure(state="normal", text=self.i18n.t("btn_update_ytdlp"))
                if success:
                    self.current_ytdlp_ver = DependencyManager.get_current_ytdlp_version()
                    self.engine_lbl.configure(text=self.i18n.t("engine_status", ver=self.current_ytdlp_ver))
                    msg = self.i18n.t("ytdlp_updated", ver=info)
                    self.status_lbl.configure(text=msg)
                    self.progress_bar.set(1.0)
                    self._log_message(msg)
                else:
                    msg = self.i18n.t("ytdlp_failed", err=info)
                    self.status_lbl.configure(text=msg)
                    self._log_message(msg)
            self.after(0, _done)

        DependencyManager.update_ytdlp_async(on_progress=_on_progress, on_complete=_on_complete)

    def _start_ffmpeg_download(self):
        """Downloads portable FFmpeg into AppData bin."""
        if hasattr(self, "download_ffmpeg_btn"):
            self.download_ffmpeg_btn.configure(state="disabled")
        self.status_lbl.configure(text=self.i18n.t("downloading_ffmpeg"))
        self.progress_bar.set(0.1)

        def _on_progress(pct, msg):
            self.after(0, lambda: (self.progress_bar.set(pct / 100.0), self.status_lbl.configure(text=msg)))

        def _on_complete(success, info):
            def _done():
                if success:
                    msg = self.i18n.t("ffmpeg_installed")
                    self.status_lbl.configure(text=msg)
                    self.progress_bar.set(1.0)
                    self._log_message(f"{msg} ({info})")
                    if hasattr(self, "ffmpeg_banner"):
                        self.ffmpeg_banner.grid_forget()
                else:
                    msg = self.i18n.t("ffmpeg_failed", err=info)
                    self.status_lbl.configure(text=msg)
                    self._log_message(msg)
                    if hasattr(self, "download_ffmpeg_btn"):
                        self.download_ffmpeg_btn.configure(state="normal")
            self.after(0, _done)

        DependencyManager.download_ffmpeg_async(on_progress=_on_progress, on_complete=_on_complete)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
