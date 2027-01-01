"""
Simfile BG Video Sync & Xvid AVI Exporter for MultiStep.

Aligns a hand-cut simfile audio track (including start/end trims and middle
cuts/splices) against a full source video's audio track, applies StepMania
#OFFSET beat-0 front trimming (or black-frame padding), and exports a
StepMania-ready silent Xvid AVI (1280x720, 30 fps, progressive, 1500 kbps).
"""

import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np

from dependency_manager import DependencyManager

ANALYSIS_SR = 8000
COARSE_N_FFT = 512
COARSE_HOP = 400  # 20 frames/sec (50 ms)
COARSE_FPS = ANALYSIS_SR / COARSE_HOP
FINE_HOP = 80     # 100 frames/sec (10 ms)
FINE_FPS = ANALYSIS_SR / FINE_HOP

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".wmv", ".flv", ".ts")
AUDIO_EXTENSIONS = (".ogg", ".mp3", ".wav", ".flac", ".m4a", ".aac", ".opus")


@dataclass
class MatchedSegment:
    """One contiguous aligned span mapping cut-audio time to source-video time."""
    audio_start: float
    audio_end: float
    video_start: float
    video_end: float
    confidence: float = 0.0
    is_black_pad: bool = False

    @property
    def duration(self) -> float:
        return max(0.0, self.audio_end - self.audio_start)

    @property
    def lag_sec(self) -> float:
        return self.video_start - self.audio_start


@dataclass
class AlignmentPlan:
    """Full alignment result before and after applying StepMania #OFFSET."""
    audio_path: str
    video_path: str
    audio_duration: float
    video_duration: float
    raw_segments: List[MatchedSegment] = field(default_factory=list)
    mean_confidence: float = 0.0
    video_has_audio: bool = True
    warning: Optional[str] = None
    error: Optional[str] = None

    def build_export_segments(self, offset_sec: float) -> Tuple[List[MatchedSegment], float]:
        """
        Applies StepMania #OFFSET to raw_segments so frame 0 lands on beat 0.
        StepMania convention:
          - Negative offset (e.g. -1.250): beat 0 is at +1.250s in audio -> trim 1.250s from front.
          - Positive offset (e.g. +0.250): beat 0 is 0.250s before audio -> pad 0.250s black at front.
        Returns (export_segments, total_output_duration).
        """
        t_beat0 = -float(offset_sec)
        export_segs: List[MatchedSegment] = []

        if t_beat0 < -1e-4:
            # Beat 0 is before the audio starts -> prepend black frames
            pad_dur = -t_beat0
            export_segs.append(
                MatchedSegment(
                    audio_start=t_beat0,
                    audio_end=0.0,
                    video_start=0.0,
                    video_end=pad_dur,
                    confidence=1.0,
                    is_black_pad=True,
                )
            )
            trim_front = 0.0
        else:
            trim_front = max(0.0, t_beat0)

        for seg in self.raw_segments:
            if seg.audio_end <= trim_front + 1e-4:
                continue

            cut_a_start = max(seg.audio_start, trim_front)
            delta_front = cut_a_start - seg.audio_start
            cut_a_end = seg.audio_end
            if cut_a_end - cut_a_start < 1e-3:
                continue

            if seg.is_black_pad:
                dur = cut_a_end - cut_a_start
                export_segs.append(
                    MatchedSegment(
                        audio_start=cut_a_start,
                        audio_end=cut_a_end,
                        video_start=0.0,
                        video_end=dur,
                        confidence=seg.confidence,
                        is_black_pad=True,
                    )
                )
                continue

            vs = seg.video_start + delta_front
            ve = vs + (cut_a_end - cut_a_start)

            # Handle video_start < 0 (lead-in before video starts) with black pad
            if vs < -1e-4:
                lead_pad = min(-vs, cut_a_end - cut_a_start)
                export_segs.append(
                    MatchedSegment(
                        audio_start=cut_a_start,
                        audio_end=cut_a_start + lead_pad,
                        video_start=0.0,
                        video_end=lead_pad,
                        confidence=seg.confidence,
                        is_black_pad=True,
                    )
                )
                cut_a_start += lead_pad
                vs = 0.0
                if cut_a_end - cut_a_start < 1e-3:
                    continue

            # Handle video_end > video_duration (tail after video ends) with black pad
            tail_pad = 0.0
            if self.video_duration > 0.0 and ve > self.video_duration:
                if vs >= self.video_duration - 1e-3:
                    tail_pad = cut_a_end - cut_a_start
                    export_segs.append(
                        MatchedSegment(
                            audio_start=cut_a_start,
                            audio_end=cut_a_end,
                            video_start=0.0,
                            video_end=tail_pad,
                            confidence=seg.confidence,
                            is_black_pad=True,
                        )
                    )
                    continue
                tail_pad = ve - self.video_duration
                ve = self.video_duration
                vid_dur = ve - vs
                export_segs.append(
                    MatchedSegment(
                        audio_start=cut_a_start,
                        audio_end=cut_a_start + vid_dur,
                        video_start=vs,
                        video_end=ve,
                        confidence=seg.confidence,
                        is_black_pad=False,
                    )
                )
                if tail_pad > 1e-3:
                    export_segs.append(
                        MatchedSegment(
                            audio_start=cut_a_start + vid_dur,
                            audio_end=cut_a_end,
                            video_start=0.0,
                            video_end=tail_pad,
                            confidence=seg.confidence,
                            is_black_pad=True,
                        )
                    )
                continue

            export_segs.append(
                MatchedSegment(
                    audio_start=cut_a_start,
                    audio_end=cut_a_end,
                    video_start=max(0.0, vs),
                    video_end=max(0.0, ve),
                    confidence=seg.confidence,
                    is_black_pad=False,
                )
            )

        total_dur = sum(s.duration for s in export_segs)
        return export_segs, total_dur


