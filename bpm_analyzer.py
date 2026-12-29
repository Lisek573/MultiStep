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
    error: Optional[str] = None

    @property
    def is_multi_bpm(self) -> bool:
        return len(self.segments) > 1

    def format_bpm_display(self) -> str:
        if self.error:
            return "Error"
        if self.is_multi_bpm and abs(self.max_bpm - self.min_bpm) >= 1.0:
            return f"{self.primary_bpm:.2f} ({self.min_bpm:.1f}–{self.max_bpm:.1f})"
        return f"{self.primary_bpm:.2f}"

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

    # Gentle perceptual tempo prior: flat plateau from 85..195 BPM so fast rhythm-game
    # tracks (170-200 BPM) are not artificially penalized against half-time (85-100 BPM)
    prior = np.ones_like(bpm_grid, dtype=np.float32)
    low_mask = bpm_grid < 85.0
    high_mask = bpm_grid > 195.0
    prior[low_mask] = 0.85 + 0.15 * np.exp(-0.5 * ((85.0 - bpm_grid[low_mask]) / 20.0) ** 2)
    prior[high_mask] = 0.85 + 0.15 * np.exp(-0.5 * ((bpm_grid[high_mask] - 195.0) / 30.0) ** 2)
    scores = np.maximum(0.0, scores) * prior

    # Normalize slice score so quiet/busy sections have comparable scale
    max_s = float(np.max(scores))
    if max_s > 1e-6:
        scores = scores / max_s
    return scores


HALF_INT_SNAP_TOLERANCE = 0.025  # Snaps .98/.99/.01/.02 -> .00 and .48/.49/.51/.52 -> .50
HALF_INT_SNAP_MIN_SCORE_RATIO = 0.90


def snap_near_half_bpm(bpm: float, tolerance: float = HALF_INT_SNAP_TOLERANCE) -> float:
    """
    Snaps a BPM value to the nearest .00 or .50 when within `tolerance` BPM
    (e.g. .98/.99/.01/.02 -> .00 and .48/.49/.51/.52 -> .50), leaving other
    decimal tempos untouched.
    """
    snapped = round(bpm * 2.0) / 2.0
    if abs(bpm - snapped) <= tolerance:
        return round(snapped, 2)
    return round(bpm, 2)


def _refine_segment_bpm(
    onset_slice: np.ndarray,
    approx_bpm: float,
    search_radius: float = 3.5,
) -> Tuple[float, float]:
    """
    Refines BPM inside a steady segment using high-resolution comb / phase-locked
    beat-grid alignment. Returns (refined_bpm, confidence).
    """
    n = len(onset_slice)
    if n < int(1.5 * FPS):
        return snap_near_half_bpm(approx_bpm), 0.5

    # Coarse-to-fine grid search around approx_bpm
    lo = max(55.0, approx_bpm - search_radius)
    hi = min(250.0, approx_bpm + search_radius)

    # Step 1: 0.1 BPM grid using phase-maximized pulse train correlation
    best_bpm = approx_bpm
    best_score = -1.0

    t_frames = np.arange(n, dtype=np.float64)
    # Keep bin count fixed across the search so small tempo steps don't cause
    # discrete bin-count jumps in the phase histogram score.
    ref_period = (60.0 * FPS) / max(55.0, min(250.0, approx_bpm))
    n_bins = max(16, int(round(ref_period * 2)))

    def _grid_score(cand_bpm: float) -> float:
        period = (60.0 * FPS) / cand_bpm
        # Phase histogram with linear splatting between adjacent bins
        # so small tempo steps vary smoothly without bin-edge jitter.
        pos = ((t_frames % period) / period) * n_bins
        bin0 = np.floor(pos).astype(np.int32) % n_bins
        frac = pos - np.floor(pos)
        bin1 = (bin0 + 1) % n_bins
        hist = np.bincount(bin0, weights=onset_slice * (1.0 - frac), minlength=n_bins)
        hist += np.bincount(bin1, weights=onset_slice * frac, minlength=n_bins)
        # Smooth circularly with 3-tap kernel to tolerate tiny timing jitter
        smooth = 0.25 * np.roll(hist, -1) + 0.50 * hist + 0.25 * np.roll(hist, 1)
        # Peak-to-mean ratio measures how sharply onsets lock to this exact tempo
        mean_val = float(np.mean(smooth)) + 1e-9
        return float(np.max(smooth)) / mean_val

    for cand in np.arange(lo, hi + 0.05, 0.1):
        sc = _grid_score(float(cand))
        if sc > best_score:
            best_score = sc
            best_bpm = float(cand)

    # Step 2: 0.01 BPM fine refinement around best_bpm
    fine_lo = max(55.0, best_bpm - 0.25)
    fine_hi = min(250.0, best_bpm + 0.25)
    for cand in np.arange(fine_lo, fine_hi + 0.005, 0.01):
        sc = _grid_score(float(cand))
        if sc > best_score:
            best_score = sc
            best_bpm = float(cand)

    # Snap near-.00 and near-.50 values (e.g. .98/.99/.01/.02 and .48/.49/.51/.52)
    # when the clean grid tempo matches the onset alignment closely, avoiding
    # end-of-song drift from tiny quantization errors while preserving genuine
    # non-half-integer decimals (e.g. .25, .33, .75).
    refined_bpm = round(best_bpm, 2)
    snapped_bpm = snap_near_half_bpm(refined_bpm)
    if snapped_bpm != refined_bpm:
        snapped_score = _grid_score(snapped_bpm)
        if snapped_score >= best_score * HALF_INT_SNAP_MIN_SCORE_RATIO:
            refined_bpm = snapped_bpm
            best_score = max(best_score, snapped_score)

    # Confidence normalized roughly to [0, 1]
    confidence = min(1.0, max(0.0, (best_score - 1.2) / 3.0))
    return refined_bpm, confidence


