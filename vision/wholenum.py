"""Whole-number matching for page numbers too small to read digit by digit.

At ~7 px tall the digits of "185" blur into one blob, so any reader that first
cuts a number into digits goes wrong at the cut. This one never cuts: it
renders a candidate number ("184") in book-like fonts, at the size and blur of
the ink, and correlates the whole picture with the crop.

One number alone is weak ("11" fits many blobs), so spreads are scored as
pairs: left L and right L+1, at the same place on the page, in the same font.

On 5 real spreads (numbers ~7 px tall, 2026-11-04):
  - among the expected spread and 3 sheets either side, the right one won 5/5,
  - cold, among all ~500 spreads, it ranked 1st to 8th: a short list, not an
    answer. That is why the caller needs an expected page to be sure.
"""
import subprocess

import cv2
import numpy as np

_B = "/usr/share/fonts/truetype/"
# Upright serifs scored best, even on italic numbers; slanted copies did worse.
FONTS = [_B + "lyx/cmr10.ttf", _B + "freefont/FreeSerif.ttf",
         _B + "liberation/LiberationSerif-Regular.ttf"]
UP = 4                                # 7 px numbers (1280x960 camera) are matched at 4x
CROP_PX = 60                          # crops are scaled to about this height (at most UP x)
SCALES = (0.92, 1.0, 1.08)            # the ink box is only a guide to the height
SIGMAS = (0.96, 1.6, 2.24)            # template blur, in upscaled px
WIDTH_RANGE = (0.75, 1.35)            # template width / ink width worth trying

_bank = {}


def _render(font, ch):
    out = subprocess.run(["convert", "-background", "white", "-fill", "black", "-font", font,
                          "-pointsize", "96", "label:" + ch, "png:-"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    return cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_GRAYSCALE) if out else None


def _digits():
    """font -> ten glyphs, ink white, cut to the digits' common height."""
    if not _bank:
        for font in FONTS:
            raw = [_render(font, d) for d in "0123456789"]
            if any(g is None for g in raw):
                continue
            gl = []
            for g in raw:
                g = 255 - g
                cols = np.where(g.max(0) > 60)[0]
                gl.append(g[:, cols[0]:cols[-1] + 1])
            top = min(np.where(g.max(1) > 60)[0][0] for g in gl)
            bot = max(np.where(g.max(1) > 60)[0][-1] for g in gl)
            _bank[font] = [g[top:bot + 1] for g in gl]
    return _bank


def compose(font, value):
    gl = _digits()[font]
    h = gl[0].shape[0]
    gap = np.zeros((h, int(0.09 * h)), np.uint8)
    parts = []
    for i, c in enumerate(str(value)):
        if i:
            parts.append(gap)
        parts.append(gl[int(c)])
    return np.hstack(parts).astype(np.float32) / 255.0


def prepare(crop):
    """Gray crop around a number -> ink patch at matching size with its ink box,
    or None. Small crops go up to 4x; big ones (16 MP camera) come down."""
    f = float(np.clip(CROP_PX / float(max(crop.shape[0], 1)), 0.5, UP))
    up = cv2.resize(crop, None, fx=f, fy=f,
                    interpolation=cv2.INTER_CUBIC if f >= 1 else cv2.INTER_AREA).astype(np.float32)
    paper, dark = np.percentile(up, 90), np.percentile(up, 2)
    if paper - dark < 10:
        return None
    ink = np.clip((paper - up) / (paper - dark), 0, 1)
    n, _, st, _ = cv2.connectedComponentsWithStats((ink > 0.35).astype(np.uint8), 8)
    big = [i for i in range(1, n) if st[i, 4] > 20]
    if not big:
        return None
    x0, y0 = min(st[i, 0] for i in big), min(st[i, 1] for i in big)
    x1 = max(st[i, 0] + st[i, 2] for i in big)
    y1 = max(st[i, 1] + st[i, 3] for i in big)
    pad = 6
    patch = np.pad(ink, pad, "constant")[y0:y1 + 2 * pad, x0:x1 + 2 * pad]
    return {"patch": patch, "w": int(x1 - x0), "h": int(y1 - y0)}


def score(prep, value, scales=SCALES, sigmas=SIGMAS):
    """-> best correlation of `value` with the crop, one per font (-1 = wrong size)."""
    out = np.full(len(_digits()), -1.0, np.float32)
    patch, w, h = prep["patch"], prep["w"], prep["h"]
    for fi, font in enumerate(_digits()):
        t = compose(font, value)
        for sc in scales:
            th = int(round(h * sc))
            tw = int(round(t.shape[1] * th / float(t.shape[0])))
            if not WIDTH_RANGE[0] * w <= tw <= WIDTH_RANGE[1] * w + 8:
                continue
            small = cv2.resize(t, (tw, th), interpolation=cv2.INTER_AREA)
            for s in sigmas:
                tmpl = np.pad(cv2.GaussianBlur(small, (0, 0), s), 3, "constant")
                if tmpl.shape[0] > patch.shape[0] or tmpl.shape[1] > patch.shape[1]:
                    continue
                m = float(cv2.matchTemplate(patch, tmpl, cv2.TM_CCOEFF_NORMED).max())
                if m > out[fi]:
                    out[fi] = m
    return out


def rank_pairs(spots, lefts, scales=SCALES, sigmas=SIGMAS):
    """spots: {place: {0: [prepared crops of the left page], 1: [right page]}}.
    lefts: left-page numbers to try. -> [(left, score, place)], best first. The
    score is the two correlations summed (2 = perfect), same font on both pages."""
    best = {}
    for place, pages in spots.items():
        if not pages.get(0) or not pages.get(1):
            continue
        for L in lefts:
            a = np.max([score(p, L, scales, sigmas) for p in pages[0]], axis=0)
            b = np.max([score(p, L + 1, scales, sigmas) for p in pages[1]], axis=0)
            ok = (a > -1) & (b > -1)
            if ok.any():
                s = float((a + b)[ok].max())
                if L not in best or s > best[L][0]:
                    best[L] = (s, place)
    return sorted(((L, round(s, 3), place) for L, (s, place) in best.items()), key=lambda r: -r[1])


def rank_all(spots, lefts, keep=40):
    """Every spread: a quick pass at one size and blur, then the full match on
    the best `keep`."""
    quick = rank_pairs(spots, lefts, (1.0,), (SIGMAS[1],))
    return rank_pairs(spots, [r[0] for r in quick[:keep]])
