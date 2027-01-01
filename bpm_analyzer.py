"""
BPM, Multi-BPM Change, 1st Beat, and Offset Analyzer for MultiStep.
Decodes mp3, mp4, ogg, wav, flac (and other FFmpeg-supported formats) via FFmpeg
and runs NumPy-based multi-band spectral flux + sliding-window tempo tracking.
"""

import json
import math
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np

from dependency_manager import DependencyManager

SUPPORTED_EXTENSIONS = (".mp3", ".mp4", ".ogg", ".wav", ".flac")
SAMPLE_RATE = 22050
FFT_SIZE = 1024
HOP_SIZE = 256
FPS = SAMPLE_RATE / HOP_SIZE  # 86.1328125 frames/sec


def beat_to_measure_beat(beat: float) -> Tuple[int, float]:
    """Converts a 0-based beat index to (measure, beat_in_measure), 4 beats per measure."""
    b = max(0.0, beat)
    measure = int((b + 1e-9) // 4.0)
    beat_in_measure = max(0.0, b - measure * 4.0)
    if beat_in_measure >= 4.0 - 1e-7:
        measure += 1
        beat_in_measure = 0.0
    return measure, beat_in_measure


def format_bpm_value(bpm: float) -> str:
    """Formats a BPM with 2 to 4 decimal places (clean .00/.50 or up to 4 decimals when non-zero)."""
    s = f"{bpm:.4f}".rstrip("0")
    if s.endswith("."):
        return f"{bpm:.2f}"
    dec_part = s.split(".")[1]
    if len(dec_part) < 2:
        return f"{bpm:.2f}"
    return s


@dataclass
class BpmSegment:
    """A contiguous section of a track with a steady tempo."""
    start_sec: float
    end_sec: float
    bpm: float
    confidence: float = 1.0


@dataclass
class TrackBpmResult:
    """Complete BPM and beat-offset analysis result for one media file."""
    filepath: str
    title: str
    artist: str
    duration_sec: float
    primary_bpm: float
    min_bpm: float
    max_bpm: float
    first_beat_sec: float
    suggested_offset_sec: float  # StepMania convention: -first_beat_sec
    segments: List[BpmSegment] = field(default_factory=list)
    sync_bias_ms: Optional[float] = None
    sync_confidence: float = 0.0
    error: Optional[str] = None

    @property
    def is_multi_bpm(self) -> bool:
        return len(self.segments) > 1

    def format_bpm_display(self) -> str:
        if self.error:
            return "Error"
        if self.is_multi_bpm and abs(self.max_bpm - self.min_bpm) >= 1.0:
            return f"{format_bpm_value(self.primary_bpm)} ({self.min_bpm:.1f}–{self.max_bpm:.1f})"
        return format_bpm_value(self.primary_bpm)

    def compute_segment_beats(
        self,
        multiplier: float = 1.0,
    ) -> List[Tuple[BpmSegment, float, int, float]]:
        """
        Computes (segment, total_beat, measure, beat_in_measure) for each BPM segment,
        with beat 0.000000 anchored to first_beat_sec and rounded to nearest 1/16 snap (0.25 beat).
        """
        if not self.segments:
            return []
        result: List[Tuple[BpmSegment, float, int, float]] = []
        current_beat = 0.0
        for idx, seg in enumerate(self.segments):
            if idx == 0:
                beat_pos = 0.0
            else:
                prev = self.segments[idx - 1]
                prev_start = max(prev.start_sec, self.first_beat_sec) if idx == 1 else prev.start_sec
                dur = max(0.0, seg.start_sec - prev_start)
                raw_beat = current_beat + (dur * (prev.bpm * multiplier)) / 60.0
                beat_pos = round(max(0.0, raw_beat) * 4.0) / 4.0
                current_beat = beat_pos
            measure, beat_in_m = beat_to_measure_beat(beat_pos)
            result.append((seg, beat_pos, measure, beat_in_m))
        return result

    def format_sm_bpms(self, multiplier: float = 1.0) -> str:
        """
        Formats segments as StepMania #BPMS block with 6 decimal places and one entry per line:
        #BPMS:0.000000=135.000000,
        68.000000=93.000000;
        """
        seg_beats = self.compute_segment_beats(multiplier=multiplier)
        if not seg_beats:
            return f"#BPMS:0.000000={self.primary_bpm * multiplier:.6f};"
        entries = [f"{beat_pos:.6f}={seg.bpm * multiplier:.6f}" for seg, beat_pos, _, _ in seg_beats]
        return "#BPMS:" + ",\n".join(entries) + ";"

    def format_summary_text(
        self,
        multiplier: float = 1.0,
        scale_label: str = "",
    ) -> str:
        """Human-readable copyable summary including Measures, Beats, and StepMania #BPMS."""
        lines = [
            f"Title: {self.title}",
        ]
        if self.artist:
            lines.append(f"Artist: {self.artist}")
        bpm_label = f"Primary BPM ({scale_label})" if scale_label and multiplier != 1.0 else "Primary BPM"
        lines.extend([
            f"{bpm_label}: {self.primary_bpm * multiplier:.2f}",
            f"1st Beat: {self.first_beat_sec:.3f} s ({self.first_beat_sec * 1000.0:.1f} ms)",
            f"Suggested Offset (#OFFSET): {self.suggested_offset_sec:.3f}",
        ])
        seg_beats = self.compute_segment_beats(multiplier=multiplier)
        if self.is_multi_bpm:
            lines.append(
                f"BPM Range: {self.min_bpm * multiplier:.2f} – {self.max_bpm * multiplier:.2f} ({len(self.segments)} segments)"
            )
            lines.append("BPM Timeline:")
            for seg, beat_pos, measure, beat_in_m in seg_beats:
                lines.append(
                    f"  {_format_mmss(seg.start_sec)} – {_format_mmss(seg.end_sec)} | "
                    f"M{measure} B{beat_in_m:.3f} (Beat {beat_pos:.3f}) : {seg.bpm * multiplier:.2f} BPM"
                )
        lines.append(self.format_sm_bpms(multiplier=multiplier))
        return "\n".join(lines)


def _format_mmss(seconds: float) -> str:
    seconds = max(0.0, seconds)
    mins = int(seconds // 60)
    secs = seconds - mins * 60
    return f"{mins}:{secs:06.3f}"


def _subprocess_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def find_ffprobe(ffmpeg_path: Optional[str] = None) -> Optional[str]:
    """Finds ffprobe next to ffmpeg or on PATH."""
    if ffmpeg_path:
        candidate = os.path.join(os.path.dirname(ffmpeg_path), "ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("ffprobe")


def read_metadata(filepath: str, ffmpeg_path: Optional[str] = None) -> Tuple[str, str, float]:
    """Reads (title, artist, duration_sec) via ffprobe, with filename fallback."""
    fallback_title = os.path.splitext(os.path.basename(filepath))[0]
    artist = ""
    duration = 0.0

    ffprobe = find_ffprobe(ffmpeg_path)
    if not ffprobe:
        return fallback_title, artist, duration

    try:
        proc = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", filepath],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_subprocess_flags(),
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout:
            data = json.loads(proc.stdout)
            fmt = data.get("format", {})
            if fmt.get("duration"):
                try:
                    duration = float(fmt["duration"])
                except ValueError:
                    pass
            tags = fmt.get("tags", {}) or {}
            # Case-insensitive tag lookup
            lower_tags = {k.lower(): v for k, v in tags.items() if isinstance(v, str)}
            title = lower_tags.get("title", "").strip() or fallback_title
            artist = (
                lower_tags.get("artist", "").strip()
                or lower_tags.get("album_artist", "").strip()
                or ""
            )
            return title, artist, duration
    except Exception:
        pass

    return fallback_title, artist, duration


def decode_audio_mono(filepath: str, ffmpeg_path: str, cancel_event: Optional[threading.Event] = None) -> np.ndarray:
    """Decodes any FFmpeg-supported audio/video file to mono float32 PCM at SAMPLE_RATE."""
    cmd = [
        ffmpeg_path,
        "-v", "error",
        "-i", filepath,
        "-vn",
        "-ac", "1",
        "-ar", str(SAMPLE_RATE),
        "-f", "s16le",
        "-",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_subprocess_flags(),
    )
    chunks = []
    stderr_chunks: List[bytes] = []

    def _drain_stderr():
        if proc.stderr:
            while True:
                err_data = proc.stderr.read(4096)
                if not err_data:
                    break
                stderr_chunks.append(err_data)

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    assert proc.stdout is not None
    while True:
        if cancel_event and cancel_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
            stderr_thread.join(timeout=1)
            raise InterruptedError("Analysis cancelled")
        data = proc.stdout.read(65536)
        if not data:
            break
        chunks.append(data)

    proc.wait()
    stderr_thread.join(timeout=2)
    stderr_bytes = b"".join(stderr_chunks)
    if proc.returncode != 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg decode failed: {err_msg or f'exit code {proc.returncode}'}")

    raw = b"".join(chunks)
    if len(raw) < 2:
        raise RuntimeError("No audio stream found in file.")

    samples = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype="<i2").astype(np.float32)
    samples /= 32768.0
    return samples


def compute_onset_envelope(samples: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    Computes multi-band log-magnitude spectral flux onset envelope and frame RMS energy.
    Returns (onset_env, rms_env), both 1D float32 arrays at FPS rate.
    """
    n_samples = len(samples)
    if n_samples < FFT_SIZE + HOP_SIZE:
        return np.zeros(1, dtype=np.float32), np.zeros(1, dtype=np.float32)

    n_frames = 1 + (n_samples - FFT_SIZE) // HOP_SIZE
    stride = samples.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        samples,
        shape=(n_frames, FFT_SIZE),
        strides=(HOP_SIZE * stride, stride),
    )

    rms_env = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12).astype(np.float32)

    window = np.hanning(FFT_SIZE).astype(np.float32)
    # Process in chunks to keep memory usage small even for long mixes
    chunk_size = 4096
    mag_list = []
    for start in range(0, n_frames, chunk_size):
        end = min(start + chunk_size, n_frames)
        spec = np.fft.rfft(frames[start:end] * window, axis=1)
        mag_list.append(np.abs(spec).astype(np.float32))
    mag = np.vstack(mag_list)

    # Log-magnitude compression
    log_mag = np.log1p(10.0 * mag)

    # Half-wave rectified spectral flux
    diff = np.maximum(0.0, log_mag[1:] - log_mag[:-1])

    # Multi-band weighting: bass/kick (bins 1..20 ~21-430Hz), mid/snare (20..140 ~430-3000Hz), high (140..300)
    bass_flux = np.mean(diff[:, 1:20], axis=1)
    mid_flux = np.mean(diff[:, 20:140], axis=1)
    high_flux = np.mean(diff[:, 140:300], axis=1)
    flux = 0.50 * bass_flux + 0.35 * mid_flux + 0.15 * high_flux

    # Pad first frame to align length with rms_env
    flux = np.concatenate([np.zeros(1, dtype=np.float32), flux])

    # Local adaptive mean subtraction (window ~0.35s = 31 frames, clamped to flux length)
    k = min(31, len(flux))
    if k > 1:
        kernel = np.ones(k, dtype=np.float32) / k
        local_mean = np.convolve(flux, kernel, mode="same")
        onset = np.maximum(0.0, flux - 0.85 * local_mean)
    else:
        onset = np.maximum(0.0, flux)

    # Normalize
    p99 = float(np.percentile(onset, 99.5)) if len(onset) > 0 else 1.0
    if p99 > 1e-8:
        onset = np.clip(onset / p99, 0.0, 2.0)

    return onset.astype(np.float32), rms_env


def _window_tempo_scores(
    onset_slice: np.ndarray,
    bpm_grid: np.ndarray,
) -> np.ndarray:
    """
    Computes a tempo likelihood vector over bpm_grid for an onset slice
    using normalized autocorrelation + multi-harmonic comb scoring.
    """
    n = len(onset_slice)
    if n < 32 or float(np.sum(onset_slice)) < 1e-5:
        return np.zeros(len(bpm_grid), dtype=np.float32)

    x = onset_slice - np.mean(onset_slice)
    energy = float(np.dot(x, x))
    if energy < 1e-8:
        return np.zeros(len(bpm_grid), dtype=np.float32)

    # FFT-based autocorrelation
    n_fft = 1 << (2 * n - 1).bit_length()
    fx = np.fft.rfft(x, n=n_fft)
    acf = np.fft.irfft(fx * np.conj(fx), n=n_fft)[:n]
    # Normalize by overlap count so longer lags aren't overly penalized
    lags = np.arange(n, dtype=np.float32)
    denom = np.maximum(1.0, (n - lags))
    acf = acf / (denom * (energy / n))

    # Evaluate comb score at each candidate BPM: lags at 1x, 2x, 3x, 4x beat period
    # Also lightly include 0.5x (eighth-note subdivision) to support genuine fast tempos
    periods = (60.0 * FPS) / bpm_grid  # fractional frame lag per beat
    scores = np.zeros(len(bpm_grid), dtype=np.float32)

    def _interp_acf(p_arr: np.ndarray) -> np.ndarray:
        idx0 = np.floor(p_arr).astype(np.int32)
        frac = p_arr - idx0
        valid = (idx0 >= 1) & (idx0 + 1 < n)
        out = np.zeros_like(p_arr, dtype=np.float32)
        v_idx = idx0[valid]
        out[valid] = (1.0 - frac[valid]) * acf[v_idx] + frac[valid] * acf[v_idx + 1]
        return out

    s1 = _interp_acf(periods)
    s2 = _interp_acf(2.0 * periods)
    s3 = _interp_acf(3.0 * periods)
    s4 = _interp_acf(4.0 * periods)
    s_half = _interp_acf(0.5 * periods)

    scores = 0.40 * s1 + 0.30 * s2 + 0.15 * s3 + 0.10 * s4 + 0.05 * s_half

    # Gentle perceptual tempo prior: flat plateau from 85..240 BPM so fast rhythm-game
    # tracks (170-240 BPM) are not penalized against half-time, and only a very light
    # rolloff above 240 BPM so 250-320 BPM electronic tracks can still win cleanly.
    prior = np.ones_like(bpm_grid, dtype=np.float32)
    low_mask = bpm_grid < 85.0
    high_mask = bpm_grid > 240.0
    prior[low_mask] = 0.82 + 0.18 * np.exp(-0.5 * ((85.0 - bpm_grid[low_mask]) / 20.0) ** 2)
    prior[high_mask] = 0.90 + 0.10 * np.exp(-0.5 * ((bpm_grid[high_mask] - 240.0) / 80.0) ** 2)
    scores = np.maximum(0.0, scores) * prior

    # Normalize slice score so quiet/busy sections have comparable scale
    max_s = float(np.max(scores))
    if max_s > 1e-6:
        scores = scores / max_s
    return scores


HALF_INT_SNAP_TOLERANCE = 0.04  # Snaps .96..04 -> .00 and .46..54 -> .50 when audio grid agrees
HALF_INT_SNAP_MIN_SCORE_RATIO = 0.92


def snap_near_half_bpm(bpm: float, tolerance: float = HALF_INT_SNAP_TOLERANCE) -> float:
    """
    Snaps a BPM value to the nearest .00 or .50 when within `tolerance` BPM
    (e.g. .96..04 -> .00 and .46..54 -> .50), leaving other decimal tempos untouched.
    """
    snapped = round(bpm * 2.0) / 2.0
    if abs(bpm - snapped) <= tolerance:
        return round(snapped, 2)
    return round(bpm, 2)


def compute_fine_onset_envelope(samples: np.ndarray) -> Tuple[np.ndarray, float]:
    """
    Computes a high-resolution (~2 ms hop, ~501 FPS) band-limited spectral flux
    onset envelope for sub-0.02 BPM tempo refinement and sharp beat-grid locking.
    """
    hop_fine = 44   # ~1.995 ms at 22050 Hz
    fft_fine = 256  # ~11.6 ms window
    fps_fine = float(SAMPLE_RATE) / float(hop_fine)
    n_samples = len(samples)
    if n_samples < fft_fine + hop_fine:
        return np.zeros(1, dtype=np.float32), fps_fine

    n_frames = 1 + (n_samples - fft_fine) // hop_fine
    stride = samples.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        samples,
        shape=(n_frames, fft_fine),
        strides=(hop_fine * stride, stride),
    )
    window = np.hanning(fft_fine).astype(np.float32)

    # Chunked FFT to keep memory footprint tiny
    chunk_size = 8192
    flux_parts: List[np.ndarray] = []
    prev_log: Optional[np.ndarray] = None
    for start in range(0, n_frames, chunk_size):
        end = min(start + chunk_size, n_frames)
        mag = np.abs(np.fft.rfft(frames[start:end] * window, axis=1))[:, 1:70].astype(np.float32)
        log_mag = np.log1p(12.0 * mag)
        if prev_log is None:
            first_diff = np.zeros((1, log_mag.shape[1]), dtype=np.float32)
            inner_diff = np.maximum(0.0, log_mag[1:] - log_mag[:-1])
            diff = np.vstack([first_diff, inner_diff])
        else:
            join_diff = np.maximum(0.0, log_mag[0:1] - prev_log)
            inner_diff = np.maximum(0.0, log_mag[1:] - log_mag[:-1])
            diff = np.vstack([join_diff, inner_diff])
        prev_log = log_mag[-1:]
        # Emphasize kick/snare/body bins
        bass = np.mean(diff[:, 0:6], axis=1)
        mid = np.mean(diff[:, 6:36], axis=1)
        high = np.mean(diff[:, 36:], axis=1)
        flux_parts.append((0.50 * bass + 0.35 * mid + 0.15 * high).astype(np.float32))

    flux = np.concatenate(flux_parts)
    # Adaptive mean subtraction (~0.20s window = 101 frames)
    k = min(101, len(flux))
    if k > 1:
        kernel = np.ones(k, dtype=np.float32) / k
        local_mean = np.convolve(flux, kernel, mode="same")
        onset_fine = np.maximum(0.0, flux - 0.85 * local_mean)
    else:
        onset_fine = np.maximum(0.0, flux)

    p99 = float(np.percentile(onset_fine, 99.5)) if len(onset_fine) > 0 else 1.0
    if p99 > 1e-8:
        onset_fine = np.clip(onset_fine / p99, 0.0, 2.0)
    return onset_fine.astype(np.float32), fps_fine


def _phase_grid_score(
    onset_slice: np.ndarray,
    cand_bpm: float,
    n_bins: Optional[int] = None,
    fps: float = FPS,
) -> float:
    """Evaluates how sharply onsets lock to a steady beat grid at cand_bpm."""
    n = len(onset_slice)
    if n < 8 or cand_bpm <= 0:
        return 0.0
    period = (60.0 * fps) / cand_bpm
    if period < 2.0:
        return 0.0
    if n_bins is None:
        n_bins = max(16, min(256, int(round(period * 2.0))))
    t_frames = np.arange(n, dtype=np.float64)
    pos = ((t_frames % period) / period) * n_bins
    bin0 = np.floor(pos).astype(np.int32) % n_bins
    frac = pos - np.floor(pos)
    bin1 = (bin0 + 1) % n_bins
    hist = np.bincount(bin0, weights=onset_slice * (1.0 - frac), minlength=n_bins)
    hist += np.bincount(bin1, weights=onset_slice * frac, minlength=n_bins)
    smooth = 0.25 * np.roll(hist, -1) + 0.50 * hist + 0.25 * np.roll(hist, 1)
    mean_val = float(np.mean(smooth)) + 1e-9
    return float(np.max(smooth)) / mean_val


def _refine_segment_bpm(
    onset_slice: np.ndarray,
    approx_bpm: float,
    search_radius: float = 3.5,
    fps: float = FPS,
) -> Tuple[float, float]:
    """
    Refines BPM inside a steady segment using high-resolution comb / phase-locked
    beat-grid alignment. Returns (refined_bpm, confidence).
    """
    n = len(onset_slice)
    if n < int(1.2 * fps):
        return snap_near_half_bpm(approx_bpm), 0.5

    # Coarse-to-fine grid search around approx_bpm (supports up to 600 BPM)
    lo = max(55.0, approx_bpm - search_radius)
    hi = min(600.0, approx_bpm + search_radius)

    best_bpm = approx_bpm
    best_score = -1.0

    # Keep bin count fixed across the search so small tempo steps don't cause
    # discrete bin-count jumps in the phase histogram score.
    ref_period = (60.0 * fps) / max(55.0, min(600.0, approx_bpm))
    n_bins = max(16, min(256, int(round(ref_period * 2.0))))

    for cand in np.arange(lo, hi + 0.05, 0.1):
        sc = _phase_grid_score(onset_slice, float(cand), n_bins=n_bins, fps=fps)
        if sc > best_score:
            best_score = sc
            best_bpm = float(cand)

    # Step 2: 0.01 BPM fine refinement around best_bpm
    fine_lo = max(55.0, best_bpm - 0.30)
    fine_hi = min(600.0, best_bpm + 0.30)
    for cand in np.arange(fine_lo, fine_hi + 0.005, 0.01):
        sc = _phase_grid_score(onset_slice, float(cand), n_bins=n_bins, fps=fps)
        if sc > best_score:
            best_score = sc
            best_bpm = float(cand)

    # Step 3: 0.001 BPM refinement
    u_lo = max(55.0, best_bpm - 0.02)
    u_hi = min(600.0, best_bpm + 0.02)
    for cand in np.arange(u_lo, u_hi + 0.0005, 0.001):
        sc = _phase_grid_score(onset_slice, float(cand), n_bins=n_bins, fps=fps)
        if sc > best_score:
            best_score = sc
            best_bpm = float(cand)

    # Step 4: 0.0001 BPM micro-refinement (up to 4 decimal places for StepMania precision)
    m_lo = max(55.0, best_bpm - 0.002)
    m_hi = min(600.0, best_bpm + 0.002)
    for cand in np.arange(m_lo, m_hi + 0.00005, 0.0001):
        sc = _phase_grid_score(onset_slice, float(cand), n_bins=n_bins, fps=fps)
        if sc > best_score:
            best_score = sc
            best_bpm = float(cand)

    refined_bpm = round(best_bpm, 4)
    # Snap to clean .00 / .50 only when the exact grid matches very tightly (>= 97%)
    snapped_bpm = snap_near_half_bpm(refined_bpm, tolerance=0.06)
    if snapped_bpm != refined_bpm:
        snapped_score = _phase_grid_score(onset_slice, snapped_bpm, n_bins=n_bins, fps=fps)
        if snapped_score >= best_score * 0.97:
            refined_bpm = snapped_bpm
            best_score = max(best_score, snapped_score)

    # Confidence normalized roughly to [0, 1]
    confidence = min(1.0, max(0.0, (best_score - 1.2) / 3.0))
    return refined_bpm, confidence


def _refine_boundary(
    onset: np.ndarray,
    left_start: float,
    coarse_split: float,
    right_end: float,
    bpm_left: float,
    bpm_right: float,
) -> float:
    """
    Snaps a segment transition boundary to the exact time (0.05s step) where
    bpm_left stops locking and bpm_right starts locking.
    """
    n_frames = len(onset)
    min_split = max(left_start + 1.2, coarse_split - 2.0)
    max_split = min(right_end - 1.2, coarse_split + 2.0)
    if max_split <= min_split:
        return coarse_split

    # Evaluate over a local neighborhood around the boundary (up to 6s each side)
    ctx_l = max(left_start, coarse_split - 6.0)
    ctx_r = min(right_end, coarse_split + 6.0)
    i_l = max(0, int(round(ctx_l * FPS)))
    i_r = min(n_frames, int(round(ctx_r * FPS)))

    best_t = coarse_split
    best_obj = -1e9
    for cand_t in np.arange(min_split, max_split + 0.025, 0.05):
        i_mid = int(round(float(cand_t) * FPS))
        sl_l = onset[i_l:i_mid]
        sl_r = onset[i_mid:i_r]
        if len(sl_l) < 20 or len(sl_r) < 20:
            continue
        sc_l = _phase_grid_score(sl_l, bpm_left)
        sc_r = _phase_grid_score(sl_r, bpm_right)
        # Weight by slice lengths so neither side collapses to a tiny lucky spike
        obj = (sc_l * len(sl_l) + sc_r * len(sl_r)) / float(len(sl_l) + len(sl_r))
        if obj > best_obj:
            best_obj = obj
            best_t = float(cand_t)

    return round(best_t, 3)


def _track_accelerando_stretch(
    onset: np.ndarray,
    start_sec: float,
    end_sec: float,
    base_bpm: float,
    base_conf: float,
) -> Optional[List[BpmSegment]]:
    """
    Tracks a continuous tempo ramp (e.g. deltaMAX-style accelerando) inside a
    low-confidence stretch using short sliding windows up to 580 BPM.
    Returns finer sub-segments only if they fit significantly better than a flat tempo.
    """
    dur = end_sec - start_sec
    if dur < 6.0 or base_conf >= 0.45:
        return None

    n_frames = len(onset)
    i0 = max(0, int(round(start_sec * FPS)))
    i1 = min(n_frames, int(round(end_sec * FPS)))
    sl = onset[i0:i1]
    if len(sl) < int(5.0 * FPS):
        return None

    # Wide BPM grid up to 580 BPM for rapid electronic ramps
    ramp_grid = np.arange(80.0, 581.0, 1.0, dtype=np.float32)
    win_frames = int(round(2.0 * FPS))
    step_frames = max(1, int(round(0.5 * FPS)))

    centers: List[float] = []
    local_bpms: List[float] = []
    pos = 0
    while pos + win_frames <= len(sl):
        sub = sl[pos : pos + win_frames]
        scores = _window_tempo_scores(sub, ramp_grid)
        best_idx = int(np.argmax(scores))
        centers.append(start_sec + (pos + win_frames * 0.5) / FPS)
        local_bpms.append(float(ramp_grid[best_idx]))
        pos += step_frames

    if len(local_bpms) < 6:
        return None

    # Smooth octave jumps: prefer continuity with previous window (or 2x/0.5x aligned)
    arr = np.array(local_bpms, dtype=np.float64)
    for k in range(1, len(arr)):
        prev_b = arr[k - 1]
        cur_b = arr[k]
        # Check if 2x or 0.5x is much closer to prev_b (continuity across 240+ BPM)
        candidates = [cur_b]
        if cur_b * 2.0 <= 585.0:
            candidates.append(cur_b * 2.0)
        if cur_b * 0.5 >= 75.0:
            candidates.append(cur_b * 0.5)
        arr[k] = min(candidates, key=lambda c: abs(c - prev_b))

    # 3-point median smooth
    med = arr.copy()
    for k in range(1, len(arr) - 1):
        med[k] = float(np.median(arr[k - 1 : k + 2]))

    bpm_span = float(np.max(med) - np.min(med))
    if bpm_span < 14.0:
        return None

    # Split into sub-segments whenever smoothed BPM shifts by >= 6 BPM (or >= 5%)
    sub_raw: List[Tuple[float, float, float]] = []
    seg_k = 0
    for k in range(1, len(med)):
        ref_b = float(med[seg_k])
        if abs(float(med[k]) - ref_b) >= max(6.0, 0.05 * ref_b):
            s_t = start_sec if seg_k == 0 else 0.5 * (centers[seg_k - 1] + centers[seg_k])
            e_t = 0.5 * (centers[k - 1] + centers[k])
            if e_t - s_t >= 1.5:
                sub_raw.append((s_t, e_t, float(np.median(med[seg_k:k]))))
                seg_k = k
    s_t = start_sec if seg_k == 0 else 0.5 * (centers[seg_k - 1] + centers[seg_k])
    sub_raw.append((s_t, end_sec, float(np.median(med[seg_k:]))))

    if len(sub_raw) < 2:
        return None

    # Refine each sub-segment and verify average confidence improves meaningfully
    out_segs: List[BpmSegment] = []
    weighted_conf = 0.0
    total_d = 0.0
    for s_t, e_t, approx_b in sub_raw:
        si0 = max(0, int(round(s_t * FPS)))
        si1 = min(n_frames, int(round(e_t * FPS)))
        exact_b, conf = _refine_segment_bpm(onset[si0:si1], approx_b, search_radius=4.0)
        d = max(0.1, e_t - s_t)
        weighted_conf += conf * d
        total_d += d
        out_segs.append(BpmSegment(start_sec=round(s_t, 3), end_sec=round(e_t, 3), bpm=exact_b, confidence=conf))

    avg_conf = weighted_conf / max(0.1, total_d)
    if avg_conf <= base_conf + 0.08:
        return None
    return out_segs


def detect_bpm_segments(
    onset: np.ndarray,
    rms_env: np.ndarray,
    duration_sec: float,
    onset_fine: Optional[np.ndarray] = None,
    fps_fine: float = FPS,
) -> List[BpmSegment]:
    """
    Detects steady BPM, discrete multi-BPM changes, or continuous accelerando ramps.
    First checks if a single constant BPM locks cleanly across the entire song so
    simple single-BPM tracks are never over-split by intros, fills, or breakdowns.
    """
    n_frames = len(onset)
    if n_frames < int(2.0 * FPS):
        return [BpmSegment(0.0, duration_sec, 120.0, 0.0)]

    ref_onset = onset_fine if onset_fine is not None and len(onset_fine) > 0 else onset
    ref_fps = fps_fine if onset_fine is not None and len(onset_fine) > 0 else FPS

    # Candidate BPM grid: 60 to 320 BPM at 0.5 BPM resolution (521 states)
    bpm_grid = np.arange(60.0, 320.5, 0.5, dtype=np.float32)
    n_states = len(bpm_grid)

    win_sec = 4.5
    step_sec = 0.25
    win_frames = int(round(win_sec * FPS))
    step_frames = max(1, int(round(step_sec * FPS)))

    centers: List[float] = []
    score_matrix: List[np.ndarray] = []
    active_mask: List[bool] = []
    active_rms = float(np.percentile(rms_env, 90)) if len(rms_env) > 0 else 0.0

    if n_frames <= win_frames:
        centers.append(duration_sec * 0.5)
        score_matrix.append(_window_tempo_scores(onset, bpm_grid))
        active_mask.append(True)
    else:
        pos = 0
        while pos + win_frames <= n_frames:
            sl = onset[pos : pos + win_frames]
            centers.append((pos + win_frames * 0.5) / FPS)
            score_matrix.append(_window_tempo_scores(sl, bpm_grid))
            w_rms = float(np.mean(rms_env[pos : pos + win_frames])) if len(rms_env) > 0 else 1.0
            active_mask.append(w_rms >= 0.12 * active_rms)
            pos += step_frames
        if pos < n_frames - step_frames:
            sl = onset[max(0, n_frames - win_frames) : n_frames]
            centers.append((n_frames - len(sl) * 0.5) / FPS)
            score_matrix.append(_window_tempo_scores(sl, bpm_grid))
            w_rms = float(np.mean(rms_env[max(0, n_frames - win_frames) : n_frames])) if len(rms_env) > 0 else 1.0
            active_mask.append(w_rms >= 0.12 * active_rms)

    obs = np.vstack(score_matrix)  # shape: (T, n_states)
    n_steps = obs.shape[0]

    # --- Global Single-BPM Stability Check ---
    # If one steady BPM (or its 2x/0.5x octave) scores strongly across >=82% of active windows
    # AND locks tightly to the whole track's fine onset grid, return 1 clean segment!
    act_indices = [i for i, a in enumerate(active_mask) if a]
    if len(act_indices) >= 4:
        mean_scores = np.mean(obs[act_indices], axis=0)
        global_idx = int(np.argmax(mean_scores))
        global_approx = float(bpm_grid[global_idx])
        # Check how many active windows have high score near global_approx (or 2x / 0.5x)
        agree_count = 0
        for i in act_indices:
            win_sc = obs[i]
            matched = False
            for mult in (1.0, 0.5, 2.0):
                cand = global_approx * mult
                if 60.0 <= cand <= 320.0:
                    lo_i = max(0, int(round((cand - 1.5 - 60.0) * 2.0)))
                    hi_i = min(n_states - 1, int(round((cand + 1.5 - 60.0) * 2.0)))
                    if float(np.max(win_sc[lo_i : hi_i + 1])) >= 0.72:
                        matched = True
                        break
            if matched:
                agree_count += 1
        agree_ratio = agree_count / float(len(act_indices))
        if agree_ratio >= 0.82:
            exact_bpm, conf = _refine_segment_bpm(ref_onset, global_approx, search_radius=3.0, fps=ref_fps)
            if conf >= 0.55:
                return [BpmSegment(start_sec=0.0, end_sec=round(duration_sec, 3), bpm=exact_bpm, confidence=conf)]

    # Viterbi decoding with change-point penalty tuned for 0.25s steps (4 steps/sec)
    change_penalty = 7.0
    small_drift_penalty = 0.25

    dp = np.zeros((n_steps, n_states), dtype=np.float32)
    backptr = np.zeros((n_steps, n_states), dtype=np.int32)
    dp[0] = obs[0]

    for t in range(1, n_steps):
        prev = dp[t - 1]
        best_global_idx = int(np.argmax(prev))
        best_global_val = prev[best_global_idx] - change_penalty

        cur_best = np.full(n_states, best_global_val, dtype=np.float32)
        cur_ptr = np.full(n_states, best_global_idx, dtype=np.int32)

        stay_mask = prev > cur_best
        cur_best[stay_mask] = prev[stay_mask]
        cur_ptr[stay_mask] = np.arange(n_states)[stay_mask]

        for delta in (-2, -1, 1, 2):
            shifted = np.full(n_states, -1e9, dtype=np.float32)
            src_idx = np.arange(n_states) - delta
            valid = (src_idx >= 0) & (src_idx < n_states)
            shifted[valid] = prev[src_idx[valid]] - small_drift_penalty * abs(delta)
            better = shifted > cur_best
            cur_best[better] = shifted[better]
            cur_ptr[better] = src_idx[better]

        dp[t] = cur_best + obs[t]
        backptr[t] = cur_ptr

    path_idx = np.zeros(n_steps, dtype=np.int32)
    path_idx[-1] = int(np.argmax(dp[-1]))
    for t in range(n_steps - 2, -1, -1):
        path_idx[t] = backptr[t + 1, path_idx[t + 1]]

    path_bpm = bpm_grid[path_idx]

    # Convert path into raw segments
    raw_segments: List[Tuple[float, float, float]] = []
    seg_start_t = 0
    for t in range(1, n_steps):
        if abs(float(path_bpm[t]) - float(path_bpm[seg_start_t])) > 1.5:
            start_sec = 0.0 if seg_start_t == 0 else 0.5 * (centers[seg_start_t - 1] + centers[seg_start_t])
            end_sec = 0.5 * (centers[t - 1] + centers[t])
            med_bpm = float(np.median(path_bpm[seg_start_t:t]))
            raw_segments.append((start_sec, end_sec, med_bpm))
            seg_start_t = t
    start_sec = 0.0 if seg_start_t == 0 else 0.5 * (centers[seg_start_t - 1] + centers[seg_start_t])
    med_bpm = float(np.median(path_bpm[seg_start_t:]))
    raw_segments.append((start_sec, duration_sec, med_bpm))

    # Filter out short blip segments (< 3.0s) by absorbing into neighbor
    cleaned: List[Tuple[float, float, float]] = []
    for seg in raw_segments:
        if (seg[1] - seg[0]) < 3.0 and len(raw_segments) > 1:
            if cleaned:
                prev_s, _, prev_b = cleaned[-1]
                cleaned[-1] = (prev_s, seg[1], prev_b)
            else:
                cleaned.append(seg)
        else:
            cleaned.append(seg)

    if len(cleaned) > 1 and (cleaned[0][1] - cleaned[0][0]) < 3.0:
        cleaned[1] = (0.0, cleaned[1][1], cleaned[1][2])
        cleaned.pop(0)

    # Snap segment boundaries to exact onset-grid transition points
    if len(cleaned) > 1:
        for i in range(len(cleaned) - 1):
            l_s, l_e, l_b = cleaned[i]
            _, r_e, r_b = cleaned[i + 1]
            snapped = _refine_boundary(onset, l_s, l_e, r_e, l_b, r_b)
            cleaned[i] = (l_s, snapped, l_b)
            cleaned[i + 1] = (snapped, r_e, r_b)

        # Absorb any segment that shrank below 2.0s after boundary snapping
        post_clean: List[Tuple[float, float, float]] = []
        for seg in cleaned:
            if (seg[1] - seg[0]) < 2.0 and len(cleaned) > 1:
                if post_clean:
                    prev_s, _, prev_b = post_clean[-1]
                    post_clean[-1] = (prev_s, seg[1], prev_b)
                else:
                    post_clean.append(seg)
            else:
                post_clean.append(seg)
        if len(post_clean) > 1 and (post_clean[0][1] - post_clean[0][0]) < 2.0:
            post_clean[1] = (0.0, post_clean[1][1], post_clean[1][2])
            post_clean.pop(0)
        cleaned = post_clean

    # Absorb silent trailing tail into the previous segment so silence doesn't create bogus BPMs
    if len(cleaned) > 1 and len(rms_env) > 0:
        active_rms = float(np.percentile(rms_env, 90))
        while len(cleaned) > 1:
            tail_s, tail_e, _ = cleaned[-1]
            ti0 = max(0, int(round(tail_s * FPS)))
            ti1 = min(len(rms_env), int(round(tail_e * FPS)))
            tail_rms = float(np.mean(rms_env[ti0:ti1])) if ti1 > ti0 else 0.0
            if tail_rms < 0.06 * active_rms:
                prev_s, _, prev_b = cleaned[-2]
                cleaned[-2] = (prev_s, tail_e, prev_b)
                cleaned.pop()
            else:
                break

    # Refine each segment's exact BPM over its clean interior using 2ms fine onset envelope
    refined: List[BpmSegment] = []
    n_ref = len(ref_onset)
    for idx, (s_sec, e_sec, approx_b) in enumerate(cleaned):
        dur = e_sec - s_sec
        trim = min(0.45, dur * 0.12) if dur > 2.5 else 0.0
        t0 = s_sec + (trim if idx > 0 else 0.0)
        t1 = e_sec - (trim if idx < len(cleaned) - 1 else 0.0)
        i0 = max(0, int(round(t0 * ref_fps)))
        i1 = min(n_ref, int(round(t1 * ref_fps)))
        exact_bpm, conf = _refine_segment_bpm(ref_onset[i0:i1], approx_b, fps=ref_fps)
        refined.append(BpmSegment(start_sec=round(s_sec, 3), end_sec=round(e_sec, 3), bpm=exact_bpm, confidence=conf))

    # Merge adjacent segments whose refined BPMs are within ±0.8 BPM,
    # or are an accidental 2:1 / 1:2 octave split (only if the faster grid fits both!)
    merged: List[BpmSegment] = []
    for seg in refined:
        if merged:
            prev = merged[-1]
            same_bpm = abs(prev.bpm - seg.bpm) <= 0.8
            octave_up = abs(seg.bpm - 2.0 * prev.bpm) <= 2.5 and seg.bpm <= 320.0
            octave_down = abs(prev.bpm - 2.0 * seg.bpm) <= 2.5 and prev.bpm <= 320.0
            should_merge_octave = False
            if octave_up or octave_down:
                slow_seg = prev if octave_up else seg
                fast_bpm = seg.bpm if octave_up else prev.bpm
                si0 = max(0, int(round(slow_seg.start_sec * ref_fps)))
                si1 = min(n_ref, int(round(slow_seg.end_sec * ref_fps)))
                sc_slow = _phase_grid_score(ref_onset[si0:si1], slow_seg.bpm, fps=ref_fps)
                sc_fast = _phase_grid_score(ref_onset[si0:si1], fast_bpm, fps=ref_fps)
                if sc_fast >= sc_slow * 0.88:
                    should_merge_octave = True

            if same_bpm or should_merge_octave:
                i0 = max(0, int(round(prev.start_sec * ref_fps)))
                i1 = min(n_ref, int(round(seg.end_sec * ref_fps)))
                if should_merge_octave:
                    approx = seg.bpm if octave_up else prev.bpm
                else:
                    approx = (
                        prev.bpm * (prev.end_sec - prev.start_sec)
                        + seg.bpm * (seg.end_sec - seg.start_sec)
                    ) / max(0.1, seg.end_sec - prev.start_sec)
                exact_bpm, conf = _refine_segment_bpm(ref_onset[i0:i1], approx, fps=ref_fps)
                merged[-1] = BpmSegment(
                    start_sec=prev.start_sec,
                    end_sec=seg.end_sec,
                    bpm=exact_bpm,
                    confidence=conf,
                )
                continue
        merged.append(seg)

    return merged


def detect_first_beat(
    onset: np.ndarray,
    rms_env: np.ndarray,
    opening_bpm: float,
    opening_end_sec: float,
) -> float:
    """
    Finds the 1st beat timestamp (in seconds) by phase-locking a beat grid at opening_bpm
    to the opening segment's onsets, then selecting the first beat at or after audio onset.
    """
    n_frames = len(onset)
    if n_frames == 0 or opening_bpm <= 0:
        return 0.0

    period_sec = 60.0 / opening_bpm
    # Analyze up to the first 30 seconds or end of opening segment
    analysis_end_sec = min(opening_end_sec, 30.0)
    end_frame = min(n_frames, max(int(2.0 * FPS), int(round(analysis_end_sec * FPS))))
    seg_onset = onset[:end_frame]
    seg_rms = rms_env[:end_frame]

    # Find first audible frame (RMS > 8% of active 90th-percentile RMS)
    active_rms = float(np.percentile(seg_rms, 90)) if len(seg_rms) > 0 else 0.0
    rms_thresh = max(1e-4, 0.08 * active_rms)
    audible_indices = np.where(seg_rms >= rms_thresh)[0]
    first_audible_sec = float(audible_indices[0]) / FPS if len(audible_indices) > 0 else 0.0

    # Phase search at 1 ms resolution across [0, period_sec)
    n_phases = max(60, int(round(period_sec * 1000.0)))
    # Build onset interpolation array for fast lookup
    frame_times = np.arange(end_frame, dtype=np.float64) / FPS

    # Coarse phase search (every 5 ms), then fine (every 1 ms)
    def _phase_score(phi: float) -> float:
        # Generate beat times starting from first beat >= first_audible_sec - 0.02
        k_start = max(0, int(math.floor((first_audible_sec - 0.02 - phi) / period_sec)))
        beat_times = phi + np.arange(k_start, k_start + 64) * period_sec
        beat_times = beat_times[beat_times < analysis_end_sec]
        if len(beat_times) == 0:
            return 0.0
        # Evaluate onset strength at beat positions (and tiny ±1 frame neighborhood)
        idx = np.clip(np.round(beat_times * FPS).astype(np.int32), 0, end_frame - 1)
        idx_l = np.clip(idx - 1, 0, end_frame - 1)
        idx_r = np.clip(idx + 1, 0, end_frame - 1)
        vals = 0.25 * seg_onset[idx_l] + 0.50 * seg_onset[idx] + 0.25 * seg_onset[idx_r]
        # Slightly emphasize earlier beats so the intro locks tightly
        weights = np.linspace(1.3, 0.8, len(vals))
        return float(np.sum(vals * weights)) / float(np.sum(weights))

    best_phi = 0.0
    best_sc = -1.0
    for phi in np.linspace(0.0, period_sec, max(40, n_phases // 5), endpoint=False):
        sc = _phase_score(float(phi))
        if sc > best_sc:
            best_sc = sc
            best_phi = float(phi)

    # Fine 1 ms search around best_phi
    fine_start = best_phi - 0.015
    fine_end = best_phi + 0.015
    for phi in np.arange(fine_start, fine_end + 0.0005, 0.001):
        phi_mod = float(phi % period_sec)
        sc = _phase_score(phi_mod)
        if sc > best_sc:
            best_sc = sc
            best_phi = phi_mod

    # Pick the first grid beat at or after first_audible_sec (allowing 25ms pre-attack tolerance)
    k = 0
    while best_phi + k * period_sec < max(0.0, first_audible_sec - 0.025):
        k += 1
    first_beat = best_phi + k * period_sec

    # If the beat at k is completely silent/empty onset while k+1 is a strong hit, advance once
    b_idx = min(end_frame - 1, max(0, int(round(first_beat * FPS))))
    lo_b = max(0, b_idx - 2)
    hi_b = min(end_frame, b_idx + 3)
    beat_rms = float(np.max(seg_rms[lo_b:hi_b])) if hi_b > lo_b else 0.0
    if beat_rms < rms_thresh and (first_beat + period_sec) < analysis_end_sec:
        first_beat += period_sec

    # Frame k covers samples [k*HOP_SIZE, k*HOP_SIZE + FFT_SIZE], so its center is +FFT_SIZE/(2*SR)
    half_win_sec = (FFT_SIZE * 0.5) / float(SAMPLE_RATE)
    return round(max(0.0, first_beat + half_win_sec), 3)


def compute_sync_fingerprint(
    samples: np.ndarray,
    segments: List[BpmSegment],
    first_beat_sec: float,
    duration_sec: float,
    multiplier: float = 1.0,
    window_ms: float = 50.0,
    max_beats: int = 480,
) -> Tuple[np.ndarray, np.ndarray, float, float, int]:
    """
    Computes a nine-or-null style 1 ms convolved rising-edge Sync Fingerprint around each beat.
    Returns (convolved_2d, rising_response_1d, bias_ms, confidence_pct, total_beats).
    - convolved_2d has shape (n_sampled_beats, n_time_bins) covering [-window_ms, +window_ms],
      where each row is convolved with a rising-edge kernel so only sharp attacks light up.
    """
    hop_fine = 22   # ~0.998 ms per frame at 22050 Hz (1 ms resolution)
    fft_fine = 256  # ~11.6 ms window
    fps_fine = float(SAMPLE_RATE) / float(hop_fine)
    half_bins = max(20, int(round((window_ms / 1000.0) * fps_fine)))
    n_cols = 2 * half_bins + 1

    # Generate beat timestamps using the EXACT StepMania #BPMS timing model
    beat_times: List[float] = []
    if segments:
        tmp_res = TrackBpmResult(
            filepath="",
            title="",
            artist="",
            duration_sec=duration_sec,
            primary_bpm=segments[0].bpm,
            min_bpm=segments[0].bpm,
            max_bpm=segments[0].bpm,
            first_beat_sec=first_beat_sec,
            suggested_offset_sec=-first_beat_sec,
            segments=segments,
        )
        seg_beats = tmp_res.compute_segment_beats(multiplier=multiplier)
        t_seg_start = max(0.0, first_beat_sec)
        for idx, (seg, beat_pos, _, _) in enumerate(seg_beats):
            bpm_eff = max(20.0, seg.bpm * multiplier)
            period = 60.0 / bpm_eff
            if idx + 1 < len(seg_beats):
                next_beat_pos = seg_beats[idx + 1][1]
                n_seg_beats = max(0.0, next_beat_pos - beat_pos)
                seg_dur = n_seg_beats * period
                t_seg_end = min(duration_sec - 0.06, t_seg_start + seg_dur)
            else:
                t_seg_end = duration_sec - 0.06

            first_int_beat = math.ceil(beat_pos - 1e-6)
            t_cur = t_seg_start + (first_int_beat - beat_pos) * period
            while t_cur < t_seg_end - 1e-6 and len(beat_times) < 4000:
                if t_cur >= 0.0:
                    beat_times.append(t_cur)
                t_cur += period
            if idx + 1 < len(seg_beats):
                t_seg_start = t_seg_start + (seg_beats[idx + 1][1] - beat_pos) * period

    total_beats = len(beat_times)
    if total_beats < 4 or len(samples) < fft_fine + hop_fine:
        return (
            np.zeros((4, n_cols), dtype=np.float32),
            np.zeros(n_cols, dtype=np.float32),
            0.0,
            0.0,
            total_beats,
        )

    if total_beats > max_beats:
        pick = np.linspace(0, total_beats - 1, max_beats).astype(np.int32)
        sampled_times = [beat_times[i] for i in pick]
    else:
        sampled_times = beat_times

    # Compute 1 ms band-limited spectral energy around each beat, plus extra margin for convolution
    k_half = max(4, int(round(0.006 * fps_fine)))  # ~6 ms each side
    ext_half = half_bins + k_half
    n_ext = 2 * ext_half + 1
    win = np.hanning(fft_fine).astype(np.float32)
    bin_lo, bin_hi = 1, 70
    n_samples = len(samples)
    half_fft = fft_fine // 2

    # Rising-edge kernel (nine-or-null inspired): negative before attack, positive after
    kernel = np.concatenate([
        -np.ones(k_half, dtype=np.float32),
        np.zeros(1, dtype=np.float32),
        np.ones(k_half, dtype=np.float32),
    ]) / float(k_half)
    k_rev = kernel[::-1]

    conv_rows: List[np.ndarray] = []
    offsets = np.arange(-ext_half, ext_half + 1) * hop_fine
    for bt in sampled_times:
        center_sample = int(round(bt * SAMPLE_RATE))
        raw_row = np.zeros(n_ext, dtype=np.float32)
        starts = center_sample + offsets - half_fft
        valid = (starts >= 0) & (starts + fft_fine <= n_samples)
        if np.any(valid):
            v_starts = starts[valid]
            frame_mat = np.stack([samples[s : s + fft_fine] for s in v_starts], axis=0) * win
            mag = np.abs(np.fft.rfft(frame_mat, axis=1))[:, bin_lo:bin_hi]
            raw_row[valid] = np.mean(np.log1p(12.0 * mag), axis=1)
        # Convolve this beat row with rising-edge kernel -> sharp vertical stripe at attack
        c_row = np.convolve(raw_row, k_rev, mode="valid")
        if len(c_row) != n_cols:
            c_row = c_row[:n_cols]
        conv_rows.append(c_row)

    conv_mat = np.vstack(conv_rows).astype(np.float32)  # (n_rows, n_cols)
    mean_resp = np.mean(conv_mat, axis=0)

    # Normalize convolved heatmap robustly (p10..p98) so rising edges pop like nine-or-null
    lo_v = float(np.percentile(conv_mat, 10))
    hi_v = float(np.percentile(conv_mat, 98.5))
    if hi_v - lo_v > 1e-6:
        vis_mat = np.clip((conv_mat - lo_v) / (hi_v - lo_v), 0.0, 1.0)
    else:
        vis_mat = np.zeros_like(conv_mat)

    # Locate peak rising edge within interior (ignore extreme ±4 ms)
    margin = min(4, half_bins - 1)
    search_slice = mean_resp[margin : n_cols - margin]
    peak_rel = int(np.argmax(search_slice))
    peak_idx = peak_rel + margin

    if 0 < peak_idx < n_cols - 1:
        y0, y1, y2 = float(mean_resp[peak_idx - 1]), float(mean_resp[peak_idx]), float(mean_resp[peak_idx + 1])
        denom = (y0 - 2.0 * y1 + y2)
        delta = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-9 else 0.0
        delta = max(-0.5, min(0.5, delta))
    else:
        delta = 0.0

    bias_ms = ((peak_idx + delta) - half_bins) * (1000.0 / fps_fine)

    med = float(np.median(mean_resp))
    std = float(np.std(mean_resp)) + 1e-6
    z_score = (float(mean_resp[peak_idx]) - med) / std
    confidence_pct = float(np.clip((z_score - 1.0) / 4.0 * 100.0, 0.0, 100.0))

    return vis_mat.astype(np.float32), mean_resp.astype(np.float32), round(float(bias_ms), 1), round(confidence_pct, 1), total_beats


def _viridis_lut() -> np.ndarray:
    """Compact 256-entry RGB lookup table approximating matplotlib's viridis colormap."""
    stops = np.array([
        [68, 1, 84],
        [59, 82, 139],
        [33, 145, 140],
        [94, 201, 98],
        [253, 231, 37],
    ], dtype=np.float32)
    xs = np.linspace(0.0, 1.0, len(stops))
    grid = np.linspace(0.0, 1.0, 256)
    lut = np.zeros((256, 3), dtype=np.uint8)
    for c in range(3):
        lut[:, c] = np.clip(np.interp(grid, xs, stops[:, c]), 0, 255).astype(np.uint8)
    return lut


def render_sync_fingerprint_image(
    digest: np.ndarray,
    rising_resp: np.ndarray,
    bias_ms: float,
    confidence_pct: float,
    total_beats: int,
    title: str,
    window_ms: float = 50.0,
    dark_mode: bool = True,
):
    """
    Renders a nine-or-null style Sync Fingerprint PIL Image using pure NumPy + Pillow.
    Straight vertical edge near 0 ms = well synced; slanted edge = slight BPM drift.
    """
    from PIL import Image, ImageDraw, ImageFont

    img_w, img_h = 640, 460
    pad_l, pad_r, pad_t, pad_b = 58, 22, 62, 48
    plot_w = img_w - pad_l - pad_r
    plot_h = img_h - pad_t - pad_b

    bg_col = (24, 22, 18) if dark_mode else (253, 252, 248)
    fg_col = (243, 234, 220) if dark_mode else (49, 28, 15)
    muted_col = (185, 171, 149) if dark_mode else (119, 93, 79)
    border_col = (85, 66, 37) if dark_mode else (223, 202, 178)

    canvas = Image.new("RGB", (img_w, img_h), bg_col)
    draw = ImageDraw.Draw(canvas)

    try:
        # Prefer CJK-capable Windows fonts so Japanese/Korean/Chinese titles render cleanly
        font_title = None
        font_sub = None
        font_tick = None
        for bold_name, reg_name in (
            ("meiryob.ttc", "meiryo.ttc"),
            ("YuGothB.ttc", "YuGothM.ttc"),
            ("seguisb.ttf", "segoeui.ttf"),
        ):
            try:
                font_title = ImageFont.truetype(bold_name, 14)
                font_sub = ImageFont.truetype(reg_name, 12)
                font_tick = ImageFont.truetype(reg_name, 11)
                break
            except Exception:
                continue
        if font_title is None:
            font_title = ImageFont.load_default()
            font_sub = ImageFont.load_default()
            font_tick = ImageFont.load_default()
    except Exception:
        font_title = ImageFont.load_default()
        font_sub = ImageFont.load_default()
        font_tick = ImageFont.load_default()

    # Heatmap: flip vertically so beat 0 is at the bottom and last beat is at the top (sharp nearest pixels)
    lut = _viridis_lut()
    norm = np.clip(digest, 0.0, 1.0)
    idx_img = np.clip((norm * 255.0).astype(np.int32), 0, 255)[::-1, :]
    rgb = lut[idx_img]
    heat_pil = Image.fromarray(rgb, mode="RGB").resize((plot_w, plot_h), Image.Resampling.NEAREST)
    canvas.paste(heat_pil, (pad_l, pad_t))

    # Plot border
    draw.rectangle([pad_l, pad_t, pad_l + plot_w, pad_t + plot_h], outline=border_col, width=1)

    # Dashed 0 ms reference line
    x_zero = pad_l + plot_w // 2
    for y in range(pad_t, pad_t + plot_h, 8):
        draw.line([(x_zero, y), (x_zero, min(pad_t + plot_h, y + 4))], fill=(210, 210, 210), width=1)

    # Red vertical line at detected bias_ms
    x_bias = int(round(pad_l + ((bias_ms + window_ms) / (2.0 * window_ms)) * plot_w))
    x_bias = max(pad_l, min(pad_l + plot_w, x_bias))
    draw.line([(x_bias, pad_t), (x_bias, pad_t + plot_h)], fill=(235, 55, 55), width=2)

    # White rising-edge response curve overlaid across bottom 70% of plot
    if len(rising_resp) >= 2:
        r_min = float(np.min(rising_resp))
        r_max = float(np.max(rising_resp))
        r_span = max(1e-6, r_max - r_min)
        xs = np.linspace(pad_l, pad_l + plot_w, len(rising_resp))
        pts = []
        for x_val, r_val in zip(xs, rising_resp):
            norm_y = (float(r_val) - r_min) / r_span
            y_val = pad_t + plot_h - int(round((0.12 + 0.72 * norm_y) * plot_h))
            pts.append((float(x_val), float(y_val)))
        draw.line(pts, fill=(255, 255, 255), width=2)

    # X-axis ticks (-50, -25, 0, +25, +50 ms)
    for ms_val in (-50, -25, 0, 25, 50):
        tx = int(round(pad_l + ((ms_val + window_ms) / (2.0 * window_ms)) * plot_w))
        draw.line([(tx, pad_t + plot_h), (tx, pad_t + plot_h + 5)], fill=muted_col, width=1)
        lbl = f"{ms_val:+d}" if ms_val > 0 else f"{ms_val}"
        draw.text((tx, pad_t + plot_h + 8), lbl, fill=muted_col, font=font_tick, anchor="mt")
    draw.text((pad_l + plot_w // 2, img_h - 14), "Time [ms]", fill=fg_col, font=font_sub, anchor="mb")

    # Y-axis ticks (Beat index: 0 at bottom, total_beats at top)
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        ty = int(round(pad_t + plot_h - frac * plot_h))
        b_num = int(round(frac * max(1, total_beats)))
        draw.line([(pad_l - 5, ty), (pad_l, ty)], fill=muted_col, width=1)
        draw.text((pad_l - 8, ty), str(b_num), fill=muted_col, font=font_tick, anchor="rm")
    draw.text((12, pad_t - 16), "Beat", fill=muted_col, font=font_tick, anchor="lm")

    # Header: Title + Sync bias
    short_title = title if len(title) <= 58 else title[:55] + "..."
    draw.text((pad_l + plot_w // 2, 16), short_title, fill=fg_col, font=font_title, anchor="mt")
    bias_sign = "+" if bias_ms > 0 else ""
    sub = f"Sync bias: {bias_sign}{bias_ms:.1f} ms  |  Confidence: {confidence_pct:.0f}%  |  Beats: {total_beats}"
    draw.text((pad_l + plot_w // 2, 38), sub, fill=muted_col, font=font_sub, anchor="mt")

    return canvas


def generate_sync_fingerprint_for_result(
    result: TrackBpmResult,
    multiplier: float = 1.0,
    dark_mode: bool = True,
):
    """Decodes the track and renders its Sync Fingerprint PIL Image on demand."""
    ffmpeg_path = DependencyManager.find_ffmpeg()
    if not ffmpeg_path:
        raise RuntimeError("FFmpeg not found.")
    samples = decode_audio_mono(result.filepath, ffmpeg_path)
    duration_sec = len(samples) / float(SAMPLE_RATE)
    digest, resp, bias_ms, conf_pct, total_beats = compute_sync_fingerprint(
        samples,
        result.segments,
        result.first_beat_sec,
        duration_sec,
        multiplier=multiplier,
    )
    img = render_sync_fingerprint_image(
        digest,
        resp,
        bias_ms,
        conf_pct,
        total_beats,
        result.title,
        dark_mode=dark_mode,
    )
    return img, bias_ms, conf_pct, total_beats


def _snap_segments_to_beat_grid(
    onset: np.ndarray,
    segments: List[BpmSegment],
    first_beat_sec: float,
) -> List[BpmSegment]:
    """
    Snaps each multi-BPM transition boundary to an exact beat (or half-beat) of the
    preceding segment that best locks the phase of the incoming segment's beats.
    This keeps StepMania #BPMS aligned to musical beats and prevents cumulative phase drift.
    """
    if len(segments) <= 1 or len(onset) == 0:
        return segments

    n_frames = len(onset)
    aligned = [BpmSegment(s.start_sec, s.end_sec, s.bpm, s.confidence) for s in segments]

    cur_grid_anchor = max(0.0, first_beat_sec)
    for idx in range(len(aligned) - 1):
        prev = aligned[idx]
        nxt = aligned[idx + 1]
        p_prev = 60.0 / max(20.0, prev.bpm)
        p_nxt = 60.0 / max(20.0, nxt.bpm)

        # Candidate transition times: exact half-beats of prev within ±1.5s of prev.end_sec
        approx_beats = (prev.end_sec - cur_grid_anchor) / p_prev
        k_center = round(approx_beats * 2.0) / 2.0
        half_step_range = max(2, int(round(1.5 / (0.5 * p_prev))))

        best_t = prev.end_sec
        best_score = -1e9
        eval_end = min(nxt.end_sec, prev.end_sec + 12.0)

        for dh in range(-half_step_range, half_step_range + 1):
            k_cand = k_center + dh * 0.5
            if k_cand < 1.0:
                continue
            cand_t = cur_grid_anchor + k_cand * p_prev
            if cand_t <= prev.start_sec + 1.0 or cand_t >= nxt.end_sec - 1.0:
                continue
            # Score how strongly nxt's beat grid starting at cand_t hits onsets in nxt
            n_beats = min(32, max(4, int((eval_end - cand_t) / p_nxt)))
            beat_ts = cand_t + np.arange(n_beats) * p_nxt
            b_idx = np.clip(np.round(beat_ts * FPS).astype(np.int32), 0, n_frames - 1)
            b_l = np.clip(b_idx - 1, 0, n_frames - 1)
            b_r = np.clip(b_idx + 1, 0, n_frames - 1)
            hit_score = float(np.mean(0.25 * onset[b_l] + 0.50 * onset[b_idx] + 0.25 * onset[b_r]))
            # Slight preference for integer beats over half-beats, and proximity to coarse split
            int_bonus = 0.04 if abs(k_cand - round(k_cand)) < 1e-6 else 0.0
            dist_pen = 0.015 * abs(cand_t - prev.end_sec)
            total_sc = hit_score + int_bonus - dist_pen
            if total_sc > best_score:
                best_score = total_sc
                best_t = cand_t

        best_t = round(best_t, 3)
        prev.end_sec = best_t
        nxt.start_sec = best_t
        cur_grid_anchor = best_t

    return aligned


def _find_segment_phase_1ms(
    samples: np.ndarray,
    onset_fine: np.ndarray,
    fps_fine: float,
    seg_start: float,
    seg_end: float,
    bpm: float,
) -> Tuple[float, float]:
    """
    Finds the exact 1 ms rising-edge beat phase phi in [0, period) inside [seg_start, seg_end].
    Uses a fast coarse sweep over the 2 ms onset envelope followed by a 1 ms Sync Fingerprint lock.
    """
    period = 60.0 / max(20.0, bpm)
    dur = max(0.0, seg_end - seg_start)
    trim = min(0.4, dur * 0.1) if dur > 2.5 else 0.0
    t0 = seg_start + trim
    t1 = max(t0 + period, seg_end - trim)

    n_f = len(onset_fine)
    best_t = t0
    best_sc = -1e9
    n_steps = max(30, min(120, int(round(period * 100.0))))
    for phi_s in np.linspace(0.0, period, n_steps, endpoint=False):
        n_b = min(64, max(4, int((t1 - (t0 + phi_s)) / period)))
        ts = (t0 + float(phi_s)) + np.arange(n_b) * period
        idx = np.clip(np.round(ts * fps_fine).astype(np.int32), 0, n_f - 1)
        sc = float(np.mean(onset_fine[idx]))
        if sc > best_sc:
            best_sc = sc
            best_t = t0 + float(phi_s)

    # Lock to exact 1 ms rising edge via convolved Sync Fingerprint
    tmp_seg = BpmSegment(0.0, seg_end, bpm, 1.0)
    _, _, bias_ms, conf, _ = compute_sync_fingerprint(
        samples, [tmp_seg], best_t, seg_end, max_beats=120
    )
    if conf >= 15.0 and abs(bias_ms) <= 48.0:
        best_t += bias_ms / 1000.0
    return best_t % period, conf


def _phase_lock_segments(
    samples: np.ndarray,
    onset_fine: np.ndarray,
    fps_fine: float,
    segments: List[BpmSegment],
    first_beat_sec: float,
    duration_sec: float,
) -> Tuple[List[BpmSegment], float]:
    """
    Solves exact multi-BPM transitions by intersecting adjacent beat grids at 1 ms precision:
    - Segment 0: locks first_beat_sec to its 1 ms rising edge.
    - Each subsequent transition: searches musical beat subdivisions (1, 1/2, 1/4 beat)
      within ±2.5 s for an exact grid intersection (|phase error| <= 3.5 ms) with ZERO bridge.
    - Only when no clean musical beat intersects within ±3.5 ms (e.g. a crossfade or pause)
      does it insert a minimal 1-beat phase-sync bridge.
    """
    if not segments:
        return segments, first_beat_sec

    # Lock opening segment's first_beat_sec to its 1 ms rising edge
    _, _, b0, c0, _ = compute_sync_fingerprint(
        samples,
        [segments[0]],
        first_beat_sec,
        min(duration_sec, max(segments[0].end_sec, 12.0)),
        max_beats=120,
    )
    if c0 >= 18.0 and abs(b0) <= 45.0:
        first_beat_sec = round(max(0.0, first_beat_sec + b0 / 1000.0), 4)

    if len(segments) == 1:
        return segments, first_beat_sec

    out: List[BpmSegment] = [
        BpmSegment(0.0, segments[0].end_sec, segments[0].bpm, segments[0].confidence)
    ]
    cur_t = first_beat_sec

    for idx in range(len(segments) - 1):
        prev_seg = out[-1]
        nxt_raw = segments[idx + 1]
        p_prev = 60.0 / max(20.0, prev_seg.bpm)
        p_nxt = 60.0 / max(20.0, nxt_raw.bpm)

        # Measure nxt_raw's true 1 ms rising-edge phase inside its clean interior
        phi_nxt, _ = _find_segment_phase_1ms(
            samples, onset_fine, fps_fine, nxt_raw.start_sec, nxt_raw.end_sec, nxt_raw.bpm
        )

        # Search candidate musical transition beats k (in 0.25-beat steps) within ±2.5 s
        approx_k = (nxt_raw.start_sec - cur_t) / p_prev
        k_lo = max(1.0, math.floor((approx_k - 2.5 / p_prev) * 4.0) / 4.0)
        k_hi = math.ceil((approx_k + 2.5 / p_prev) * 4.0) / 4.0

        best_k: Optional[float] = None
        best_cost = 1e9
        best_err_ms = 999.0

        k = k_lo
        while k <= k_hi + 1e-6:
            t_cand = cur_t + k * p_prev
            if prev_seg.start_sec + 1.0 < t_cand < nxt_raw.end_sec - 1.0:
                diff = (t_cand - phi_nxt) % p_nxt
                if diff > p_nxt * 0.5:
                    diff -= p_nxt
                err_ms = abs(diff) * 1000.0
                # Prefer exact phase match, cleaner subdivisions (1 > 0.5 > 0.25), and boundary proximity
                frac = abs(k - round(k))
                sub_pen = 0.0 if frac < 1e-6 else (1.5 if abs(frac - 0.5) < 1e-6 else 3.0)
                dist_pen = abs(t_cand - nxt_raw.start_sec) * 2.5
                cost = err_ms + sub_pen + dist_pen
                if cost < best_cost:
                    best_cost = cost
                    best_k = k
                    best_err_ms = err_ms
            k += 0.25

        if best_k is not None and best_err_ms <= 3.5:
            # Exact musical transition found with ZERO bridge BPM needed!
            t_trans = round(cur_t + best_k * p_prev, 4)
            prev_seg.end_sec = t_trans
            out.append(
                BpmSegment(
                    start_sec=t_trans,
                    end_sec=nxt_raw.end_sec,
                    bpm=nxt_raw.bpm,
                    confidence=nxt_raw.confidence,
                )
            )
            cur_t = t_trans
        else:
            # Genuine non-intersecting cut (e.g. crossfade or pause): insert 1-beat bridge
            n_beats_prev = max(1, int(round(approx_k)) - 1)
            t_bridge_start = cur_t + n_beats_prev * p_prev
            t_nom = t_bridge_start + p_prev
            diff = (t_nom - phi_nxt) % p_nxt
            if diff > p_nxt * 0.5:
                diff -= p_nxt
            t_actual_next = t_nom - diff
            bridge_dur = t_actual_next - t_bridge_start
            if bridge_dur < 0.15:
                bridge_dur += p_nxt
                t_actual_next = t_bridge_start + bridge_dur
            bridge_bpm = round(60.0 / bridge_dur, 4)
            prev_seg.end_sec = round(t_bridge_start, 4)
            out.append(
                BpmSegment(
                    start_sec=round(t_bridge_start, 4),
                    end_sec=round(t_actual_next, 4),
                    bpm=bridge_bpm,
                    confidence=1.0,
                )
            )
            out.append(
                BpmSegment(
                    start_sec=round(t_actual_next, 4),
                    end_sec=nxt_raw.end_sec,
                    bpm=nxt_raw.bpm,
                    confidence=nxt_raw.confidence,
                )
            )
            cur_t = t_actual_next

    return out, first_beat_sec


def analyze_file(
    filepath: str,
    cancel_event: Optional[threading.Event] = None,
) -> TrackBpmResult:
    """Runs full BPM, multi-BPM segmentation, and 1st-beat/offset analysis on one file."""
    ffmpeg_path = DependencyManager.find_ffmpeg()
    title, artist, meta_duration = read_metadata(filepath, ffmpeg_path)

    if not ffmpeg_path:
        return TrackBpmResult(
            filepath=filepath,
            title=title,
            artist=artist,
            duration_sec=meta_duration,
            primary_bpm=0.0,
            min_bpm=0.0,
            max_bpm=0.0,
            first_beat_sec=0.0,
            suggested_offset_sec=0.0,
            error="FFmpeg not found. Please install or download FFmpeg first.",
        )

    try:
        samples = decode_audio_mono(filepath, ffmpeg_path, cancel_event=cancel_event)
        duration_sec = len(samples) / float(SAMPLE_RATE)
        if meta_duration <= 0:
            meta_duration = duration_sec

        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Analysis cancelled")

        onset, rms_env = compute_onset_envelope(samples)
        onset_fine, fps_fine = compute_fine_onset_envelope(samples)
        segments = detect_bpm_segments(onset, rms_env, duration_sec, onset_fine=onset_fine, fps_fine=fps_fine)

        # Compute summary stats from main musical segments (before any 1-beat sync bridges)
        longest_seg = max(segments, key=lambda s: s.end_sec - s.start_sec)
        primary_bpm = longest_seg.bpm
        min_bpm = min(s.bpm for s in segments)
        max_bpm = max(s.bpm for s in segments)

        opening = segments[0]
        first_beat = detect_first_beat(onset, rms_env, opening.bpm, opening.end_sec)

        # Intersect adjacent beat grids at 1 ms precision (bridges only where truly needed)
        segments, first_beat = _phase_lock_segments(
            samples, onset_fine, fps_fine, segments, first_beat, duration_sec
        )

        # Final verification pass for sync bias & confidence
        _, _, bias_ms, sync_conf, _ = compute_sync_fingerprint(
            samples,
            segments,
            first_beat,
            duration_sec,
            multiplier=1.0,
            max_beats=240,
        )

        suggested_offset = round(-first_beat, 3)

        return TrackBpmResult(
            filepath=filepath,
            title=title,
            artist=artist,
            duration_sec=duration_sec,
            primary_bpm=primary_bpm,
            min_bpm=min_bpm,
            max_bpm=max_bpm,
            first_beat_sec=first_beat,
            suggested_offset_sec=suggested_offset,
            segments=segments,
            sync_bias_ms=bias_ms,
            sync_confidence=sync_conf,
        )
    except InterruptedError:
        raise
    except Exception as exc:
        return TrackBpmResult(
            filepath=filepath,
            title=title,
            artist=artist,
            duration_sec=meta_duration,
            primary_bpm=0.0,
            min_bpm=0.0,
            max_bpm=0.0,
            first_beat_sec=0.0,
            suggested_offset_sec=0.0,
            error=str(exc),
        )


def collect_supported_files(paths: List[str]) -> List[str]:
    """Expands a list of file/folder paths into deduplicated supported media files."""
    seen = set()
    result: List[str] = []
    for p in paths:
        norm = os.path.normpath(p)
        if os.path.isfile(norm):
            if os.path.splitext(norm)[1].lower() in SUPPORTED_EXTENSIONS and norm.lower() not in seen:
                seen.add(norm.lower())
                result.append(norm)
        elif os.path.isdir(norm):
            for root, _, files in os.walk(norm):
                for fname in sorted(files):
                    if os.path.splitext(fname)[1].lower() in SUPPORTED_EXTENSIONS:
                        full = os.path.normpath(os.path.join(root, fname))
                        if full.lower() not in seen:
                            seen.add(full.lower())
                            result.append(full)
    return result


class BpmAnalyzerRunner:
    """Asynchronous batch BPM scanner with per-run generation IDs and cancellation."""

    def __init__(
        self,
        on_track_done: Optional[Callable[[int, int, int, TrackBpmResult], None]] = None,
        on_progress: Optional[Callable[[int, float, int, int, str], None]] = None,
        on_complete: Optional[Callable[[int, bool, bool, str], None]] = None,
    ):
        self.on_track_done = on_track_done
        self.on_progress = on_progress
        self.on_complete = on_complete
        self._lock = threading.Lock()
        self._run_id: int = 0
        self._cancel_event: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def cancel(self) -> int:
        """Cancels any active scan and bumps run_id so stale callbacks are ignored."""
        with self._lock:
            self._run_id += 1
            if self._cancel_event is not None:
                self._cancel_event.set()
            return self._run_id

    def start_batch_async(self, filepaths: List[str]) -> int:
        """Cancels any prior run and starts a new batch scan immediately with a fresh run_id."""
        with self._lock:
            if self._cancel_event is not None:
                self._cancel_event.set()
            self._run_id += 1
            run_id = self._run_id
            cancel_event = threading.Event()
            self._cancel_event = cancel_event
            thread = threading.Thread(
                target=self._worker,
                args=(run_id, list(filepaths), cancel_event),
                daemon=True,
            )
            self._thread = thread
        thread.start()
        return run_id

    def _worker(self, run_id: int, filepaths: List[str], cancel_event: threading.Event):
        total = len(filepaths)
        completed = 0
        try:
            for idx, fp in enumerate(filepaths):
                if cancel_event.is_set():
                    if self.on_complete:
                        self.on_complete(run_id, False, True, "")
                    return
                if self.on_progress:
                    pct = (idx / max(1, total)) * 100.0
                    self.on_progress(run_id, pct, idx + 1, total, os.path.basename(fp))

                res = analyze_file(fp, cancel_event=cancel_event)
                if cancel_event.is_set():
                    if self.on_complete:
                        self.on_complete(run_id, False, True, "")
                    return
                completed += 1
                if self.on_track_done:
                    self.on_track_done(run_id, idx, total, res)

            if self.on_complete:
                self.on_complete(run_id, True, False, str(completed))
        except InterruptedError:
            if self.on_complete:
                self.on_complete(run_id, False, True, "")
        except Exception as exc:
            if self.on_complete:
                self.on_complete(run_id, False, False, str(exc))