def format_timestamp(sec: float) -> str:
    """Formats seconds as M:SS.mmm."""
    s = max(0.0, float(sec))
    mins = int(s // 60)
    rem = s - mins * 60
    return f"{mins}:{rem:06.3f}"


def format_bgchanges_tag(output_path: str) -> str:
    """Formats a StepMania #BGCHANGES tag for beat 0.000 using StretchNoLoop."""
    filename = os.path.basename(output_path)
    return f"#BGCHANGES:0.000={filename}=1.000=0=0=0=StretchNoLoop====;"


def _probe_duration_ffmpeg(ffmpeg_cmd: str, filepath: str) -> float:
    """Gets media duration in seconds by parsing ffmpeg -i output."""
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(
        [ffmpeg_cmd, "-hide_banner", "-i", filepath],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
        timeout=15,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr or "")
    if m:
        h, mins, s = m.groups()
        return int(h) * 3600 + int(mins) * 60 + float(s)
    return 0.0


def _decode_mono_f32(ffmpeg_cmd: str, filepath: str, sr: int = ANALYSIS_SR) -> Optional[np.ndarray]:
    """Decodes the first audio stream of filepath into mono float32 PCM at sr Hz."""
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    cmd = [
        ffmpeg_cmd,
        "-v", "error",
        "-i", filepath,
        "-map", "0:a:0",
        "-ac", "1",
        "-ar", str(sr),
        "-f", "f32le",
        "-",
    ]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        timeout=120,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    raw = proc.stdout
    usable = (len(raw) // 4) * 4
    if usable == 0:
        return None
    return np.frombuffer(raw[:usable], dtype=np.float32).copy()


def _compute_band_features(
    samples: np.ndarray,
    sr: int = ANALYSIS_SR,
    n_fft: int = COARSE_N_FFT,
    hop: int = COARSE_HOP,
    n_bands: int = 12,
) -> np.ndarray:
    """
    Computes log-energy multi-band spectral features of shape (n_frames, n_bands),
    z-normalized across bands per frame for invariance to loudness/gain.
    """
    if len(samples) < n_fft:
        padded = np.zeros(n_fft, dtype=np.float32)
        padded[:len(samples)] = samples
        samples = padded

    n_frames = 1 + (len(samples) - n_fft) // hop
    if n_frames <= 0:
        return np.zeros((1, n_bands), dtype=np.float32)

    stride = samples.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        samples,
        shape=(n_frames, n_fft),
        strides=(hop * stride, stride),
    )
    window = np.hanning(n_fft).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames * window, axis=1))
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)

    # Logarithmically spaced frequency edges from 60 Hz to sr/2
    edges = np.geomspace(60.0, sr * 0.48, n_bands + 1)
    feats = np.zeros((n_frames, n_bands), dtype=np.float32)
    for b in range(n_bands):
        mask = (freqs >= edges[b]) & (freqs < edges[b + 1])
        if not np.any(mask):
            idx = int(np.argmin(np.abs(freqs - 0.5 * (edges[b] + edges[b + 1]))))
            band_e = spec[:, idx]
        else:
            band_e = np.mean(spec[:, mask], axis=1)
        feats[:, b] = np.log1p(band_e * 20.0)

    # Per-frame mean-removal + unit-norm (silent frames stay near 0)
    mean = np.mean(feats, axis=1, keepdims=True)
    centered = feats - mean
    norm = np.linalg.norm(centered, axis=1, keepdims=True)
    valid = norm[:, 0] > 1e-4
    out = np.zeros_like(centered)
    out[valid] = centered[valid] / norm[valid]
    return out


