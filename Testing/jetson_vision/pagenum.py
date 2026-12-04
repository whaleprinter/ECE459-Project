"""Reading the printed page numbers of an open spread, wherever they sit.

For each rectified page:
  1. Flatten the lighting and find text lines (connected ink, joined across
     word gaps but not across the wide gap between a running head and its
     page number).
  2. Candidates are the outermost lines: the top three and bottom three rows.
     Page numbers sit in the running head or the footer, so which band a book
     uses is not assumed: both are read, the spread is decoded from whichever
     gives a consistent pair, and the session learns the band (PositionPrior).
     The crops reach past the fitted page edges (book.reading_pages), which
     can add a row of cradle or page-stack clutter outside the page: hence
     three rows, not two. Numbers in the side margins (problem and section
     references in textbooks) are not page numbers and are not read.
  3. All candidates of both pages are upscaled to ~30 px letters and stacked
     into ONE image for a single Tesseract call (each call costs ~0.9 s on the
     Nano, mostly loading the model). Tesseract 4.0-beta ignores digit
     whitelists, so numerals are picked out of the words afterwards, with the
     usual O->0, l->1, S->5 repairs, and lowercase roman numerals for front
     matter.
  4. The spread is decoded jointly: right = left + 1, left even and right odd,
     the token alone at the end of its line, in the zone where this book's
     numbers were found before, and near the expected number.

PageTracker turns successive spreads into "turned 1 sheet / no turn / turned 3
sheets, 2 more than asked / going backwards" events and the position in the
book relative to where the session started.
"""
import os
import re
import subprocess
import tempfile

import cv2
import numpy as np

import wholenum

TESSERACT = os.environ.get("TESSERACT", "tesseract")
TARGET_CHAR_PX = 40  # Tesseract's LSTM misreads digits much smaller than this
MIN_SCORE = 0.45
SCALE_VOTES = (1.0, 1.4, 1.9)
MATCH_SHEETS = (0, 1, 2, 3, 4, -1, -2, -3)  # spreads tried around the expected one
MATCH_MIN = 1.0      # pair correlation (of 2) below this is not a page number
MATCH_MARGIN = 0.04  # lead over the next spread needed to accept the match
MATCH_SURE = 0.08    # lead that counts as a strong reading
MATCH_EXPECT = 0.05  # head start of the expected spread
COLD_KEEP = 20       # a cold reading must be among this many best-matching spreads


# ---------------------------------------------------------------- tesseract

def run_tesseract(img, psm=4):
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        cv2.imwrite(path, img)
        p = subprocess.run([TESSERACT, path, "stdout", "--psm", str(psm), "-l", "eng", "tsv"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120)
    finally:
        os.remove(path)
    words = []
    for row in p.stdout.splitlines()[1:]:
        f = row.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        words.append({"x": int(f[6]), "y": int(f[7]), "w": int(f[8]), "h": int(f[9]),
                      "conf": float(f[10]), "text": f[11].strip(),
                      "line": (int(f[2]), int(f[3]), int(f[4]))})
    return words


# ---------------------------------------------------------------- numerals

_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1",
                            "|": "1", "!": "1", "]": "1", "S": "5", "s": "5", "B": "8",
                            "Z": "2", "z": "2", "G": "6", "g": "9", "q": "9"})
_STRIP = ".,:;-_~*'\"()[]{}<>|/\\—–•·«»"


def roman_to_int(s):
    total, prev = 0, 0
    for ch in reversed(s):
        v = _ROMAN[ch]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total