def detect_bpm_segments(
    onset: np.ndarray,
    rms_env: np.ndarray,
    duration_sec: float,
) -> List[BpmSegment]:
    """
    Detects steady BPM or multiple BPM segments using sliding-window tempogram
    and Viterbi dynamic programming with change-point penalty.
    """
    n_frames = len(onset)
    if n_frames < int(2.0 * FPS):
        return [BpmSegment(0.0, duration_sec, 120.0, 0.0)]

    # Candidate BPM grid: 60 to 240 BPM at 0.5 BPM resolution (361 states)
    bpm_grid = np.arange(60.0, 240.5, 0.5, dtype=np.float32)
    n_states = len(bpm_grid)

    win_sec = 5.0
    step_sec = 0.5
    win_frames = int(round(win_sec * FPS))
    step_frames = max(1, int(round(step_sec * FPS)))

    centers: List[float] = []
    score_matrix: List[np.ndarray] = []

    if n_frames <= win_frames:
        centers.append(duration_sec * 0.5)
        score_matrix.append(_window_tempo_scores(onset, bpm_grid))
    else:
        pos = 0
        while pos + win_frames <= n_frames:
            sl = onset[pos : pos + win_frames]
            centers.append((pos + win_frames * 0.5) / FPS)
            score_matrix.append(_window_tempo_scores(sl, bpm_grid))
            pos += step_frames
        # Include final tail window if missed
        if pos < n_frames - step_frames:
            sl = onset[max(0, n_frames - win_frames) : n_frames]
            centers.append((n_frames - len(sl) * 0.5) / FPS)
            score_matrix.append(_window_tempo_scores(sl, bpm_grid))

    obs = np.vstack(score_matrix)  # shape: (T, n_states)
    n_steps = obs.shape[0]

    # Viterbi decoding with change-point penalty:
    # - Staying within ±1.0 BPM (2 bins): small/zero cost
    # - Jumping to a new BPM: fixed penalty so only sustained tempo changes trigger
    change_penalty = 3.2
    small_drift_penalty = 0.15

    dp = np.zeros((n_steps, n_states), dtype=np.float32)
    backptr = np.zeros((n_steps, n_states), dtype=np.int32)
    dp[0] = obs[0]

    for t in range(1, n_steps):
        prev = dp[t - 1]
        best_global_idx = int(np.argmax(prev))
        best_global_val = prev[best_global_idx] - change_penalty

        # Default transition: jump from best global state
        cur_best = np.full(n_states, best_global_val, dtype=np.float32)
        cur_ptr = np.full(n_states, best_global_idx, dtype=np.int32)

        # Staying at exact same state (0 penalty)
        stay_mask = prev > cur_best
        cur_best[stay_mask] = prev[stay_mask]
        cur_ptr[stay_mask] = np.arange(n_states)[stay_mask]

        # Small drift ±1, ±2 bins (±0.5, ±1.0 BPM)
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

    # Backtrack optimal BPM path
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

    # Filter out very short blip segments (< 3.0s) by absorbing into longer neighbor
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

    # If the very first segment was short and kept, merge it into second if second exists
    if len(cleaned) > 1 and (cleaned[0][1] - cleaned[0][0]) < 3.0:
        cleaned[1] = (0.0, cleaned[1][1], cleaned[1][2])
        cleaned.pop(0)

    # Refine each segment's exact BPM over its full onset slice
    refined: List[BpmSegment] = []
    for s_sec, e_sec, approx_b in cleaned:
        i0 = max(0, int(round(s_sec * FPS)))
        i1 = min(n_frames, int(round(e_sec * FPS)))
        exact_bpm, conf = _refine_segment_bpm(onset[i0:i1], approx_b)
        refined.append(BpmSegment(start_sec=round(s_sec, 3), end_sec=round(e_sec, 3), bpm=exact_bpm, confidence=conf))

    # Merge adjacent segments whose refined BPMs are within ±0.8 BPM
    # or are an exact 2:1 / 1:2 octave split (e.g. 99.50 -> 199.05 in the same section)
    merged: List[BpmSegment] = []
    for seg in refined:
        if merged:
            prev = merged[-1]
            same_bpm = abs(prev.bpm - seg.bpm) <= 0.8
            octave_up = abs(seg.bpm - 2.0 * prev.bpm) <= 2.0 and seg.bpm <= 230.0
            octave_down = abs(prev.bpm - 2.0 * seg.bpm) <= 2.0 and prev.bpm <= 230.0
            if same_bpm or octave_up or octave_down:
                i0 = max(0, int(round(prev.start_sec * FPS)))
                i1 = min(n_frames, int(round(seg.end_sec * FPS)))
                if octave_up:
                    approx = seg.bpm
                elif octave_down:
                    approx = prev.bpm
                else:
                    approx = (
                        prev.bpm * (prev.end_sec - prev.start_sec)
                        + seg.bpm * (seg.end_sec - seg.start_sec)
                    ) / max(0.1, seg.end_sec - prev.start_sec)
                exact_bpm, conf = _refine_segment_bpm(onset[i0:i1], approx)
                merged[-1] = BpmSegment(
                    start_sec=prev.start_sec,
                    end_sec=seg.end_sec,
                    bpm=exact_bpm,
                    confidence=conf,
                )
                continue
        merged.append(seg)

    # Song-wide octave harmonization: if any segment is an exact 1:2 half-tempo of the
    # song's dominant (longest) segment (e.g. 67.50 BPM intro vs 135.00 BPM main body),
    # re-refine it at 2x so the song stays in a consistent tempo octave.
    if len(merged) > 1:
        dominant = max(merged, key=lambda s: s.end_sec - s.start_sec)
        if dominant.bpm <= 220.0:
            for idx, seg in enumerate(merged):
                if abs(2.0 * seg.bpm - dominant.bpm) <= 2.0:
                    i0 = max(0, int(round(seg.start_sec * FPS)))
                    i1 = min(n_frames, int(round(seg.end_sec * FPS)))
                    exact_bpm, conf = _refine_segment_bpm(onset[i0:i1], dominant.bpm)
                    merged[idx] = BpmSegment(
                        start_sec=seg.start_sec,
                        end_sec=seg.end_sec,
                        bpm=exact_bpm,
                        confidence=conf,
                    )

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
        segments = detect_bpm_segments(onset, rms_env, duration_sec)

        # Primary BPM = BPM of the longest-duration segment
        longest_seg = max(segments, key=lambda s: s.end_sec - s.start_sec)
        primary_bpm = longest_seg.bpm
        min_bpm = min(s.bpm for s in segments)
        max_bpm = max(s.bpm for s in segments)

        opening = segments[0]
        first_beat = detect_first_beat(onset, rms_env, opening.bpm, opening.end_sec)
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