def _compute_fine_envelope(samples: np.ndarray, hop: int = FINE_HOP) -> np.ndarray:
    """Computes a 10 ms log-RMS + onset-flux envelope for sub-frame lag refinement."""
    n_frames = len(samples) // hop
    if n_frames <= 1:
        return np.zeros(1, dtype=np.float32)
    reshaped = samples[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(reshaped * reshaped, axis=1) + 1e-10)
    env = np.log1p(rms * 50.0)
    # Emphasize transients (first difference + level)
    diff = np.maximum(0.0, np.diff(env, prepend=env[0]))
    combined = 0.45 * (env - np.mean(env)) + 0.55 * (diff - np.mean(diff))
    std = float(np.std(combined))
    if std > 1e-6:
        combined = combined / std
    return combined.astype(np.float32)


def _discover_candidate_lags(
    feat_a: np.ndarray,
    feat_v: np.ndarray,
    fps: float = COARSE_FPS,
    max_candidates: int = 12,
) -> List[int]:
    """
    Uses FFT cross-correlation across sliding windows of the cut audio to find
    all candidate frame lags (video_frame - audio_frame), capturing both
    single-span trims and multi-segment middle cuts.
    """
    ta, n_bands = feat_a.shape
    tv = feat_v.shape[0]
    win_frames = min(ta, max(int(round(3.5 * fps)), 20))
    step_frames = max(int(round(1.0 * fps)), 10)

    n_fft = 1
    while n_fft < tv + win_frames:
        n_fft <<= 1

    # Precompute conjugate FFT of video features per band: shape (n_fft//2+1, n_bands)
    v_fft = np.fft.rfft(feat_v, n=n_fft, axis=0)

    # Full-track correlation first (helps when there are no middle cuts)
    lag_votes: dict[int, float] = {}

    starts = list(range(0, max(1, ta - win_frames + 1), step_frames))
    if starts[-1] != max(0, ta - win_frames):
        starts.append(max(0, ta - win_frames))

    # Minimum lag: video_start >= -win_frames (allow slight lead-in), max lag: tv - 1
    for a0 in starts:
        seg = feat_a[a0 : a0 + win_frames]
        seg_energy = float(np.sum(np.linalg.norm(seg, axis=1)))
        if seg_energy < win_frames * 0.15:
            continue

        # Cross-correlate: corr[k] = sum_t dot(V[k + t], seg[t])
        # Using FFT: irfft(fft(V) * conj(fft(seg)))
        s_fft = np.fft.rfft(seg, n=n_fft, axis=0)
        corr = np.fft.irfft(np.sum(v_fft * np.conj(s_fft), axis=1), n=n_fft) / max(1.0, seg_energy)

        # Valid video start indices k in [0, tv - 1] and wrapped negative lags near n_fft
        # Keep top 3 peaks per window (separated by >= 1.0s)
        valid_pos = corr[:tv]
        min_sep = max(1, int(round(1.0 * fps)))
        picked: List[Tuple[int, float]] = []
        work = valid_pos.copy()
        for _ in range(3):
            k = int(np.argmax(work))
            val = float(work[k])
            if val < 0.25:
                break
            lag = k - a0
            picked.append((lag, val))
            lo = max(0, k - min_sep)
            hi = min(tv, k + min_sep + 1)
            work[lo:hi] = -1.0

        # Also check small negative lags (audio has lead-in silence before video t=0)
        neg_check = min(int(round(5.0 * fps)), n_fft - tv)
        if neg_check > 0 and a0 == 0:
            neg_slice = corr[n_fft - neg_check :]
            nk = int(np.argmax(neg_slice))
            nval = float(neg_slice[nk])
            if nval >= 0.30:
                picked.append((nk - neg_check, nval))

        for lag, val in picked:
            # Bin lags within ±2 frames (100 ms) so slight drift votes together
            merged_key = None
            for existing in lag_votes:
                if abs(existing - lag) <= 2:
                    merged_key = existing
                    break
            if merged_key is None:
                lag_votes[lag] = val
            else:
                lag_votes[merged_key] += val

    if not lag_votes:
        return [0]

    # Sort by total vote weight descending and keep top candidates
    ranked = sorted(lag_votes.items(), key=lambda kv: kv[1], reverse=True)
    candidates: List[int] = []
    for lag, _weight in ranked:
        if all(abs(lag - c) > 3 for c in candidates):
            candidates.append(lag)
        if len(candidates) >= max_candidates:
            break

    return candidates