def int_to_roman(n):
    out = ""
    for v, s in ((100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
                 (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out, n = out + s, n - v
    return out


def parse_numeral(text):
    """-> (value, style, quality) or None. style 'D' arabic, 'r' roman."""
    t = text.strip()
    # "(38)", "[12]" are references and "21." numbers a list item: not page numbers
    if any(c in t for c in "()[]{}") or re.match(r"^\d+[.:]$", t):
        return None
    core = text.strip(_STRIP)
    if not core or len(core) > 6:
        return None
    if core.isdigit():
        return (int(core), "D", 1.0) if int(core) > 0 else None
    if core in ("l", "I", "|"):
        return 1, "D", 0.4
    if re.match(r"^[ivxlc]+$", core):
        v = roman_to_int(core)
        if 0 < v <= 80 and int_to_roman(v) == core:
            return v, "r", 0.8
    if len(core) <= 4 and any(c.isdigit() for c in core):
        fixed = core.translate(_DIGIT_FIX)
        if fixed.isdigit() and int(fixed) > 0:
            return int(fixed), "D", 0.6
    return None


def label(value, style):
    if value is None:
        return "?"
    return int_to_roman(value) if style == "r" else str(value)


# ---------------------------------------------------------------- text lines

def flatten(gray):
    """Divide out the lighting (gutter shadow, vignetting): paper -> ~255."""
    h, w = gray.shape
    k = max(15, (min(h, w) // 10) | 1)
    bg = cv2.dilate(gray, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k // 3 | 1, k // 3 | 1)))
    bg = cv2.GaussianBlur(bg, (k, k), 0)
    out = gray.astype(np.float32) * 255.0 / np.maximum(bg.astype(np.float32), 1.0)
    return np.clip(out, 0, 255).astype(np.uint8)


BINARIZE = os.environ.get("PN_BINARIZE", "otsu")


def _binarize(big):
    """The upscaled crop as Tesseract gets it."""
    if BINARIZE == "gray":  # stretched, not thresholded: blurred digits keep their holes
        lo = float(np.percentile(big, 1))
        return np.clip((big.astype(np.float32) - lo) * 255.0 / max(255.0 - lo, 1.0), 0, 255).astype(np.uint8)
    if BINARIZE == "mid":  # halfway between the darkest ink and the paper
        lo = float(np.percentile(big, 1))
        return np.where(big < (lo + 255.0) / 2.0, 0, 255).astype(np.uint8)
    _, out = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return out


def text_lines(flat):
    """-> (list of [x, y, w, h] line boxes, median character height)."""
    h, w = flat.shape
    thr, _ = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = (flat < min(thr, 200)).astype(np.uint8) * 255
    b = max(2, int(0.015 * min(h, w)))
    ink[:b], ink[-b:], ink[:, :b], ink[:, -b:] = 0, 0, 0, 0
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    keep = np.zeros(n, bool)
    heights = []
    for i in range(1, n):
        x, y, cw, chh, area = stats[i]
        touches = x <= b + 1 or y <= b + 1 or x + cw >= w - b - 1 or y + chh >= h - b - 1
        if area >= 3 and 2 <= chh < 0.08 * h and cw < 0.4 * w and not touches:
            keep[i] = True
            if chh >= 4:
                heights.append(chh)
    if not heights:
        return [], None
    ch = float(np.median(heights))
    ink = np.where(keep[lab], 255, 0).astype(np.uint8)
    kx = max(3, int(round(1.2 * ch)))
    ky = max(1, int(round(0.25 * ch)))
    joined = cv2.dilate(ink, np.ones((ky, kx), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    lines = []
    for i in range(1, n):
        x, y, lw, lh, _ = stats[i]
        # Below 0.6 ch it is a rule or a shadow line, not letters (digits are
        # cap height); mostly solid ink is a blob (a screw, a corner, a dark
        # gap past the page), not text.
        if 0.6 * ch <= lh <= 5 * ch and (ink[y:y + lh, x:x + lw] > 0).mean() < 0.55:
            lines.append([int(x), int(y), int(lw), int(lh)])
    return lines, ch


def _rows(lines):
    """Group line boxes that overlap vertically into rows, top to bottom."""
    rows = []
    for ln in sorted(lines, key=lambda b: b[1] + b[3] / 2.0):
        cy = ln[1] + ln[3] / 2.0
        if rows and abs(cy - rows[-1]["cy"]) < 0.6 * max(ln[3], rows[-1]["h"]):
            rows[-1]["boxes"].append(ln)
        else:
            rows.append({"cy": cy, "h": ln[3], "boxes": [ln]})
    return rows


def margin_candidates(lines, ch, shape, n_rows=3):
    """The lines of the top and bottom rows: where page numbers are printed."""
    h, w = shape
    rows = _rows(lines)
    cands = []
    for r in rows[:n_rows]:
        if r["cy"] < 0.3 * h:
            cands += [(b, "top") for b in r["boxes"]]
    for r in rows[-n_rows:]:
        if r["cy"] > 0.7 * h:
            cands += [(b, "bottom") for b in r["boxes"]]
    return cands


def _hpos(box, w, side):
    cx = (box[0] + box[2] / 2.0) / w
    if 0.38 < cx < 0.62:
        return "center"
    left_half = cx < 0.5
    if side == "single":
        return "left" if left_half else "right"
    return "outer" if left_half == (side == "left") else "inner"


# ---------------------------------------------------------------- reading

def _score(slot, conf, quality, iso, value, prior):
    zone_b = {"top": 0.3, "bottom": 0.3, "side": 0.1}[slot["zone"]]
    hpos_b = {"outer": 0.1, "center": 0.1, "inner": -0.1}.get(slot["hpos"], 0.0)
    key = "%s-%s" % (slot["zone"], slot["hpos"])
    score = (max(conf, 0) / 100.0) * quality + iso + zone_b + hpos_b \
        + 0.5 * prior.get(slot["side"], {}).get(key, 0.0)
    if value >= 1000:
        score -= 0.3
    return round(score, 3), key


def _spots(slots, groups):
    """The short lines that could be a page number, prepared for whole-number
    matching: {"top-outer": {0: [left page crops], 1: [right page crops]}, ...}."""
    spots, seen = {}, set()
    for sl in slots:
        gi = sl["group"]
        if gi in seen or groups[gi] is None:
            continue
        seen.add(gi)
        _, _, bw, bh = sl["box"]
        ch = sl["ch"]
        if not 0.85 * ch <= bh <= 2.2 * ch or bw > 5 * ch or bw < 0.4 * bh:
            continue
        prep = wholenum.prepare(groups[gi]["crop"])
        if prep is not None:
            key = "%s-%s" % (sl["zone"], sl["hpos"])
            spots.setdefault(key, {}).setdefault(sl["page"], []).append(prep)
    return spots


def _match(result, spots, expected_left, cold):
    """Whole-number matching, when the readers did not get a clean pair.
    With an expected page it decides among the spreads around it. Without one
    (cold) it can only give a short list: `guesses`, and a reading it doesn't
    support is dropped rather than reported."""
    # A clean pair: both read, at the same place on the page. Without that a
    # "pair" can be two equation numbers, (10.144) on one page and (11...) on the other.
    pair = result.get("left_src") == "read" and result.get("right_src") == "read" \
        and result.get("left_key") == result.get("right_key")
    if expected_left is not None:
        lefts = [expected_left + 2 * j for j in MATCH_SHEETS if expected_left + 2 * j > 0]
        if pair and result["left"] in lefts:
            return result
        ranked = wholenum.rank_pairs(spots, lefts)
        # the expected spread is the likeliest: a near-tie stays with it
        ranked = sorted(((L, round(s + (MATCH_EXPECT if L == expected_left else 0), 3), k) for L, s, k in ranked),
                        key=lambda r: -r[1])
        result["guesses"] = [{"left": L, "score": s} for L, s, _ in ranked[:3]]
        if not pair and result.get("left") not in lefts:
            result.update(left=None, right=None, left_src=None, right_src=None, strong=False)
        if not ranked or ranked[0][1] < MATCH_MIN:
            return result
        L, sc, place = ranked[0]
        margin = sc - ranked[1][1] if len(ranked) > 1 else 1.0
        result["match_margin"] = round(margin, 3)
        if margin >= MATCH_MARGIN:
            result.update(left=L, right=L + 1, left_src="matched", right_src="matched", style="D",
                          strong=margin >= MATCH_SURE, confidence=sc, left_key=place, right_key=place)
    elif cold and not pair:
        ranked = wholenum.rank_all(spots, range(2, 998, 2))
        result["guesses"] = [{"left": L, "score": s} for L, s, _ in ranked[:5]]
        if result.get("left") not in [r[0] for r in ranked[:COLD_KEEP]]:
            result.update(left=None, right=None, left_src=None, right_src=None, strong=False)
    return result


def read_spread(pages, sides=("left", "right"), prior=None, expected_left=None, psm=4,
                debug=False, knn=None, cold=False):
    """pages: rectified page crops (BGR). Returns a dict with left/right numbers,
    their source (read / matched / inferred), confidence and the candidates seen.
    knn: a digits.DigitKNN, read alongside Tesseract on short lines.
    cold: no idea where we are: also list the likeliest spreads (slow, ~10 s)."""
    prior = prior or {}
    canvas_parts, slots, groups = [], [], []
    flats = []
    for pi, (page, side) in enumerate(zip(pages, sides)):
        gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY) if page.ndim == 3 else page
        flat = flatten(gray)
        flats.append(flat)
        lines, ch = text_lines(flat)
        if not lines:
            continue
        for box, zone in margin_candidates(lines, ch, flat.shape):
            x, y, bw, bh = box
            # A page number in a long line (running head, or a body line that
            # happens to be outermost) sits at one of its ends: read only those.
            end = int(round(6 * ch))
            if bw > 10 * ch:
                pieces = [([x, y, end, bh], "start"), ([x + bw - end, y, end, bh], "end")]
            else:
                pieces = [(box, None)]
            for pbox, piece in pieces:
                px_, py_, pw, ph = pbox
                pad = int(round(0.8 * ch))
                x0, y0 = max(0, px_ - pad), max(0, py_ - pad)
                x1, y1 = min(flat.shape[1], px_ + pw + pad), min(flat.shape[0], py_ + ph + pad)
                crop = flat[y0:y1, x0:x1].copy()
                crop[:max(0, py_ - 1 - y0)] = 255  # blank the neighbouring lines' ink
                crop[py_ + ph + 1 - y0:] = 255
                base = TARGET_CHAR_PX / ch
                # Numbers only ~9 px tall read at some scales and not others:
                # short lines go in three times and the readings vote.
                factors = SCALE_VOTES if piece is None and pw <= 6 * ch else (1.0,)
                group = len(groups)
                groups.append({"crop": crop, "page": pi} if factors is SCALE_VOTES else None)
                for fct in factors:
                    s = float(np.clip(base * fct, 1.0, 12.0))
                    big = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
                    big = _binarize(big)
                    canvas_parts.append(big)
                    slots.append({"page": pi, "side": side, "zone": zone, "box": pbox, "piece": piece,
                                  "group": group, "origin": (x0, y0), "scale": s, "ch": ch,
                                  "hpos": _hpos(pbox, flat.shape[1], side)})
    result = {"left": None, "right": None, "left_src": None, "right_src": None,
              "style": "D", "confidence": 0.0, "candidates": [], "ocr_calls": 0}
    if not canvas_parts:
        return _finish(result, sides, expected_left)

    gap, margin = 40, 40
    width = max(c.shape[1] for c in canvas_parts) + 2 * margin
    height = sum(c.shape[0] + gap for c in canvas_parts) + gap
    canvas = np.full((height, width), 255, np.uint8)
    y = gap
    for c, slot in zip(canvas_parts, slots):
        canvas[y:y + c.shape[0], margin:margin + c.shape[1]] = c
        slot["band"] = (y, y + c.shape[0])
        y += c.shape[0] + gap
    words = run_tesseract(canvas, psm=psm)
    result["ocr_calls"] = 1

    per_slot = [[] for _ in slots]
    for wd in words:
        cy = wd["y"] + wd["h"] / 2.0
        for si, slot in enumerate(slots):
            if slot["band"][0] - gap / 2.0 <= cy < slot["band"][1] + gap / 2.0:
                per_slot[si].append(wd)
                break

    cands = []
    for slot, wds in zip(slots, per_slot):
        wds.sort(key=lambda d: d["x"])
        meaningful = [d for d in wds if d["text"].strip(_STRIP)]
        for k, wd in enumerate(meaningful):
            num = parse_numeral(wd["text"])
            if num is None:
                continue
            value, style, quality = num
            others = [d for d in meaningful if d is not wd
                      and d["text"].strip(_STRIP).lower() not in ("page", "p", "pg")]
            outer_k = {"start": (0,), "end": (len(meaningful) - 1,)}.get(slot["piece"],
                                                                         (0, len(meaningful) - 1))
            if not others and slot["piece"] is None:
                iso = 0.4
            elif k in outer_k:
                iso = 0.15
            else:
                iso = -0.4
            score, key = _score(slot, wd["conf"], quality, iso, value, prior)
            ox, oy = slot["origin"]
            s = slot["scale"]
            px = ox + (wd["x"] - margin) / s
            py = oy + (wd["y"] - slot["band"][0]) / s
            cands.append({"page": slot["page"], "side": slot["side"], "value": value, "style": style,
                          "text": wd["text"], "conf": wd["conf"], "score": score, "key": key,
                          "group": slot["group"], "votes": 1, "src": "tess",
                          "box": [int(px), int(py), int(wd["w"] / s), int(wd["h"] / s)]})
    glyph_feats = {}
    if knn is not None:
        first_slot = {}
        words_alpha = set()
        for slot, wds in zip(slots, per_slot):
            first_slot.setdefault(slot["group"], slot)
            if any(d["text"].isalpha() and len(d["text"]) >= 2 and d["conf"] > 70 for d in wds):
                words_alpha.add(slot["group"])  # Tesseract sees a word here, not a number
        hyps = []
        if expected_left is not None:  # the expected page, or a few sheets either side
            hyps = [expected_left + 2 * j for j in (0, 1, 2, 3, -1)]
        for gi, g in enumerate(groups):
            if g is None or gi in words_alpha:
                continue
            slot = first_slot[gi]
            if slot["box"][3] < 0.85 * slot["ch"]:
                continue  # digits are cap height: a line this short is a fragment
            rd = knn.read(g["crop"])
            if rd is None:
                continue
            slot = first_slot[gi]
            found = {}
            if rd["text"]:
                found[int(rd["text"])] = (rd["conf"], "knn")
            for h in hyps:
                v = h + (1 if slot["side"] == "right" else 0)
                p = knn.prob(rd, v)
                if p >= 0.35 and v not in found:  # glyph evidence for an expected number
                    found[v] = (0.8 * p, "knn-exp")
            for value, (conf, src) in found.items():
                score, key = _score(slot, 100 * conf, 0.9, 0.4, value, prior)
                glyph_feats[(g["page"], value)] = rd["feats"]
                x, y, bw, bh = slot["box"]
                cands.append({"page": slot["page"], "side": slot["side"], "value": value, "style": "D",
                              "text": str(value), "conf": round(100 * conf, 1), "score": score, "key": key,
                              "group": gi, "votes": 1, "src": src, "box": [x, y, bw, bh]})
    result["_glyphs"] = glyph_feats
    merged = {}
    for c in cands:  # same line, same value at several scales: one candidate, more votes
        k = (c["group"], c["value"], c["style"])
        if k in merged:
            m = merged[k]
            m["votes"] += 1
            if c["src"] not in m["src"]:
                m["src"] += "+" + c["src"]
            if c["score"] > m["score"] - 0.15 * (m["votes"] - 1):
                m.update(text=c["text"], conf=c["conf"], box=c["box"])
            m["score"] = round(max(m["score"], c["score"] + 0.15 * (m["votes"] - 1)), 3)
        else:
            merged[k] = dict(c)
    result["candidates"] = sorted(merged.values(), key=lambda c: -c["score"])
    if debug:
        result["_canvas"] = canvas
    result = _finish(result, sides, expected_left)
    if len(sides) == 2 and (expected_left is not None or cold):
        result = _match(result, _spots(slots, groups), expected_left, cold)
    return result


def _finish(result, sides, expected_left):
    cands = [c for c in result["candidates"] if c["score"] >= MIN_SCORE]
    if len(sides) == 1:
        best = max(cands, key=lambda c: c["score"], default=None)
        if best:
            result.update(left=best["value"], left_src="read", style=best["style"],
                          confidence=best["score"], left_key=best["key"])
        return result
    L = [None] + [c for c in cands if c["side"] == "left"]
    R = [None] + [c for c in cands if c["side"] == "right"]
    best, best_score = (None, None), 0.0
    for l in L:
        for r in R:
            sc = (l["score"] if l else 0.0) + (r["score"] if r else 0.0)
            if l and r:
                if l["style"] != r["style"] or r["value"] != l["value"] + 1:
                    continue  # one of them is misread: trust neither as a pair
                sc += 1.0
            if l and l["style"] == "D" and l["value"] % 2 == 0:
                sc += 0.15
            if r and r["style"] == "D" and r["value"] % 2 == 1:
                sc += 0.15
            if expected_left is not None and (l or r):
                lv = l["value"] if l else r["value"] - 1
                if lv == expected_left:
                    sc += 0.4
            if sc > best_score:
                best, best_score = (l, r), sc
    l, r = best
    if l is None and r is None:
        return result
    style = (l or r)["style"]
    # strong: both pages read and consecutive, or one read at high confidence on several scales
    if l and r:
        strong = True
    else:
        c = l or r
        strong = c["votes"] >= 2 and c["conf"] >= 85
    result.update(style=style, confidence=round(best_score, 3), strong=strong,
                  left=l["value"] if l else r["value"] - 1, left_src="read" if l else "inferred",
                  right=r["value"] if r else l["value"] + 1, right_src="read" if r else "inferred",
                  left_key=l["key"] if l else None, right_key=r["key"] if r else None)
    if result["left"] < 1 and style == "r":
        result["left"], result["left_src"] = None, None
    return result


# ---------------------------------------------------------------- orientation

def ascender_ratio(img):
    """Ink above the x-height band / ink below it, over all text lines.
    Latin text has more ascenders (b d f h k l t, capitals) than descenders
    (g j p q y): > 1 upright, < 1 upside down. Tesseract's confidence is no
    use here: 4.0 reads some upside-down pages almost as well."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    flat = flatten(gray)
    lines, ch = text_lines(flat)
    thr, _ = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = (flat < min(thr, 200)).astype(np.float32)
    above = below = 0.0
    for x, y, w, h in lines:
        if ch is None or w < 10 * ch:
            continue
        prof = ink[y:y + h, x:x + w].sum(1)
        core = np.where(prof > 0.5 * prof.max())[0]
        if len(core) < 2:
            continue
        above += prof[:core[0]].sum()
        below += prof[core[-1] + 1:].sum()
    return (above + 1.0) / (below + 1.0)


def choose_flip(*pages):
    """True if the pages are upside down. -> (flip, ratio upright, ratio flipped)"""
    up = float(np.exp(np.mean([np.log(ascender_ratio(p)) for p in pages])))
    return up < 1.0, round(up, 3), round(1.0 / up, 3)


# ---------------------------------------------------------------- turn check

def similarity(a, b):
    """Normalised correlation of two page images, 1.0 = same picture."""
    # Fine enough that two different pages of text do not match (at thumbnail
    # size all text looks alike), blurred so a few pixels of shift still do.
    def prep(img):
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        g = cv2.resize(flatten(g), (240, 320), interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(g, (0, 0), 1.5).astype(np.float32)
    return float(cv2.matchTemplate(prep(a), prep(b), cv2.TM_CCOEFF_NORMED)[0, 0])


# ---------------------------------------------------------------- tracking

class PositionPrior:
    """Where this book prints its numbers, learned from confident reads."""

    def __init__(self, counts=None):
        self.counts = counts or {}

    def add(self, side, key):
        if key:
            d = self.counts.setdefault(side, {})
            d[key] = d.get(key, 0) + 1

    def as_prior(self):
        out = {}
        for side, d in self.counts.items():
            total = float(sum(d.values()))
            out[side] = {k: v / total for k, v in d.items()} if total >= 2 else {}
        return out


class PageTracker:
    """Left-page number over the session -> turn events and position.

    It anchors on the first reading, firmly only if the reading is strong.
    Anything but the expected turn needs a strong reading. A strong reading
    that disagrees with the tracker but agrees with the previous strong
    reading means the tracker was wrong: it re-anchors and says so."""

    def __init__(self, state=None):
        self.s = state or {"start": None, "last": None, "last_src": None, "captures": 0,
                           "pending": None, "expected_total": 0}

    def expected_left(self, sheets):
        return None if self.s["last"] is None else self.s["last"] + 2 * sheets

    def start_at(self, left):
        """The operator says where the session starts. Readings confirm it, and
        a strong reading can still correct it."""
        self.s.update(last=left, start=left, last_src="tentative")

    def _anchor(self, left, strong, ev, kind):
        s = self.s
        s["last"], s["last_src"] = left, "read" if strong else "tentative"
        s["start"] = left - 2 * s["expected_total"]
        ev["kind"] = kind

    def update(self, reading, expected_sheets):
        s = self.s
        s.setdefault("pending", None)
        s.setdefault("expected_total", 0)
        left = reading.get("left")
        strong = bool(reading.get("strong"))
        first = s["captures"] == 0
        s["captures"] += 1
        s["expected_total"] += expected_sheets
        if s["pending"] is not None:
            s["pending"] += 2 * expected_sheets
        ev = {"expected_sheets": expected_sheets, "read_left": left, "strong": strong}
        if left is not None and reading.get("style", "D") == "D" and left % 2:
            ev["note"] = "read an odd left page (%d): ignored" % left
            left = None
        if left is None:
            if s["last"] is None:
                ev.update(kind="unread", note=ev.get("note", "no page number yet"))
            else:
                s["last"] += 2 * expected_sheets
                if s["last_src"] == "read":
                    s["last_src"] = "inferred"
                ev.update(kind="unread", note="assumed %d sheet(s) turned" % expected_sheets)
        elif s["last"] is None:
            self._anchor(left, strong, ev, "start" if first else "found")
        else:
            expect = s["last"] + 2 * expected_sheets
            sheets = (left - s["last"]) / 2.0
            ev["sheets"] = sheets
            if left == expect:
                ev["kind"] = "start" if first else "ok" if expected_sheets else "same"
                s["last"] = left
                if strong or s["last_src"] != "tentative":
                    s["last_src"] = "read"
            elif strong and (s["last_src"] == "tentative" or
                             (s["pending"] is not None and s["pending"] != expect
                              and abs(left - s["pending"]) <= 6)):
                ev["note"] = "tracker was at %d, readings agree on %d: corrected" % (expect, left)
                self._anchor(left, True, ev, "reanchored")
            elif not strong or abs(sheets - expected_sheets) > 25:
                ev.update(kind="suspect", note="read %s, expected %s; keeping the expected number"
                          % (left, expect))
                s["last"] = expect
                if s["last_src"] == "read":
                    s["last_src"] = "inferred"
            else:
                if sheets == 0:
                    ev["kind"] = "no_turn"
                elif sheets < 0:
                    ev["kind"] = "backward"
                elif sheets > expected_sheets:
                    ev.update(kind="extra", extra_sheets=sheets - expected_sheets,
                              missing_pages=[expect + i for i in range(int(2 * (sheets - expected_sheets)))])
                else:
                    ev["kind"] = "short"
                s["last"], s["last_src"] = left, "read"
        if left is not None and strong:
            s["pending"] = left
        if s["start"] is not None and s["last"] is not None:
            ev["pages_from_start"] = s["last"] - s["start"]
            ev["sheets_from_start"] = (s["last"] - s["start"]) / 2.0
        ev["left_now"] = s["last"]
        ev["left_src"] = s["last_src"]
        return ev
