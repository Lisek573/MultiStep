"""
Localization dictionary and manager for English, Polish, and Japanese.
"""

from typing import Dict, Any

MESSAGES: Dict[str, Dict[str, str]] = {
    "en": {
        "app_title": "MultiStep",
        "app_subtitle": "Fast yt-dlp downloading + ffmpeg video editor transcoding",
        "theme": "Theme:",
        "theme_dark": "Dark",
        "theme_light": "Light",
        "theme_system": "System",
        "language": "Language:",
        "tab_download": "Download from URL",
        "tab_convert": "Convert Local File",
        
        # Dependencies & Updates
        "btn_update_ytdlp": "🔄 Update Engine",
        "btn_download_ffmpeg": "⬇️ Auto-Download FFmpeg",
        "ffmpeg_missing_banner": "⚠️ FFmpeg not detected! Format merging and re-encoding require FFmpeg.",
        "updating_ytdlp": "Checking & downloading latest yt-dlp...",
        "ytdlp_updated": "yt-dlp updated successfully: {ver}",
        "ytdlp_failed": "Failed to update yt-dlp: {err}",
        "downloading_ffmpeg": "Downloading portable FFmpeg...",
        "ffmpeg_installed": "Portable FFmpeg installed successfully!",
        "ffmpeg_failed": "Failed to install FFmpeg: {err}",
        "engine_status": "Engine: yt-dlp {ver}",

        # Download Tab
        "url_label": "Video URL:",
        "url_placeholder": "Paste or drop YouTube, Vimeo, or video link here...",
        "btn_paste": "Paste",
        "btn_clear": "Clear",
        "download_type": "Download Type:",
        "type_video": "🎬 Video",
        "type_audio": "🎵 Audio Only",
        "quality_label_video": "Quality:",
        "quality_label_audio": "Audio Format:",
        "opt_best": "Best (Source)",
        "save_folder": "Save Folder:",
        "btn_browse": "Browse...",
        "btn_open_folder": "📁 Open",
        "options_label": "Options:",
        "chk_convert_editor": "Convert video for editing software (Premiere, DaVinci, Vegas)",
        "convert_hint": "Executes ffmpeg re-encode: -c:v libx264 -crf 23 -c:a aac -b:a 192k (creates _editable.mp4)",
        "btn_download": "⬇️  Download Media",
        "btn_cancel_download": "🛑 Cancel Download",
        "btn_stopping": "Stopping...",

        # Convert Tab
        "convert_mode_label": "Conversion:",
        "convert_mode_video": "🎬 Video → Editor MP4",
        "convert_mode_ogg_wav": "🎵 OGG → WAV",
        "convert_info": "Convert any existing video file on your computer to an editing-friendly MP4 format:\n(ffmpeg -i input -c:v libx264 -crf 23 -c:a aac -b:a 192k output_editable.mp4)",
        "convert_info_ogg_wav": "Quickly convert an OGG audio file to uncompressed WAV (16-bit PCM):\n(ffmpeg -i input.ogg -c:a pcm_s16le output.wav)",
        "source_video": "Source Video:",
        "source_audio_ogg": "Source OGG:",
        "convert_placeholder": "Select or drag & drop a video file here...",
        "convert_placeholder_ogg": "Select or drag & drop an .ogg file here...",
        "btn_choose_video": "Choose Video...",
        "btn_choose_ogg": "Choose OGG...",
        "drop_zone_prompt": "📂 Drag & Drop Video File Here (or click Browse)",
        "drop_zone_prompt_ogg": "📂 Drag & Drop .ogg File Here (or click Browse)",
        "output_target": "Output Target:",
        "target_desc_empty": "Will produce: <filename>_editable.mp4 in the same directory",
        "target_desc_empty_ogg": "Will produce: <filename>.wav in the same directory",
        "target_desc_filled": "Target: {path}",
        "btn_convert": "🎬  Convert Video for Editor",
        "btn_convert_ogg_wav": "🎵  Convert OGG to WAV",
        "btn_cancel_convert": "🛑 Cancel Conversion",
        "status_convert_starting_ogg": "Converting OGG to WAV...",
        "dialog_missing_file_msg": "Please select or drop a valid existing file.",

        # Status & Progress
        "status_ready": "Ready",
        "status_starting_dl": "Starting download...",
        "status_querying_meta": "Querying media metadata...",
        "status_downloading": "Downloading: {filename}",
        "status_dl_finished": "Download finished. Processing...",
        "status_encoding": "Re-encoding for editor (libx264 / AAC)...",
        "status_encoding_pct": "Encoding video: {pct:.1f}%",
        "status_convert_starting": "Converting video for editor...",
        "status_completed": "Completed successfully!",
        "status_cancelled": "Cancelled",
        "status_error": "Error occurred",
        "btn_open_file": "▶️ Open File",
        "btn_show_in_folder": "📁 Show in Folder",
        "btn_show_log": "▶ Show Detailed Log",
        "btn_hide_log": "▼ Hide Detailed Log",
        "btn_copy_log": "Copy Log",
        "log_copied": "📋 Log copied to clipboard.",

        # Dialogs
        "dialog_missing_url_title": "Missing URL",
        "dialog_missing_url_msg": "Please enter or drop a valid video URL.",
        "dialog_missing_file_title": "File Missing",
        "dialog_folder_not_found_title": "Folder Not Found",
        "dialog_folder_not_found_msg": "Directory does not exist: {path}",
        "dialog_file_not_found_title": "File Missing",
        "dialog_file_not_found_msg": "The output file could not be found."
    },
    "pl": {
        "app_title": "MultiStep",
        "app_subtitle": "Szybkie pobieranie przez yt-dlp + konwersja ffmpeg do montażu wideo",
        "theme": "Motyw:",
        "theme_dark": "Ciemny",
        "theme_light": "Jasny",
        "theme_system": "Systemowy",
        "language": "Język:",
        "tab_download": "Pobierz z linku URL",
        "tab_convert": "Konwertuj plik",

        # Dependencies & Updates
        "btn_update_ytdlp": "🔄 Zaktualizuj silnik",
        "btn_download_ffmpeg": "⬇️ Pobierz FFmpeg",
        "ffmpeg_missing_banner": "⚠️ Nie wykryto FFmpeg! Łączenie strumieni i konwersja wymagają FFmpeg.",
        "updating_ytdlp": "Sprawdzanie i pobieranie najnowszego yt-dlp...",
        "ytdlp_updated": "Pomyślnie zaktualizowano yt-dlp: {ver}",
        "ytdlp_failed": "Błąd aktualizacji yt-dlp: {err}",
        "downloading_ffmpeg": "Pobieranie przenośnego FFmpeg...",
        "ffmpeg_installed": "Pomyślnie zainstalowano przenośny FFmpeg!",
        "ffmpeg_failed": "Błąd instalacji FFmpeg: {err}",
        "engine_status": "Silnik: yt-dlp {ver}",

        # Download Tab
        "url_label": "Link URL:",
        "url_placeholder": "Wklej lub upuść link YouTube, Vimeo lub inny link wideo...",
        "btn_paste": "Wklej",
        "btn_clear": "Wyczyść",
        "download_type": "Typ pobierania:",
        "type_video": "🎬 Wideo",
        "type_audio": "🎵 Tylko dźwięk",
        "quality_label_video": "Jakość wideo:",
        "quality_label_audio": "Format audio:",
        "opt_best": "Najlepsza (źródłowa)",
        "save_folder": "Folder zapisu:",
        "btn_browse": "Przeglądaj...",
        "btn_open_folder": "📁 Otwórz",
        "options_label": "Opcje:",
        "chk_convert_editor": "Konwertuj wideo do programów montażowych (Premiere, DaVinci, Vegas)",
        "convert_hint": "Uruchamia ffmpeg: -c:v libx264 -crf 23 -c:a aac -b:a 192k (tworzy _editable.mp4)",
        "btn_download": "⬇️  Pobierz multimedia",
        "btn_cancel_download": "🛑 Anuluj pobieranie",
        "btn_stopping": "Zatrzymywanie...",

        # Convert Tab
        "convert_mode_label": "Konwersja:",
        "convert_mode_video": "🎬 Wideo → MP4 do montażu",
        "convert_mode_ogg_wav": "🎵 OGG → WAV",
        "convert_info": "Konwertuj dowolny plik wideo z dysku do formatu MP4 zgodnego z programami montażowymi:\n(ffmpeg -i wejście -c:v libx264 -crf 23 -c:a aac -b:a 192k wyjście_editable.mp4)",
        "convert_info_ogg_wav": "Szybko przekonwertuj plik audio OGG na nieskompresowany WAV (16-bit PCM):\n(ffmpeg -i wejście.ogg -c:a pcm_s16le wyjście.wav)",
        "source_video": "Plik źródłowy:",
        "source_audio_ogg": "Plik OGG:",
        "convert_placeholder": "Wybierz lub upuść plik wideo tutaj...",
        "convert_placeholder_ogg": "Wybierz lub upuść plik .ogg tutaj...",
        "btn_choose_video": "Wybierz plik...",
        "btn_choose_ogg": "Wybierz OGG...",
        "drop_zone_prompt": "📂 Przeciągnij i upuść plik wideo tutaj (lub kliknij Wybierz)",
        "drop_zone_prompt_ogg": "📂 Przeciągnij i upuść plik .ogg tutaj (lub kliknij Wybierz)",
        "output_target": "Plik wyjściowy:",
        "target_desc_empty": "Utworzy: <nazwa_pliku>_editable.mp4 w tym samym folderze",
        "target_desc_empty_ogg": "Utworzy: <nazwa_pliku>.wav w tym samym folderze",
        "target_desc_filled": "Cel: {path}",
        "btn_convert": "🎬  Konwertuj wideo do montażu",
        "btn_convert_ogg_wav": "🎵  Konwertuj OGG na WAV",
        "btn_cancel_convert": "🛑 Anuluj konwersję",
        "status_convert_starting_ogg": "Konwertowanie OGG na WAV...",
        "dialog_missing_file_msg": "Wybierz lub upuść istniejący plik.",

        # Status & Progress
        "status_ready": "Gotowy",
        "status_starting_dl": "Rozpoczynanie pobierania...",
        "status_querying_meta": "Pobieranie metadanych...",
        "status_downloading": "Pobieranie: {filename}",
        "status_dl_finished": "Pobieranie zakończone. Przetwarzanie...",
        "status_encoding": "Transkodowanie do montażu (libx264 / AAC)...",
        "status_encoding_pct": "Kodowanie wideo: {pct:.1f}%",
        "status_convert_starting": "Konwertowanie wideo do montażu...",
        "status_completed": "Zakończono pomyślnie!",
        "status_cancelled": "Anulowano",
        "status_error": "Wystąpił błąd",
        "btn_open_file": "▶️ Otwórz plik",
        "btn_show_in_folder": "📁 Pokaż w folderze",
        "btn_show_log": "▶ Pokaż szczegółowy dziennik",
        "btn_hide_log": "▼ Ukryj dziennik",
        "btn_copy_log": "Kopiuj dziennik",
        "log_copied": "📋 Skopiowano dziennik do schowka.",

        # Dialogs
        "dialog_missing_url_title": "Brak adresu URL",
        "dialog_missing_url_msg": "Wprowadź lub upuść poprawny link wideo.",
        "dialog_missing_file_title": "Brak pliku",
        "dialog_folder_not_found_title": "Nie znaleziono folderu",
        "dialog_folder_not_found_msg": "Folder nie istnieje: {path}",
        "dialog_file_not_found_title": "Brak pliku",
        "dialog_file_not_found_msg": "Nie można odnaleźć pliku wynikowego."
    },
    "ja": {
        "app_title": "MultiStep",
        "app_subtitle": "yt-dlpによる高速ダウンロード ＋ ffmpeg動画編集向け再エンコード",
        "theme": "テーマ:",
        "theme_dark": "ダーク",
        "theme_light": "ライト",
        "theme_system": "システム連動",
        "language": "言語:",
        "tab_download": "URLからダウンロード",
        "tab_convert": "ローカルファイルを変換",

        # Dependencies & Updates
        "btn_update_ytdlp": "🔄 エンジンを更新",
        "btn_download_ffmpeg": "⬇️ FFmpegを自動取得",
        "ffmpeg_missing_banner": "⚠️ FFmpegが検出されません。形式結合や再エンコードにはFFmpegが必要です。",
        "updating_ytdlp": "最新のyt-dlpを確認・取得しています...",
        "ytdlp_updated": "yt-dlpをバージョン {ver} に更新しました",
        "ytdlp_failed": "yt-dlpの更新に失敗しました: {err}",
        "downloading_ffmpeg": "ポータブル版FFmpegをダウンロード中...",
        "ffmpeg_installed": "ポータブル版FFmpegが正常にインストールされました！",
        "ffmpeg_failed": "FFmpegのインストールに失敗しました: {err}",
        "engine_status": "エンジン: yt-dlp {ver}",

        # Download Tab
        "url_label": "動画URL:",
        "url_placeholder": "YouTube、Vimeo等の動画リンクを貼り付け、またはドロップ...",
        "btn_paste": "貼り付け",
        "btn_clear": "クリア",
        "download_type": "形式:",
        "type_video": "🎬 動画",
        "type_audio": "🎵 音声のみ",
        "quality_label_video": "画質:",
        "quality_label_audio": "音声形式:",
        "opt_best": "最高画質 (ソース)",
        "save_folder": "保存先:",
        "btn_browse": "参照...",
        "btn_open_folder": "📁 開く",
        "options_label": "オプション:",
        "chk_convert_editor": "動画編集ソフト向けに変換する (Premiere, DaVinci, Vegas)",
        "convert_hint": "ffmpegで再エンコード: -c:v libx264 -crf 23 -c:a aac -b:a 192k (_editable.mp4を作成)",
        "btn_download": "⬇️  ダウンロード開始",
        "btn_cancel_download": "🛑 中止する",
        "btn_stopping": "停止中...",

        # Convert Tab
        "convert_mode_label": "変換モード:",
        "convert_mode_video": "🎬 動画 → 編集用MP4",
        "convert_mode_ogg_wav": "🎵 OGG → WAV",
        "convert_info": "パソコン内の動画ファイルを動画編集に適したMP4形式に変換します:\n(ffmpeg -i input -c:v libx264 -crf 23 -c:a aac -b:a 192k output_editable.mp4)",
        "convert_info_ogg_wav": "OGG音声ファイルを無圧縮WAV形式(16-bit PCM)に素早く変換します:\n(ffmpeg -i input.ogg -c:a pcm_s16le output.wav)",
        "source_video": "変換元の動画:",
        "source_audio_ogg": "変換元のOGG:",
        "convert_placeholder": "動画ファイルを選択するか、ここにドラッグ＆ドロップ...",
        "convert_placeholder_ogg": ".oggファイルを選択するか、ここにドラッグ＆ドロップ...",
        "btn_choose_video": "動画を選択...",
        "btn_choose_ogg": "OGGを選択...",
        "drop_zone_prompt": "📂 ここに動画ファイルをドラッグ＆ドロップ (または「動画を選択」)",
        "drop_zone_prompt_ogg": "📂 ここに.oggファイルをドラッグ＆ドロップ (または「OGGを選択」)",
        "output_target": "出力先:",
        "target_desc_empty": "同じフォルダに <ファイル名>_editable.mp4 を生成します",
        "target_desc_empty_ogg": "同じフォルダに <ファイル名>.wav を生成します",
        "target_desc_filled": "出力先: {path}",
        "btn_convert": "🎬  編集向け動画に変換",
        "btn_convert_ogg_wav": "🎵  OGGをWAVに変換",
        "btn_cancel_convert": "🛑 変換を中止",
        "status_convert_starting_ogg": "OGGをWAVに変換しています...",
        "dialog_missing_file_msg": "存在するファイルを選択またはドロップしてください。",

        # Status & Progress
        "status_ready": "待機中",
        "status_starting_dl": "ダウンロードを開始しています...",
        "status_querying_meta": "メタデータを取得しています...",
        "status_downloading": "ダウンロード中: {filename}",
        "status_dl_finished": "ダウンロード完了。処理中...",
        "status_encoding": "編集向け動画に再エンコード中 (libx264 / AAC)...",
        "status_encoding_pct": "エンコード中: {pct:.1f}%",
        "status_convert_starting": "動画変換を開始しています...",
        "status_completed": "正常に完了しました！",
        "status_cancelled": "キャンセルされました",
        "status_error": "エラーが発生しました",
        "btn_open_file": "▶️ ファイルを開く",
        "btn_show_in_folder": "📁 フォルダを表示",
        "btn_show_log": "▶ 詳細ログを表示",
        "btn_hide_log": "▼ ログを非表示",
        "btn_copy_log": "ログをコピー",
        "log_copied": "📋 ログをクリップボードにコピーしました。",

        # Dialogs
        "dialog_missing_url_title": "URL未入力",
        "dialog_missing_url_msg": "有効な動画URLを入力またはドロップしてください。",
        "dialog_missing_file_title": "ファイル未選択",
        "dialog_folder_not_found_title": "フォルダが見つかりません",
        "dialog_folder_not_found_msg": "フォルダが存在しません: {path}",
        "dialog_file_not_found_title": "ファイルが見つかりません",
        "dialog_file_not_found_msg": "出力ファイルが見つかりませんでした。"
    }
}


class I18n:
    """Internationalization helper."""

    SUPPORTED_LANGUAGES = {
        "en": "English",
        "pl": "Polski",
        "ja": "日本語"
    }

    def __init__(self, current_lang: str = "en"):
        self.current_lang = current_lang if current_lang in MESSAGES else "en"

    def set_language(self, lang_code: str) -> None:
        if lang_code in MESSAGES:
            self.current_lang = lang_code

    def t(self, key: str, **kwargs) -> str:
        """Translates a key with optional string format arguments."""
        lang_dict = MESSAGES.get(self.current_lang, MESSAGES["en"])
        val = lang_dict.get(key, MESSAGES["en"].get(key, key))
        if kwargs:
            try:
                return val.format(**kwargs)
            except Exception:
                return val
        return val