def _segment_with_viterbi(
    feat_a: np.ndarray,
    feat_v: np.ndarray,
    candidate_lags: List[int],
    fps: float = COARSE_FPS,
) -> List[Tuple[int, int, int, float]]:
    """
    Runs Viterbi DP over candidate_lags to find the optimal sequence of
    (audio_start_frame, audio_end_frame, lag_frames, mean_similarity) segments.
    """
    ta = feat_a.shape[0]
    tv = feat_v.shape[0]
    k_count = len(candidate_lags)

    # Similarity matrix sim[t, i] for audio frame t and candidate lag candidate_lags[i]
    sim = np.full((ta, k_count), -0.15, dtype=np.float32)
    t_idx = np.arange(ta)
    for i, lag in enumerate(candidate_lags):
        v_idx = t_idx + lag
        valid = (v_idx >= 0) & (v_idx < tv)
        if np.any(valid):
            sim[valid, i] = np.sum(feat_a[valid] * feat_v[v_idx[valid]], axis=1)

    if k_count == 1:
        mean_sim = float(np.mean(sim[:, 0]))
        return [(0, ta, candidate_lags[0], mean_sim)]

    # Switch penalty: ~2.8 seconds of strong match prevents false cuts on noise/silence,
    # while real middle cuts (usually 5+ seconds) easily overcome it.
    switch_penalty = 2.8 * fps * 0.65
    backward_extra = 0.6 * fps * 0.65  # slight preference for forward cuts

    # Transition penalty matrix trans[prev_i, cur_i]
    trans = np.zeros((k_count, k_count), dtype=np.float32)
    for i in range(k_count):
        for j in range(k_count):
            if i != j:
                pen = switch_penalty
                if candidate_lags[j] < candidate_lags[i]:
                    pen += backward_extra
                trans[i, j] = pen

    dp = np.zeros((ta, k_count), dtype=np.float32)
    backptr = np.zeros((ta, k_count), dtype=np.int32)
    dp[0] = sim[0]

    for t in range(1, ta):
        # scores[prev, cur] = dp[t-1, prev] - trans[prev, cur]
        scores = dp[t - 1][:, None] - trans
        best_prev = np.argmax(scores, axis=0)
        dp[t] = scores[best_prev, np.arange(k_count)] + sim[t]
        backptr[t] = best_prev

    # Backtrack
    path = np.zeros(ta, dtype=np.int32)
    path[ta - 1] = int(np.argmax(dp[ta - 1]))
    for t in range(ta - 2, -1, -1):
        path[t] = backptr[t + 1, path[t + 1]]

    # Group contiguous runs
    raw_runs: List[Tuple[int, int, int, float]] = []
    start = 0
    cur_idx = int(path[0])
    for t in range(1, ta):
        if int(path[t]) != cur_idx:
            mean_s = float(np.mean(sim[start:t, cur_idx]))
            raw_runs.append((start, t, candidate_lags[cur_idx], mean_s))
            start = t
            cur_idx = int(path[t])
    mean_s = float(np.mean(sim[start:ta, cur_idx]))
    raw_runs.append((start, ta, candidate_lags[cur_idx], mean_s))

    # Drop tiny edge artifacts (< 1.0 s) by merging into neighbor, then coalesce adjacent identical lags
    min_run_frames = int(round(1.0 * fps))
    merged: List[Tuple[int, int, int, float]] = []
    for run in raw_runs:
        if merged and (run[1] - run[0]) < min_run_frames:
            prev = merged[-1]
            merged[-1] = (prev[0], run[1], prev[2], prev[3])
        else:
            merged.append(run)
    if len(merged) > 1 and (merged[0][1] - merged[0][0]) < min_run_frames:
        nxt = merged[1]
        merged[1] = (merged[0][0], nxt[1], nxt[2], nxt[3])
        merged.pop(0)

    coalesced: List[Tuple[int, int, int, float]] = []
    for run in merged:
        if coalesced and coalesced[-1][2] == run[2]:
            prev = coalesced[-1]
            w1 = max(1, prev[1] - prev[0])
            w2 = max(1, run[1] - run[0])
            avg_sim = (prev[3] * w1 + run[3] * w2) / (w1 + w2)
            coalesced[-1] = (prev[0], run[1], prev[2], avg_sim)
        else:
            coalesced.append(run)

    return coalesced


