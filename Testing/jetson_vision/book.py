"""Finding the open book in a top-down frame: the page block, the cover, the gutter.

Two masks drive it:
  paper  pixels that look like page paper: bright and unsaturated (Otsu on
         V - S). With `use_paper_colour` in the calibration: close to the
         paper colour learned in Lab instead (uneven light breaks this: one
         page can be blue and the other grey).
  book   pixels that differ from the empty cradle (needs `calibrate background`
         taken at the same locked exposure as the book calibration).

The paper blobs (one per page when the gutter shadow splits them) are merged,
their convex hull is cut down to 4 corners, and each side is refitted to the
outline with a robust line fit so the corners land between bowed page edges.

That rough outline then goes to pages.fit_pages, which fits each page on its
own (gutter line, top page edges, not the page stack). The old single-quad
path below is the fallback when that fails.

Corners are always ordered so that, after rectifying, the spread is wider than
tall and reads the right way up (`flip`, learned at calibration). The gutter is
then a vertical line in the rectified spread, found from the spine shadow or,
when there is none, from the notch the curved pages make in the top and bottom
edges.
"""
import json
import os

import cv2
import numpy as np

import pages as pagefit

CORNER_NAMES = ("TL", "TR", "BR", "BL")
WORK = (1280, 960)  # detection, the roi and the background are at this size (see camera.py)


def work_image(img):
    """-> (image at work size, (sx, sy) from work to img pixels)."""
    H, W = img.shape[:2]
    if W <= WORK[0] * 1.25:
        return img, (1.0, 1.0)
    return cv2.resize(img, WORK, interpolation=cv2.INTER_AREA), (W / float(WORK[0]), H / float(WORK[1]))


def scale_det(det, sx, sy):
    """A detection made at work size, in the pixels of the full frame."""
    if (sx, sy) == (1.0, 1.0):
        return det
    out = dict(det)

    def pts(q):
        return None if q is None else (np.array(q, np.float64) * [sx, sy]).round(1).tolist()

    for k in ("page_quad", "book_quad", "gutter"):
        if out.get(k) is not None:
            out[k] = pts(out[k])
    if out.get("pages"):
        out["pages"] = [pts(q) for q in out["pages"]]
    if out.get("size_px"):
        out["size_px"] = [int(round(out["size_px"][0] * sx)), int(round(out["size_px"][1] * sy))]
    if out.get("gutter_x") is not None:
        out["gutter_x"] = int(round(out["gutter_x"] * sx))
    if out.get("page_widths"):
        out["page_widths"] = [round(v * sx, 1) for v in out["page_widths"]]
    out["scale"] = [round(sx, 4), round(sy, 4)]
    return out


# ---------------------------------------------------------------- calibration

def load_calib(path):
    if path and os.path.exists(path):
        with open(path) as f:
            calib = json.load(f)
    else:
        calib = {}
    calib["_dir"] = os.path.dirname(os.path.abspath(path)) if path else "."
    return calib


def save_calib(calib, path):
    out = {k: v for k, v in calib.items() if not k.startswith("_")}
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, indent=2)
    os.replace(tmp, path)


def _background(calib):
    name = calib.get("background")
    if not name:
        return None
    if "_bg" not in calib:
        img = cv2.imread(os.path.join(calib.get("_dir", "."), name))
        calib["_bg"] = None if img is None else cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    return calib["_bg"]


def calibrate_background(frames, calib):
    """Empty cradle, no book, no arm in view. The median of a few frames."""
    bg = np.median(np.stack(frames), axis=0).astype(np.uint8)
    cv2.imwrite(os.path.join(calib["_dir"], "background.png"), bg)
    calib["background"] = "background.png"
    calib["background_camera"] = calib.get("camera")
    calib.pop("_bg", None)
    return bg


