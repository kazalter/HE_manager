"""Bounded, deterministic video cover selection. Only the winning frame stays full size."""
from dataclasses import dataclass
import math
from typing import Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field


class CoverOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["smart", "fast", "percent", "time"] = "smart"
    percent: float = Field(default=20, ge=0, le=100)
    seconds: float = Field(default=10, ge=0, le=86400)


def load_options():
    from .. import database, models
    with database.SessionLocal() as db:
        row = db.get(models.VideoCoverPreference, 1)
        return CoverOptions.model_validate_json(row.options) if row else CoverOptions()


def sample_times(duration_ms, options):
    if options.mode == "time":
        return [round(options.seconds * 1000)]
    if not duration_ms:
        return [1000, 3000, 8000] if options.mode == "fast" else [500, 1500, 3000, 5000, 8000, 15000, 30000, 60000]
    if options.mode == "percent":
        percentages = [options.percent]
    elif options.mode == "fast":
        percentages = [15, 35, 60]
    elif duration_ms <= 10_000:
        percentages = [15, 25, 40, 55, 70, 85]
    elif duration_ms <= 60_000:
        percentages = [10, 20, 30, 40, 50, 65, 80]
    elif duration_ms <= 600_000:
        percentages = [5, 10, 15, 20, 30, 40, 55, 70]
    else:
        percentages = [3, 5, 10, 15, 20, 30, 40, 50, 65]
    return [round(duration_ms * p / 100) for p in percentages]


@dataclass(frozen=True)
class Quality:
    score: float
    usable: bool
    weak: bool
    brightness: float
    spread: float


def quality(frame):
    h, w = frame.shape[:2]
    scale = min(1, 320 / max(h, w))
    if scale < 1:
        frame = cv2.resize(frame, (max(1, round(w * scale)), max(1, round(h * scale))),
                           interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # Ignore solid letterbox bars. Otherwise white openings with bars look high-contrast.
    rows = np.flatnonzero(gray.max(axis=1) > 12)
    cols = np.flatnonzero(gray.max(axis=0) > 12)
    if len(rows) and len(cols):
        region = np.s_[rows[0]:rows[-1]+1, cols[0]:cols[-1]+1]
        frame, gray = frame[region], gray[region]
    hist = np.bincount(gray.ravel(), minlength=256) / gray.size
    mean = float(gray.mean())
    lo, hi = np.searchsorted(hist.cumsum(), [.05, .95])
    spread = int(hi - lo)
    clipped = float(hist[:10].sum() + hist[246:].sum())
    sharpness = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    probs = hist[hist > 0]
    entropy = float(-np.dot(probs, np.log2(probs)))
    chroma = float(np.mean(np.ptp(frame, axis=2)))
    # Saturate sharpness to avoid over-rewarding subtitles, hard edges and noise.
    detail = min(1, math.log1p(sharpness / 10) / math.log(51))
    contrast = min(1, spread / 165)
    exposure = max(0, 1 - (abs(mean - 127.5) / 127.5) ** 2 - clipped * .65)
    # Monochrome footage receives a neutral color score based on its tonal range.
    color = contrast if chroma < 6 else min(1, chroma / 55)
    score = 30 * detail + 25 * contrast + 20 * exposure + 15 * color + 10 * min(1, entropy / 7)
    usable = 14 < mean < 241 and clipped < .87 and spread >= 28 and entropy > 1.5 and sharpness >= 6
    weak = not usable or spread < 65 or mean < 32 or mean > 222 or sharpness < 18 or score < 48
    return Quality(score, usable, weak, mean, spread)


def select_frame(cap, lib, options, manual_ms=None):
    frames = cap.get(lib.CAP_PROP_FRAME_COUNT)
    fps = cap.get(lib.CAP_PROP_FPS)
    duration = frames * 1000 / fps if frames > 0 and fps > 0 else 0
    if not math.isfinite(duration):
        duration = 0
    end = max(0, round(duration - 1000 / fps)) if duration else None
    fixed = manual_ms is not None or options.mode == "time" or (duration and options.mode == "percent")
    times = [manual_ms] if manual_ms is not None else sample_times(duration, options)
    seen = set()

    def read(t):
        if not cap.set(lib.CAP_PROP_POS_MSEC, t) and t:
            return None
        ok, image = cap.read()
        return image if ok else None

    best = None
    stability_checks = 0
    for t in times:
        t = min(t, end) if end is not None else t
        if t in seen:
            continue
        seen.add(t)
        frame = read(t)
        if frame is None:
            continue
        if fixed:
            return frame, t, "manual" if manual_ms is not None else "fixed_" + options.mode
        q = quality(frame)
        rank = (q.usable, not q.weak, q.score)
        if best is None or rank > best[0]:
            # Check a leading candidate for fast changes of exposure or contrast.
            # Keep the extra seeks bounded, including for long videos on network storage.
            if options.mode == "smart" and q.usable and duration > 1000 and stability_checks < 3:
                stability_checks += 1
                neighbor = read(min(end, t + 240))
                if neighbor is not None:
                    near = quality(neighbor)
                    penalty = min(28, abs(q.brightness - near.brightness) * .45 + abs(q.spread - near.spread) * .22)
                    rank = (q.usable, not q.weak and penalty < 20, q.score - penalty)
                del neighbor
            if best is None or rank > best[0]:
                best = (rank, frame, t)
    if best is not None:
        if options.mode == "smart" and not best[0][0] and duration:
            # Exceptionally long openings: make one last attempt beyond the regular sample window.
            late = min(end, round(duration * .92))
            alternative = read(late)
            if alternative is not None and quality(alternative).usable:
                return alternative, late, "smart"
        return best[1], best[2], "smart" if options.mode == "percent" else options.mode
    if manual_ms is not None:
        return None
    # A non-seekable stream can still have a decodable poster.
    frame = read(0)
    return (frame, 0, "fallback_initial") if frame is not None else None