def _refine_lag_fine(
    env_a: np.ndarray,
    env_v: np.ndarray,
    a_start_sec: float,
    a_end_sec: float,
    coarse_lag_sec: float,
    fps: float = FINE_FPS,
    search_radius_sec: float = 0.20,
) -> float:
    """Refines a segment's lag to ~10 ms resolution using the fine onset/RMS envelope."""
    a0 = max(0, int(round(a_start_sec * fps)))
    a1 = min(len(env_a), int(round(a_end_sec * fps)))
    if a1 - a0 < 20:
        return coarse_lag_sec

    seg_a = env_a[a0:a1]
    coarse_lag_f = int(round(coarse_lag_sec * fps))
    radius_f = max(2, int(round(search_radius_sec * fps)))

    best_lag_f = coarse_lag_f
    best_score = -1e18
    tv = len(env_v)

    for dl in range(-radius_f, radius_f + 1):
        lag_f = coarse_lag_f + dl
        v0 = a0 + lag_f
        v1 = a1 + lag_f
        # Clip overlap
        clip_lo = max(0, -v0)
        clip_hi = min(a1 - a0, tv - v0)
        if clip_hi - clip_lo < 20:
            continue
        score = float(np.dot(seg_a[clip_lo:clip_hi], env_v[v0 + clip_lo : v0 + clip_hi])) / (clip_hi - clip_lo)
        if score > best_score:
            best_score = score
            best_lag_f = lag_f

    return best_lag_f / fps


def _refine_cut_boundary(
    samples_a: np.ndarray,
    samples_v: np.ndarray,
    approx_cut_sec: float,
    lag_left_sec: float,
    lag_right_sec: float,
    sr: int = ANALYSIS_SR,
    hop: int = FINE_HOP,
    search_radius_sec: float = 0.60,
) -> float:
    """Pinpoints the exact middle-cut splice timestamp between two lags to ~10 ms using multi-band spectra."""
    fps = sr / float(hop)
    n_fft = 256
    pad_sec = search_radius_sec + (n_fft / float(sr))

    a_lo_s = max(0.0, approx_cut_sec - pad_sec)
    a_hi_s = min(len(samples_a) / float(sr), approx_cut_sec + pad_sec)
    if a_hi_s - a_lo_s < 0.15:
        return approx_cut_sec

    a_slice = samples_a[int(round(a_lo_s * sr)) : int(round(a_hi_s * sr))]
    feat_a = _compute_band_features(a_slice, sr=sr, n_fft=n_fft, hop=hop, n_bands=12)
    n = feat_a.shape[0]
    if n < 6:
        return approx_cut_sec

    def _slice_v_feats(lag_sec: float) -> np.ndarray:
        v_lo_s = a_lo_s + lag_sec
        v_hi_s = a_hi_s + lag_sec
        out = np.zeros_like(feat_a)
        v_start = int(round(v_lo_s * sr))
        v_end = int(round(v_hi_s * sr))
        buf = np.zeros(len(a_slice), dtype=np.float32)
        src_lo = max(0, v_start)
        src_hi = min(len(samples_v), v_end)
        if src_hi > src_lo:
            dst_lo = src_lo - v_start
            dst_hi = dst_lo + (src_hi - src_lo)
            dst_hi = min(len(buf), dst_hi)
            buf[dst_lo:dst_hi] = samples_v[src_lo : src_lo + (dst_hi - dst_lo)]
            fv = _compute_band_features(buf, sr=sr, n_fft=n_fft, hop=hop, n_bands=12)
            m = min(n, fv.shape[0])
            out[:m] = fv[:m]
        return out

    feat_vl = _slice_v_feats(lag_left_sec)
    feat_vr = _slice_v_feats(lag_right_sec)

    s_left = np.sum(feat_a * feat_vl, axis=1)
    s_right = np.sum(feat_a * feat_vr, axis=1)

    prefix_l = np.cumsum(s_left)
    suffix_r = np.cumsum(s_right[::-1])[::-1]

    best_k = n // 2
    best_val = -1e18
    for k in range(1, n):
        val = float(prefix_l[k - 1] + suffix_r[k])
        if val > best_val:
            best_val = val
            best_k = k

    # Frame center offset is (n_fft / 2) / sr
    return a_lo_s + (best_k * hop + n_fft * 0.5) / float(sr)