def calibrate_book(img, calib, layout="spread"):
    """Book open in the cradle. Learns the paper colour, the book's size and
    where the gutter sits, and sets the search area around the book.
    The reading direction (`flip`) is set separately (see pagenum.choose_flip)."""
    calib["layout"] = layout
    img, (sx, sy) = work_image(img)
    generic = {k: v for k, v in calib.items() if k not in ("paper", "book", "roi")}
    det = detect(img, generic)
    if not det["ok"]:
        raise RuntimeError("calibration: " + det["reason"])
    spread = rectify(img, det["page_quad"])
    lab = cv2.cvtColor(spread, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    L = lab[:, 0]
    paper_px = lab[L >= np.percentile(L, 50)]  # the bright half: paper, not ink or shadow
    calib["paper"] = {"mean": paper_px.mean(0).round(2).tolist(),
                      "std": paper_px.std(0).round(2).tolist()}

    det = detect(img, {k: v for k, v in calib.items() if k not in ("book", "roi")})
    if not det["ok"]:
        raise RuntimeError("calibration with learned paper colour: " + det["reason"])
    calib["book"] = {"area_frac": round(det["area_frac"], 4),
                     "aspect": round(det["aspect"], 4),
                     "gutter_frac": round(det["gutter_frac"], 4)}
    outline = np.array(det["book_quad"] or det["page_quad"], np.float32)
    x, y, w, h = cv2.boundingRect(outline)
    H, W = img.shape[:2]
    m = int(0.12 * max(w, h))
    x0, y0 = max(0, x - m), max(0, y - m)
    calib["roi"] = [x0, y0, min(W, x + w + m) - x0, min(H, y + h + m) - y0]
    return scale_det(det, sx, sy)


def set_machine_points(calib, px_pts, mm_pts):
    """Camera pixels -> machine mm, from 4+ matching points (a printed target)."""
    Hm, _ = cv2.findHomography(np.array(px_pts, np.float32), np.array(mm_pts, np.float32))
    calib["H_machine"] = Hm.tolist()


def to_machine(calib, pts):
    if "H_machine" not in calib or pts is None:
        return None
    Hm = np.array(calib["H_machine"], np.float64)
    p = np.array(pts, np.float64).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(p, Hm).reshape(-1, 2).round(1).tolist()


# ---------------------------------------------------------------- masks

def _roi_mask(shape, calib):
    m = np.zeros(shape[:2], np.uint8)
    roi = calib.get("roi")
    if roi:
        x, y, w, h = roi
        m[y:y + h, x:x + w] = 255
    else:
        m[:] = 255
    return m


def book_mask(img, calib):
    # a background taken at another exposure says the whole scene changed
    if calib.get("camera") != calib.get("background_camera"):
        return None
    bg = _background(calib)
    if bg is None or bg.shape[:2] != img.shape[:2]:
        return None
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    diff = np.sqrt(((lab - bg) ** 2).sum(axis=2))
    diff = cv2.GaussianBlur(diff, (5, 5), 0)
    d8 = np.clip(diff * 2, 0, 255).astype(np.uint8)
    thr, _ = cv2.threshold(d8.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = max(thr, calib.get("bg_thr", 24))
    return np.where(d8 > thr, 255, 0).astype(np.uint8)


def paper_mask(img, calib, level=0):
    """level 1: the stricter threshold, Otsu again among the pixels above the
    usual one (only for the brightness test, not the learned paper colour)."""
    roi = _roi_mask(img.shape, calib)
    paper = calib.get("paper") if calib.get("use_paper_colour") else None
    if paper:
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
        mean = np.array(paper["mean"], np.float32)
        std = np.maximum(np.array(paper["std"], np.float32), [4.0, 2.0, 2.0])
        chroma = np.sqrt(((lab[..., 1] - mean[1]) / std[1]) ** 2 + ((lab[..., 2] - mean[2]) / std[2]) ** 2)
        floor = mean[0] - max(6 * std[0], 0.35 * mean[0])  # let the gutter shadow through
        m = (chroma < calib.get("paper_tol", 5.0)) & (lab[..., 0] > floor)
        m = m.astype(np.uint8) * 255
    else:
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        score = np.clip(hsv[..., 2].astype(np.int16) - hsv[..., 1], 0, 255).astype(np.uint8)
        score = cv2.GaussianBlur(score, (5, 5), 0)
        thr, _ = cv2.threshold(score[roi > 0].reshape(-1, 1), 0, 255,
                               cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if level:
            bright = score[(roi > 0) & (score > thr)]
            if bright.size > 1000:
                thr, _ = cv2.threshold(bright.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        m = np.where(score > thr, 255, 0).astype(np.uint8)
    m &= roi
    bm = book_mask(img, calib)
    if bm is not None and (bm[roi > 0] > 0).mean() > 0.6:
        bm = None  # most of the scene "changed": the light did, not the book
    if bm is not None:
        m &= cv2.dilate(bm, np.ones((5, 5), np.uint8))
    return m, bm


def _with_text(img, paper, reach=0.1):
    """Adds the text-dense areas next to the paper found so far: a page in
    shade can be no brighter than the plastic beside it, but only pages
    carry rows of letters."""
    h, w = paper.shape
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    letters = pagefit._ink(gray)[0].astype(np.float32)
    k = max(9, int(0.04 * w) | 1)
    dens = cv2.boxFilter(letters, -1, (k, k))
    if dens.max() <= 0:
        return paper
    dense = (dens > 0.2 * np.percentile(dens[dens > 0], 99)).astype(np.uint8) * 255
    r = max(3, int(reach * min(h, w)))
    near = cv2.dilate(paper, np.ones((r, r), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(dense, 8)
    out = paper.copy()
    for i in range(1, n):
        comp = lab == i
        if (near[comp] > 0).mean() > 0.5:  # mostly beside the paper, not across the room
            out[comp & (near > 0)] = 255
    return out


SOLID_FRAC = 0.12  # paper narrower than this (of the frame's short side) is not a page


def _solid(mask, frac=SOLID_FRAC):
    """Pages are big solid blocks. Bright things joined to them (a strip of
    sunlight, glare on the clear cradle walls) are thin: fill the text holes,
    then open with a square as wide as the thinnest page could be."""
    h, w = mask.shape
    filled = np.zeros_like(mask)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(filled, contours, -1, 255, -1)
    k = max(3, int(frac * min(h, w)))
    return cv2.morphologyEx(filled, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))


def _blobs(mask, min_frac=0.03):
    h, w = mask.shape
    k = max(3, (min(h, w) // 120) | 1)
    m = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    contours = [c for c in contours if cv2.contourArea(c) > min_frac * h * w]
    if not contours:
        return []
    contours.sort(key=cv2.contourArea, reverse=True)
    biggest = cv2.contourArea(contours[0])
    return [c for c in contours[:4] if cv2.contourArea(c) > 0.2 * biggest]


# ---------------------------------------------------------------- geometry

def order_corners(pts):
    """TL, TR, BR, BL in image coordinates (y down)."""
    pts = np.asarray(pts, np.float32).reshape(4, 2)
    c = pts.mean(0)
    pts = pts[np.argsort(np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0]))]
    return np.roll(pts, -int(np.argmin(pts.sum(1))), axis=0)


def _intersect(l1, l2):
    (p1, u1), (p2, u2) = l1, l2
    A = np.array([[u1[0], -u2[0]], [u1[1], -u2[1]]], np.float64)
    if abs(np.linalg.det(A)) < 1e-6:
        return None
    t = np.linalg.solve(A, (p2 - p1).astype(np.float64))[0]
    return p1 + t * u1


def refine_quad(quad, pts):
    pts = pts.reshape(-1, 2).astype(np.float32)
    lines = []
    for i in range(4):
        p, q = quad[i], quad[(i + 1) % 4]
        d = q - p
        L = float(np.hypot(*d))
        u = d / L
        n = np.array([-u[1], u[0]])
        rel = pts - p
        t, s = rel.dot(u), rel.dot(n)
        sel = (t > 0.1 * L) & (t < 0.9 * L) & (np.abs(s) < max(4.0, 0.03 * L))
        if sel.sum() < 10:
            lines.append((p.astype(np.float64), u))
            continue
        vx, vy, x0, y0 = cv2.fitLine(pts[sel], cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))
    diag = float(np.hypot(*(quad[2] - quad[0])))
    out = quad.copy()
    for i in range(4):
        c = _intersect(lines[i - 1], lines[i])
        if c is not None and np.hypot(*(c - quad[i])) < 0.1 * diag:
            out[i] = c
    return out


def fit_quad(contours):
    pts = np.vstack(contours)
    hull = cv2.convexHull(pts)
    peri = cv2.arcLength(hull, True)
    quad = None
    for eps in np.linspace(0.01, 0.08, 15):
        ap = cv2.approxPolyDP(hull, eps * peri, True)
        if len(ap) == 4:
            quad = ap
            break
        if len(ap) < 4:
            break
    if quad is None:
        quad = cv2.boxPoints(cv2.minAreaRect(hull))
    return refine_quad(order_corners(quad), pts)


def corner_error(quad):
    """Largest difference of a corner from 90 degrees."""
    q = np.asarray(quad, np.float64)
    worst = 0.0
    for i in range(4):
        a, b = q[i - 1] - q[i], q[(i + 1) % 4] - q[i]
        cos = a.dot(b) / max(np.hypot(*a) * np.hypot(*b), 1e-9)
        worst = max(worst, abs(np.degrees(np.arccos(np.clip(cos, -1, 1))) - 90))
    return worst


def quad_problem(quad, shape):
    """Why this outline can't be a page block, or None. A real spread lies
    inside the frame and is close to a rectangle."""
    H, W = shape[:2]
    q = np.asarray(quad, np.float64)
    if (q[:, 0] < 2).any() or (q[:, 1] < 2).any() or (q[:, 0] > W - 3).any() or (q[:, 1] > H - 3).any():
        return "page outline runs off the frame"
    for i in range(4):
        a, b = q[i - 1] - q[i], q[(i + 1) % 4] - q[i]
        cos = a.dot(b) / max(np.hypot(*a) * np.hypot(*b), 1e-9)
        ang = np.degrees(np.arccos(np.clip(cos, -1, 1)))
        if not 65 < ang < 115:
            return "page outline is not rectangular (corner %.0f deg)" % ang
    return None


def canonical(quad, layout="spread", flip=False):
    """Roll the corners so the rectified image is landscape for a spread
    (portrait for a single page), then turn it 180 deg if `flip`."""
    top = np.hypot(*(quad[1] - quad[0])) + np.hypot(*(quad[2] - quad[3]))
    side = np.hypot(*(quad[3] - quad[0])) + np.hypot(*(quad[2] - quad[1]))
    if (side > top) == (layout == "spread"):
        quad = np.roll(quad, -1, axis=0)
    if flip:
        quad = np.roll(quad, 2, axis=0)
    return quad


def rect_size(quad):
    q = np.asarray(quad, np.float32)
    w = max(np.hypot(*(q[1] - q[0])), np.hypot(*(q[2] - q[3])))
    h = max(np.hypot(*(q[3] - q[0])), np.hypot(*(q[2] - q[1])))
    return int(round(w)), int(round(h))


def rectify(img, quad, size=None):
    q = np.asarray(quad, np.float32)
    w, h = size or rect_size(q)
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], np.float32)
    M = cv2.getPerspectiveTransform(q, dst)
    return cv2.warpPerspective(img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def find_gutter(spread_gray, spread_mask=None, prior=0.5):
    """Column of the gutter in a rectified spread -> (x, method, strength)."""
    h, w = spread_gray.shape
    lo, hi = int((prior - 0.1) * w), int((prior + 0.1) * w)
    prof = spread_gray[int(0.1 * h):int(0.9 * h)].astype(np.float32).mean(0)
    k = max(3, (w // 80) | 1)
    prof = cv2.GaussianBlur(prof.reshape(1, -1), (k, 1), 0).ravel()
    i = lo + int(np.argmin(prof[lo:hi]))
    peak = float(prof[lo:hi].max())
    depth = (peak - float(prof[i])) / max(peak, 1.0)
    if depth > 0.12:
        return i, "shadow", round(depth, 3)
    if spread_mask is not None:
        cols = spread_mask > 0
        has = cols.any(0)
        top = np.where(has, cols.argmax(0), 0).astype(np.float32)
        bot = np.where(has, h - 1 - cols[::-1].argmax(0), h - 1).astype(np.float32)
        notch = cv2.GaussianBlur((top - bot).reshape(1, -1), (k, 1), 0).ravel()  # largest where edges dip in
        j = lo + int(np.argmax(notch[lo:hi]))
        dip = (float(notch[j]) - float(np.median(notch[lo:hi]))) / h
        if dip > 0.006:
            return j, "notch", round(dip, 3)
    if depth > 0.05:
        return i, "shadow", round(depth, 3)
    return int(prior * w), "prior", round(depth, 3)


# ---------------------------------------------------------------- detection

def _fail(reason, **extra):
    d = {"ok": False, "reason": reason, "page_quad": None, "book_quad": None, "gutter": None}
    d.update(extra)
    return d


def detect(img, calib):
    """Find the book. Returns a JSON-friendly dict; quads are canonical
    TL, TR, BR, BL lists of [x, y] pixels of `img`. A full-size frame is
    searched at work size and the answer scaled back up."""
    work, (sx, sy) = work_image(img)
    det = scale_det(_detect(work, calib), sx, sy)
    det["page_quad_mm"] = to_machine(calib, det.get("page_quad"))
    det["book_quad_mm"] = to_machine(calib, det.get("book_quad"))
    return det


def _detect(img, calib):
    H, W = img.shape[:2]
    if img.mean() < 8:
        return _fail("camera sees nothing (frame is dark)")
    layout = calib.get("layout", "spread")
    flip = bool(calib.get("flip", False))
    # Pale wood and the clear cradle walls in daylight can pass for paper:
    # if the usual split gives no clean page outline, split again among the
    # bright pixels only (pages ~180-200 there, plastic ~150, wood ~90-140).
    # Candidate outlines, best first. The strict split (level 1) keeps out
    # pale wood and plastic but can lose part of a page in shade; the box
    # around its blobs still spans the whole book (one page gives the height,
    # the other the width), and pages.fit_pages finds the real edges from the
    # text. The looser masks and the hull fit are fallbacks.
    tries, first_problem = [], None
    masks = {}
    for level in (1, 2, 0):
        pm_l, bm_l = paper_mask(img, calib, min(level, 1))
        if level == 2:  # strict paper plus the text beside it
            pm_l = _with_text(img, _solid(pm_l))
        masks[level] = (pm_l, bm_l, _blobs(_solid(pm_l)) or _blobs(pm_l))
    # a hull fit follows perspective better than a box, so it goes first when
    # it is already nearly rectangular (nothing of a page is missing)
    order = [(1, "square hull"), (0, "square hull"), (1, "box"), (2, "box"), (0, "hull"), (0, "box"),
             (1, "hull"), (2, "hull")]
    ref = calib.get("book")
    chosen = None
    for level, kind in order:
        pm_l, bm_l, blobs_l = masks[level]
        if not blobs_l:
            continue
        if kind == "box":
            q = order_corners(cv2.boxPoints(cv2.minAreaRect(np.vstack(blobs_l).reshape(-1, 2).astype(np.float32))))
        else:
            q = fit_quad(blobs_l)
        q = canonical(np.float32(q), layout, flip)
        prob = quad_problem(q, img.shape)
        if prob is None and kind == "square hull" and corner_error(q) > 6:
            continue
        if prob is None:
            w_, h_ = rect_size(q)
            af = float(cv2.contourArea(q)) / (W * H)
            if layout == "spread" and w_ < h_:
                prob = "outline taller than wide"
            elif ref and not (0.7 < af / ref["area_frac"] < 1.3 and 0.8 < (w_ / float(h_)) / ref["aspect"] < 1.25):
                prob = "outline differs from the calibrated book"
        if prob is None:
            chosen = (q, None, pm_l, bm_l)
            break
        first_problem = first_problem or (q, prob, pm_l, bm_l)
    if chosen is None and first_problem is None:
        return _fail("no paper found")
    quad, bad, pm, bm = chosen or first_problem
    if bad:
        return _fail(bad, page_quad=quad.round(1).tolist())
    book_quad = None
    if bm is not None:
        bb = _blobs(bm & _roi_mask(img.shape, calib), 0.03)
        if bb:
            book_quad = canonical(fit_quad(bb), layout, flip)

    w, h = rect_size(quad)
    area_frac = float(cv2.contourArea(quad)) / (W * H)
    aspect = w / float(max(h, 1))
    det = {"ok": True, "reason": "", "page_quad": quad.round(1).tolist(),
           "book_quad": None if book_quad is None else book_quad.round(1).tolist(),
           "size_px": [w, h], "area_frac": round(area_frac, 4), "aspect": round(aspect, 3)}

    fit = pagefit.fit_pages(img, quad) if layout == "spread" and not calib.get("one_quad") else None
    if fit is not None:
        L, R = np.float32(fit["pages"][0]), np.float32(fit["pages"][1])
        quad2 = np.float32([L[0], R[1], R[2], L[3]])
        if quad_problem(quad2, img.shape) is None:
            quad = quad2
            w, h = rect_size(quad)
            area_frac = float(cv2.contourArea(quad)) / (W * H)
            aspect = w / float(max(h, 1))
            wl, wr = fit["widths"]["left"], fit["widths"]["right"]
            det.update(page_quad=quad.round(1).tolist(), size_px=[w, h], area_frac=round(area_frac, 4),
                       aspect=round(aspect, 3), pages=fit["pages"], gutter=fit["gutter"],
                       gutter_x=int(w * rect_size(L)[0] / float(rect_size(L)[0] + rect_size(R)[0])),
                       gutter_method="pages", gutter_strength=fit["gutter_fit"]["depth"],
                       outer_from=fit["outer_from"], page_widths=[wl, wr])
            det["gutter_frac"] = round(det["gutter_x"] / float(w), 4)
        else:
            fit = None
    if fit is None and layout == "spread":
        spread = rectify(img, quad)
        gray = cv2.cvtColor(spread, cv2.COLOR_BGR2GRAY)
        smask = rectify(pm, quad)
        prior = calib.get("book", {}).get("gutter_frac", 0.5)
        gx, method, strength = find_gutter(gray, smask, prior)
        dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], np.float32)
        Minv = cv2.getPerspectiveTransform(dst, quad)
        g = cv2.perspectiveTransform(np.array([[[gx, 0]], [[gx, h - 1]]], np.float32), Minv)
        det.update(gutter=g.reshape(2, 2).round(1).tolist(), gutter_x=int(gx),
                   gutter_frac=round(gx / float(w), 4), gutter_method=method, gutter_strength=strength)
    elif fit is None:
        det.update(gutter=None, gutter_x=None, gutter_frac=None)

    ref = calib.get("book")
    if ref:
        if not 0.7 < area_frac / ref["area_frac"] < 1.3:
            det.update(ok=False, reason="book size %.0f%% of calibrated (arm in view?)"
                       % (100 * area_frac / ref["area_frac"]))
        elif not 0.8 < aspect / ref["aspect"] < 1.25:
            det.update(ok=False, reason="book shape %.2f, calibrated %.2f" % (aspect, ref["aspect"]))
    elif area_frac < 0.08:
        det.update(ok=False, reason="paper area only %.0f%% of the frame" % (100 * area_frac))
    det["page_quad_mm"] = to_machine(calib, det["page_quad"])
    det["book_quad_mm"] = to_machine(calib, det["book_quad"])
    return det


def crop_pages(img, det, trim=0.01):
    """-> (rectified spread, [left page, right page]) or a single page."""
    spread = rectify(img, det["page_quad"])
    if det.get("pages"):  # each page fitted on its own: crop exactly to it
        return spread, [rectify(img, q) for q in det["pages"]]
    h, w = spread.shape[:2]
    gx = det.get("gutter_x")
    if gx is None:
        return spread, [spread]
    pad = int(trim * w)
    return spread, [spread[:, :max(1, gx - pad)], spread[:, min(w - 1, gx + pad):]]


def _grow(img, quad, left, right, top, bottom):
    """Rectify `quad` with its rectangle grown by these pixel margins (in the
    rectified frame), following the page's perspective out past its edges."""
    q = np.asarray(quad, np.float32)
    w, h = rect_size(q)
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], np.float32)
    Minv = cv2.getPerspectiveTransform(dst, q)
    big = np.array([[-left, -top], [w - 1 + right, -top], [w - 1 + right, h - 1 + bottom],
                    [-left, h - 1 + bottom]], np.float32)
    q2 = cv2.perspectiveTransform(big.reshape(-1, 1, 2), Minv).reshape(-1, 2)
    return rectify(img, q2, (int(round(w + left + right)), int(round(h + top + bottom))))


READ_OUT = 0.06   # page-number crops reach this far (of the page width) past the outer edge
READ_VERT = 0.05  # and this far (of the page height) past the top and bottom edges


def reading_pages(img, det):
    """Page crops for reading the page numbers: each page grown past its top,
    bottom and outer edges. A running head or folio sits right at the edge of
    the page, often outside the body text column, and the fitted edge can land
    inside it; a number cut by the crop is lost. Both pages of a spread are
    the same width, so a page fitted narrower than the other is also widened
    outward to match. The PDF still uses crop_pages."""
    if det.get("pages"):
        quads = [np.float32(q) for q in det["pages"]]
        widths = [rect_size(q)[0] for q in quads]
        wmax = max(widths)
        out = []
        for q, w, side in zip(quads, widths, ("left", "right")):
            h = rect_size(q)[1]
            grow = (wmax - w) + READ_OUT * wmax
            l, r = (grow, 0) if side == "left" else (0, grow)
            out.append(_grow(img, q, l, r, READ_VERT * h, READ_VERT * h))
        return out
    q = np.float32(det["page_quad"])
    w, h = rect_size(q)
    gx = det.get("gutter_x")
    ox, oy = READ_OUT * (w / 2.0 if gx is not None else w), READ_VERT * h
    spread = _grow(img, q, ox, ox, oy, oy)
    if gx is None:
        return [spread]
    g = int(round(gx + ox))
    pad = int(0.01 * w)
    return [spread[:, :max(1, g - pad)], spread[:, min(spread.shape[1] - 1, g + pad):]]


def draw(img, det, extra_lines=(), rotate=False):
    """The detection over the frame, at work size. rotate: turn the picture
    180 degrees (the camera looks at the book from the far side), with the
    overlay moved along and its labels kept upright."""
    view, (sx, sy) = work_image(img)
    if (sx, sy) != (1.0, 1.0):
        det = scale_det(det, 1.0 / sx, 1.0 / sy)
    else:
        view = img.copy()
    h, w = view.shape[:2]
    if rotate:
        view = cv2.rotate(view, cv2.ROTATE_180)

    def pts(q):
        q = np.float32(q).reshape(-1, 2)
        if rotate:
            q = np.float32([w - 1, h - 1]) - q
        return np.int32(q)

    if det.get("book_quad"):
        cv2.polylines(view, [pts(det["book_quad"]).reshape(-1, 1, 2)], True, (255, 128, 0), 2)
    if det.get("page_quad"):
        q = pts(det["page_quad"])
        cv2.polylines(view, [q.reshape(-1, 1, 2)], True, (0, 220, 0) if det["ok"] else (0, 160, 255), 3)
        for name, (x, y) in zip(CORNER_NAMES, q):
            cv2.circle(view, (int(x), int(y)), 7, (0, 0, 255), -1)
            cv2.putText(view, name, (int(x) + 8, int(y) - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    for q in det.get("pages") or ():
        cv2.polylines(view, [pts(q).reshape(-1, 1, 2)], True, (0, 220, 0) if det["ok"] else (0, 160, 255), 2)
    if det.get("gutter"):
        (x0, y0), (x1, y1) = pts(det["gutter"])
        cv2.line(view, (int(x0), int(y0)), (int(x1), int(y1)), (0, 0, 255), 2)
    lines = ["book: ok" if det["ok"] else "book: " + det["reason"]] + list(extra_lines)
    for i, s in enumerate(lines):
        y = 32 + 30 * i
        cv2.putText(view, s, (14, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
        cv2.putText(view, s, (14, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    return view