def align_audio_to_video(
    audio_path: str,
    video_path: str,
    on_status: Optional[Callable[[str], None]] = None,
) -> AlignmentPlan:
    """
    Aligns cut audio to source video, automatically detecting start/end trims
    and any middle cuts/splices.
    """
    ffmpeg_cmd = DependencyManager.find_ffmpeg()
    if not ffmpeg_cmd:
        return AlignmentPlan(
            audio_path=audio_path,
            video_path=video_path,
            audio_duration=0.0,
            video_duration=0.0,
            error="FFmpeg not found. Please install FFmpeg first.",
        )

    if on_status:
        on_status("Decoding audio tracks...")

    audio_dur = _probe_duration_ffmpeg(ffmpeg_cmd, audio_path)
    video_dur = _probe_duration_ffmpeg(ffmpeg_cmd, video_path)

    samples_a = _decode_mono_f32(ffmpeg_cmd, audio_path, ANALYSIS_SR)
    if samples_a is None or len(samples_a) < 100:
        return AlignmentPlan(
            audio_path=audio_path,
            video_path=video_path,
            audio_duration=audio_dur,
            video_duration=video_dur,
            error="Could not decode the selected audio file.",
        )
    if audio_dur <= 0.0:
        audio_dur = len(samples_a) / float(ANALYSIS_SR)

    samples_v = _decode_mono_f32(ffmpeg_cmd, video_path, ANALYSIS_SR)
    if samples_v is None or len(samples_v) < 100:
        # Video has no audio track -> fallback to 1:1 from 0.0
        fallback_seg = MatchedSegment(
            audio_start=0.0,
            audio_end=audio_dur,
            video_start=0.0,
            video_end=audio_dur,
            confidence=0.0,
            is_black_pad=False,
        )
        return AlignmentPlan(
            audio_path=audio_path,
            video_path=video_path,
            audio_duration=audio_dur,
            video_duration=video_dur,
            raw_segments=[fallback_seg],
            mean_confidence=0.0,
            video_has_audio=False,
            warning="Source video has no audio track — using 0:00.000 start without auto-alignment.",
        )

    if video_dur <= 0.0:
        video_dur = len(samples_v) / float(ANALYSIS_SR)

    if on_status:
        on_status("Matching cut audio against video...")

    feat_a = _compute_band_features(samples_a, ANALYSIS_SR, COARSE_N_FFT, COARSE_HOP)
    feat_v = _compute_band_features(samples_v, ANALYSIS_SR, COARSE_N_FFT, COARSE_HOP)

    candidates = _discover_candidate_lags(feat_a, feat_v, COARSE_FPS)
    coarse_runs = _segment_with_viterbi(feat_a, feat_v, candidates, COARSE_FPS)

    if on_status:
        on_status("Refining cut timestamps...")

    env_a = _compute_fine_envelope(samples_a, FINE_HOP)
    env_v = _compute_fine_envelope(samples_v, FINE_HOP)

    # Refine each segment's lag to ~10 ms
    refined_lags: List[float] = []
    for f0, f1, lag_f, _sim in coarse_runs:
        a0_s = f0 / COARSE_FPS
        a1_s = min(audio_dur, f1 / COARSE_FPS)
        coarse_lag_s = lag_f / COARSE_FPS
        refined_lags.append(_refine_lag_fine(env_a, env_v, a0_s, a1_s, coarse_lag_s, FINE_FPS))

    # Coalesce adjacent segments whose refined lags match within 30 ms (< 1 frame at 30 fps)
    dedup_runs: List[Tuple[int, int, int, float]] = []
    dedup_lags: List[float] = []
    for run, lag in zip(coarse_runs, refined_lags):
        if dedup_runs and abs(lag - dedup_lags[-1]) <= 0.030:
            prev = dedup_runs[-1]
            w1 = max(1, prev[1] - prev[0])
            w2 = max(1, run[1] - run[0])
            avg_sim = (prev[3] * w1 + run[3] * w2) / (w1 + w2)
            dedup_lags[-1] = (dedup_lags[-1] * w1 + lag * w2) / (w1 + w2)
            dedup_runs[-1] = (prev[0], run[1], prev[2], avg_sim)
        else:
            dedup_runs.append(run)
            dedup_lags.append(lag)
    coarse_runs = dedup_runs
    refined_lags = dedup_lags

    # Refine boundaries between adjacent segments
    boundaries: List[float] = [0.0]
    for idx in range(len(coarse_runs) - 1):
        approx_cut = coarse_runs[idx][1] / COARSE_FPS
        refined_cut = _refine_cut_boundary(
            samples_a,
            samples_v,
            approx_cut,
            refined_lags[idx],
            refined_lags[idx + 1],
            ANALYSIS_SR,
            FINE_HOP,
        )
        # Keep strictly increasing
        refined_cut = max(boundaries[-1] + 0.1, min(audio_dur - 0.1, refined_cut))
        boundaries.append(refined_cut)
    boundaries.append(audio_dur)

    segments: List[MatchedSegment] = []
    weighted_conf = 0.0
    total_dur = 0.0
    for idx, (_f0, _f1, _lag_f, mean_sim) in enumerate(coarse_runs):
        a0 = boundaries[idx]
        a1 = boundaries[idx + 1]
        lag = refined_lags[idx]
        vs = a0 + lag
        ve = a1 + lag
        conf = max(0.0, min(1.0, float(mean_sim)))
        segments.append(
            MatchedSegment(
                audio_start=a0,
                audio_end=a1,
                video_start=vs,
                video_end=ve,
                confidence=conf,
                is_black_pad=False,
            )
        )
        dur = a1 - a0
        weighted_conf += conf * dur
        total_dur += dur

    mean_conf = weighted_conf / max(1e-6, total_dur)
    warning = None
    if mean_conf < 0.30:
        warning = (
            f"Low match confidence ({mean_conf * 100:.0f}%). "
            "Make sure the audio and video are from the same song."
        )

    return AlignmentPlan(
        audio_path=audio_path,
        video_path=video_path,
        audio_duration=audio_dur,
        video_duration=video_dur,
        raw_segments=segments,
        mean_confidence=mean_conf,
        video_has_audio=True,
        warning=warning,
    )


def _ffmpeg_supports_libxvid(ffmpeg_cmd: str) -> bool:
    """Checks whether the active FFmpeg binary supports the libxvid encoder."""
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [ffmpeg_cmd, "-hide_banner", "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            timeout=10,
        )
        return "libxvid" in (proc.stdout or "")
    except Exception:
        return False


class BgVideoExporter:
    """Background runner for StepMania Xvid AVI export with progress & cancellation."""

    def __init__(
        self,
        on_progress: Optional[Callable[[float, str], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        on_complete: Optional[Callable[[bool, Optional[str], str], None]] = None,
    ):
        self.on_progress = on_progress
        self.on_log = on_log
        self.on_complete = on_complete
        self._cancel_event = threading.Event()
        self._current_process: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    def cancel(self) -> None:
        self._cancel_event.set()
        if self._current_process and self._current_process.poll() is None:
            try:
                self._current_process.terminate()
            except Exception:
                pass

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def _progress(self, pct: float, status: str) -> None:
        if self.on_progress:
            self.on_progress(pct, status)

    def _done(self, ok: bool, out_path: Optional[str], msg: str) -> None:
        if self.on_complete:
            self.on_complete(ok, out_path, msg)

    def start_export(
        self,
        plan: AlignmentPlan,
        offset_sec: float,
        output_path: str,
        bitrate_kbps: int = 1500,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
    ) -> None:
        self._cancel_event.clear()
        self._thread = threading.Thread(
            target=self._run_export,
            args=(plan, offset_sec, output_path, bitrate_kbps, width, height, fps),
            daemon=True,
        )
        self._thread.start()

    def _run_export(
        self,
        plan: AlignmentPlan,
        offset_sec: float,
        output_path: str,
        bitrate_kbps: int,
        width: int,
        height: int,
        fps: int,
    ) -> None:
        try:
            ffmpeg_cmd = DependencyManager.find_ffmpeg()
            if not ffmpeg_cmd:
                raise FileNotFoundError("FFmpeg not found. Please install FFmpeg first.")

            if os.path.normcase(os.path.abspath(output_path)) == os.path.normcase(os.path.abspath(plan.video_path)):
                raise ValueError("Output AVI path cannot overwrite the source video file.")

            export_segs, total_dur = plan.build_export_segments(offset_sec)
            if not export_segs or total_dur <= 0.05:
                raise ValueError("No video duration left after applying the offset trim.")

            use_libxvid = _ffmpeg_supports_libxvid(ffmpeg_cmd)
            scale_pad = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
                f"setsar=1,fps={fps},format=yuv420p"
            )

            filter_parts: List[str] = []
            concat_inputs: List[str] = []

            for idx, seg in enumerate(export_segs):
                label = f"[v{idx}]"
                if seg.is_black_pad:
                    dur = max(0.034, seg.duration)
                    filter_parts.append(
                        f"color=c=black:s={width}x{height}:r={fps}:d={dur:.4f},"
                        f"setsar=1,format=yuv420p{label}"
                    )
                else:
                    vs = max(0.0, seg.video_start)
                    ve = max(vs + 0.034, seg.video_end)
                    filter_parts.append(
                        f"[0:v]trim=start={vs:.4f}:end={ve:.4f},setpts=PTS-STARTPTS,"
                        f"{scale_pad}{label}"
                    )
                concat_inputs.append(label)

            if len(concat_inputs) == 1:
                filter_complex = filter_parts[0].replace("[v0]", "[vout]")
            else:
                filter_parts.append(
                    f"{''.join(concat_inputs)}concat=n={len(concat_inputs)}:v=1:a=0[vout]"
                )
                filter_complex = ";".join(filter_parts)

            cmd = [
                ffmpeg_cmd,
                "-i", plan.video_path,
                "-filter_complex", filter_complex,
                "-map", "[vout]",
                "-an",
            ]
            if use_libxvid:
                cmd += ["-c:v", "libxvid", "-vtag", "XVID", "-bf", "2", "-b:v", f"{bitrate_kbps}k"]
            else:
                cmd += ["-c:v", "mpeg4", "-vtag", "XVID", "-bf", "2", "-b:v", f"{bitrate_kbps}k"]

            cmd += ["-r", str(fps), "-y", output_path]

            self._log(f"--- Starting StepMania BG Video Export ({len(export_segs)} segment(s)) ---")
            self._log(f"Encoder: {'libxvid' if use_libxvid else 'mpeg4 (XVID)'} @ {bitrate_kbps} kbps, {width}x{height} {fps}fps, No Audio")
            self._log(f"Executing: {' '.join(cmd)}")
            self._progress(5.0, "Encoding StepMania BG Video (Xvid)...")

            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            self._current_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )

            time_regex = re.compile(r"time=(\d+):(\d+):(\d+\.\d+)")
            if self._current_process.stdout:
                for line in self._current_process.stdout:
                    line_str = line.strip()
                    if not line_str:
                        continue
                    if "time=" in line_str:
                        m = time_regex.search(line_str)
                        if m and total_dur > 0:
                            h, mins, s = m.groups()
                            cur_s = int(h) * 3600 + int(mins) * 60 + float(s)
                            pct = min(99.0, max(5.0, (cur_s / total_dur) * 100.0))
                            self._progress(pct, f"Encoding BG Video: {pct:.1f}%")
                        self._log(line_str)
                    elif any(k in line_str for k in ("Error", "error", "Invalid", "failed")):
                        self._log(f"[FFmpeg] {line_str}")

            self._current_process.wait()
            rc = self._current_process.returncode
            self._current_process = None

            if self._cancel_event.is_set():
                if os.path.exists(output_path):
                    try:
                        os.remove(output_path)
                    except Exception:
                        pass
                self._progress(0.0, "Cancelled")
                self._done(False, None, "Export cancelled by user.")
                return

            if rc != 0:
                raise RuntimeError(f"FFmpeg exited with code {rc}.")

            self._progress(100.0, "BG Video export complete!")
            self._log(f"✅ Exported StepMania BG Video: {output_path}")
            self._done(True, output_path, f"Exported: {os.path.basename(output_path)}")

        except Exception as e:
            self._log(f"❌ BG Video export failed: {e}")
            self._progress(0.0, "Error occurred")
            self._done(False, None, str(e))
