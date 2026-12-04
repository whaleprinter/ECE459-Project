"""Each page of the spread on its own: the gutter as a line, and every page's
top, bottom and outer edge, so crops hold only the top page and not the
page-stack edges beside it or the cover.

Works in the rough spread (book.detect's page quad) rectified with a margin
around it, where the pages are close to upright rectangles:

  ink     text from an adaptive threshold, kept as small components (letters);
          the long thin stripes of the page stack and the gutter are dropped.
  text    each page's text block: robust extents of its letters.
  gutter  in each of many row bands, the darkest column near the middle
          (column medians, so text doesn't count), then a robust line through
          them: the spine is a slanted line, not a fixed column.
  edges   from the text block outward, row by row (or column by column), the
          margin stays smooth and as bright as next to the text. The first
          place it stops (a step in brightness, the stripes of the stack, the
          background) is the page edge. A robust line through those points is
          the edge.
"""
import cv2
import numpy as np

PAD = 0.06          # margin added around the rough quad before searching
STEP = 4            # px between scanned rows / columns


def _ink(gray):
    """Letters: dark relative to the local paper, small and compact."""
    k = max(15, (gray.shape[1] // 40) | 1)
    bg = cv2.medianBlur(gray, k)
    dark = (bg.astype(np.int16) - gray.astype(np.int16)) > 18
    # only on paper: the local ground must be as bright as paper (Otsu)
    dark &= bg > paper_threshold(bg)
    m = dark.astype(np.uint8) * 255
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    w, h = st[:, cv2.CC_STAT_WIDTH], st[:, cv2.CC_STAT_HEIGHT]
    a = st[:, cv2.CC_STAT_AREA]
    keep = (h >= 3) & (h <= 40) & (w <= 80) & (a >= 4) & (np.maximum(w, h) < 6 * np.maximum(1, np.minimum(w, h)))
    keep[0] = False
    return keep[lab], st, keep


def paper_threshold(gray):
    """Brightness that separates paper from what is around it. Otsu, unless
    the darker Otsu class itself splits into two well-apart levels: then one
    page is in shade (darker than the other but far brighter than the
    background) and the lower split is the paper edge."""
    thr, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    low = gray[gray <= thr]
    if low.size > 1000:
        t2, _ = cv2.threshold(low.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        a, b = low[low <= t2], low[low > t2]
        if a.size and b.size and b.mean() - a.mean() > 30 and b.size > 0.1 * gray.size:
            return t2
    return thr


def _robust_line(pts, vertical, tol=3.0, iters=150):
    """Fits x = a*y + b (vertical) or y = a*x + b by RANSAC, so a cluster of
    wrong points (a chapter heading the scan stopped at, a curled corner)
    doesn't drag the line. -> (a, b, inlier_frac) or None."""
    pts = np.asarray(pts, np.float64)
    if len(pts) < 6:
        return None
    u, v = (pts[:, 1], pts[:, 0]) if vertical else (pts[:, 0], pts[:, 1])
    rnd = np.random.RandomState(0)
    best, best_n = None, 0
    for _ in range(iters):
        i, j = rnd.choice(len(u), 2, replace=False)
        if abs(u[j] - u[i]) < 1e-6:
            continue
        a = (v[j] - v[i]) / (u[j] - u[i])
        if abs(a) > 0.5:  # page edges are near the axes after rectifying
            continue
        n = int((np.abs(v - (a * u + v[i] - a * u[i])) < tol).sum())
        if n > best_n:
            best, best_n = (a, v[i] - a * u[i]), n
    if best is None or best_n < 6:
        return None
    keep = np.abs(v - (best[0] * u + best[1])) < tol
    a, b = np.polyfit(u[keep], v[keep], 1)
    return float(a), float(b), float(keep.mean())


def _gutter(gray, ink):
    h, w = gray.shape
    g = gray.astype(np.float32)
    g[ink] = np.nan
    lo, hi = int(0.35 * w), int(0.65 * w)
    pts = []
    band = max(8, h // 40)
    for y0 in range(int(0.08 * h), int(0.92 * h) - band, band):
        col = np.nanmedian(g[y0:y0 + band, lo:hi], axis=0)
        if np.isnan(col).all():
            continue
        col = np.where(np.isnan(col), np.nanmax(col), col)
        col = cv2.GaussianBlur(col.reshape(1, -1).astype(np.float32), (7, 1), 0).ravel()
        i = int(np.argmin(col))
        depth = float(np.median(col) - col[i])
        if depth > 6:
            pts.append((lo + i, y0 + band / 2.0, depth))
    if len(pts) < 6:
        return None
    pts = np.array(pts)
    fit = _robust_line(pts[:, :2], vertical=True)
    if fit is None:
        return None
    a, b, frac = fit
    return {"a": a, "b": b, "inliers": round(frac, 2), "depth": round(float(np.median(pts[:, 2])), 1)}


def _span(hist, gap, frac=0.08):
    """The heaviest run of bins above frac*(95th pct), bridging gaps < `gap`."""
    k = 9
    hs = np.convolve(hist, np.ones(k) / k, "same")
    on = hs > frac * max(1e-6, np.percentile(hs[hs > 0], 95) if (hs > 0).any() else 0)
    idx = np.where(on)[0]
    if not len(idx):
        return None
    runs, a, b = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - b > gap:
            runs.append((a, b))
            a = i
        b = i
    runs.append((a, b))
    return max(runs, key=lambda r: hist[r[0]:r[1] + 1].sum())


def _text_block(ink, x0, x1):
    """The page's text block: the densest span of ink columns and rows inside
    columns x0..x1. Specks along the page stack or past the page edge sit
    apart from it and drop out."""
    x0, x1 = int(max(0, x0)), int(x1)
    sub = ink[:, x0:x1]
    if sub.sum() < 500:
        return None
    cs = _span(sub.sum(0).astype(np.float64), gap=30)
    if cs is None:
        return None
    rs = _span(sub[:, cs[0]:cs[1] + 1].sum(1).astype(np.float64), gap=50)
    if rs is None:
        return None
    # columns again over the chosen rows only
    cs2 = _span(sub[rs[0]:rs[1] + 1].sum(0).astype(np.float64), gap=30) or cs
    return [float(x0 + cs2[0]), float(rs[0]), float(x0 + cs2[1]), float(rs[1])]


def _scan(gray, texture, ink, start, stop, fixed, along_x):
    """Walks from `start` toward `stop` on one row (along_x) or column, and
    returns where the smooth bright margin ends, or None. Letters (a heading,
    a page number) sit on the page, so the walk goes through them."""
    step = 1 if stop > start else -1
    idx = np.arange(int(start), int(stop), step)
    size = gray.shape[1] if along_x else gray.shape[0]
    idx = idx[(idx >= 0) & (idx < size)]  # text reaching the image edge starts the walk outside it
    if len(idx) < 6:
        return None
    if along_x:
        vals, tex, on = gray[fixed, idx].astype(np.float32), texture[fixed, idx], ink[fixed, idx]
    else:
        vals, tex, on = gray[idx, fixed].astype(np.float32), texture[idx, fixed], ink[idx, fixed]
    clear = ~on[:16]
    if clear.sum() < 4:
        return None
    ref = np.median(vals[:16][clear])
    noise = max(2.0, np.median(tex[:16][clear]))
    bad = ((vals < ref - max(14.0, 0.12 * ref)) | (tex > max(6.0, 3.5 * noise))) & ~on
    # the edge is the first run of 3 bad pixels (one bad pixel is noise)...
    run = np.convolve(bad.astype(np.int8), np.ones(3, np.int8), "valid")
    # ...unless it is a printed rule (a column line, the rule under a running
    # head): a thin dark stroke with clean margin-bright paper beyond it. Past
    # a real edge come the page stack's stripes, the cover or shadow.
    thin = max(6, int(0.012 * size))
    beyond = max(16, int(0.03 * size))
    i = 0
    while True:
        hit = np.where(run[i:] >= 3)[0]
        if not len(hit):
            return None
        a = i + hit[0]
        b = a
        while b < len(bad) and bad[b]:
            b += 1
        after = bad[b:b + beyond]
        if b - a <= thin and len(after) == beyond and after.mean() < 0.05:
            i = b
            continue
        return float(idx[a])


def _edge(gray, tex, ink, block, side, inner_from=None, guard=6):
    """Points on one edge of a page found by scanning from the text block
    outward, and the robust line through them."""
    h, w = gray.shape
    x0, y0, x1, y1 = [int(round(v)) for v in block]
    pts = []
    if side in ("left", "right"):
        for y in range(y0, y1, STEP):
            start = x0 - guard if side == "left" else x1 + guard
            stop = 0 if side == "left" else w - 1
            # margins: start beyond the last letter on this row
            e = _scan(gray, tex, ink, start, stop, y, True)
            if e is not None:
                pts.append((e, y))
        fit = _robust_line(pts, vertical=True)
    else:
        lo, hi = x0, x1
        if inner_from is not None:
            lo, hi = inner_from
        for x in range(int(lo), int(hi), STEP):
            start = y0 - guard if side == "top" else y1 + guard
            stop = 0 if side == "top" else h - 1
            e = _scan(gray, tex, ink, start, stop, x, False)
            if e is not None:
                pts.append((x, e))
        fit = _robust_line(pts, vertical=False)
    return fit, pts


def _isect(vline, hline):
    """x = a1*y + b1 meets y = a2*x + b2."""
    a1, b1 = vline[:2]
    a2, b2 = hline[:2]
    y = (a2 * b1 + b2) / (1 - a1 * a2)
    return [a1 * y + b1, y]


def _why(debug, reason):
    if debug is not None:
        debug["fail"] = reason
    return None


def fit_pages(img, quad, debug=None, width_hint=None):
    """quad: rough spread corners TL, TR, BR, BL (canonical). -> dict with
    'pages' (left and right quads in image px), 'gutter' (2 points in image
    px), 'text' blocks, or None when the pages can't be fitted."""
    q = np.asarray(quad, np.float32)
    w = int(max(np.hypot(*(q[1] - q[0])), np.hypot(*(q[2] - q[3]))))
    h = int(max(np.hypot(*(q[3] - q[0])), np.hypot(*(q[2] - q[1]))))
    px, py = int(PAD * w), int(PAD * h)
    W, H = w + 2 * px, h + 2 * py
    dst = np.array([[px, py], [px + w - 1, py], [px + w - 1, py + h - 1], [px, py + h - 1]], np.float32)
    M = cv2.getPerspectiveTransform(q, dst)
    R = cv2.warpPerspective(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    gray = cv2.cvtColor(R, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)

    ink, st, keep = _ink(gray)
    gut = _gutter(gray, ink)
    if debug is not None:
        debug.update(R=R, ink=ink, M=M, out={"text": [], "pages": []})
    if gut is None:
        return _why(debug, "no gutter line")
    gx = lambda y: gut["a"] * y + gut["b"]

    # texture: stripes across the scan direction (stack edges, cover grain)
    gxs = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
    gys = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
    tex_x = cv2.blur(gxs, (1, 9))  # vertical stripes, scanned along rows
    tex_y = cv2.blur(gys, (9, 1))  # horizontal stripes, scanned along columns
    for t in (tex_x, tex_y):
        t[ink] = 0

    inkd = cv2.dilate(ink.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
    mid = gx(H / 2.0)
    out = {"gutter_line": gut, "pages": [], "text": [], "edges": {}}
    for side in ("left", "right"):
        lo, hi = (px * 0.5, mid - 8) if side == "left" else (mid + 8, W - px * 0.5)
        block = _text_block(ink, lo, hi)
        if block is None:
            return _why(debug, "no text on the %s page" % side)
        out["text"].append(block)
        if debug is not None:
            debug["out"] = out
        fo, po = _edge(gray, tex_x, inkd, block, side)
        # top and bottom: scan columns across the text block width only
        cols = (block[0] + 4, block[2] - 4)
        ft, pt = _edge(gray, tex_y, inkd, block, "top", cols)
        fb, pb = _edge(gray, tex_y, inkd, block, "bottom", cols)
        if debug is not None:
            debug.setdefault("points", []).extend(po + pt + pb)
        if fo is None or ft is None or fb is None:
            return _why(debug, "%s page edges: outer %d pts, top %d, bottom %d"
                        % (side, len(po), len(pt), len(pb)))
        out["edges"][side] = {"outer": list(fo), "top": ft, "bottom": fb, "_block": block, "_cols": cols}

    # Both pages are the same width. A missed outer edge always lands too far
    # out (on the page stack or the cover), so the narrower page is right.
    ym = H / 2.0
    E = out["edges"]
    width = {"left": gx(ym) - (E["left"]["outer"][0] * ym + E["left"]["outer"][1]),
             "right": (E["right"]["outer"][0] * ym + E["right"]["outer"][1]) - gx(ym)}
    target = width_hint or min(width.values())
    out["widths"] = {k: round(v, 1) for k, v in width.items()}
    for side, blk in zip(("left", "right"), out["text"]):
        if width[side] > target * 1.02:
            sign = -1 if side == "left" else 1
            a = E[side]["outer"][0]
            x_new = gx(ym) + sign * target
            # never inside the text block
            x_new = min(x_new, blk[0] - 2) if side == "left" else max(x_new, blk[2] + 2)
            E[side]["outer"] = [a, x_new - a * ym, E[side]["outer"][2]]
            E[side]["outer_from"] = "other page's width"

    # Top and bottom: the two pages' edges meet at the gutter. A scan that
    # stopped early on a page (a figure's lines below the text are not
    # letters) leaves that page short, so when they disagree the edge that
    # makes the page taller is right. The short page is scanned again from
    # just inside where that edge says its own should be; if that fails too,
    # it takes the other page's line.
    yat = lambda f, x: f[0] * x + f[1]
    heights = [yat(E[s]["bottom"], gx(ym)) - yat(E[s]["top"], gx(ym)) for s in ("left", "right")]
    tol = 0.03 * max(heights)
    for edge in ("top", "bottom"):
        x = gx(yat(E["left"][edge], gx(ym)))
        yl, yr = yat(E["left"][edge], x), yat(E["right"][edge], x)
        if abs(yl - yr) <= tol:
            continue
        further = (yl < yr) if edge == "top" else (yl > yr)
        good, bad = ("left", "right") if further else ("right", "left")
        blk, cols = list(E[bad]["_block"]), E[bad]["_cols"]
        xs = np.linspace(cols[0], cols[1], 5)
        pred = [yat(E[good][edge], xx) for xx in xs]
        margin = 2.0 * tol
        if edge == "bottom":
            blk[3] = max(blk[3], min(pred) - margin)
        else:
            blk[1] = min(blk[1], max(pred) + margin)
        f, pts = _edge(gray, tex_y, inkd, blk, edge, cols)
        if f is not None and abs(yat(f, x) - yat(E[good][edge], x)) <= tol:
            E[bad][edge] = f
            E[bad][edge + "_from"] = "rescanned near the other page's edge"
        else:
            E[bad][edge] = list(E[good][edge])
            E[bad][edge + "_from"] = "other page's %s edge" % edge

    g = (gut["a"], gut["b"])
    for side in ("left", "right"):
        fo, ft, fb = E[side]["outer"], E[side]["top"], E[side]["bottom"]
        if side == "left":
            corners = [_isect(fo, ft), _isect(g, ft), _isect(g, fb), _isect(fo, fb)]
        else:
            corners = [_isect(g, ft), _isect(fo, ft), _isect(fo, fb), _isect(g, fb)]
        out["pages"].append(corners)

    Minv = np.linalg.inv(M)
    back = lambda pts: cv2.perspectiveTransform(np.array(pts, np.float32).reshape(-1, 1, 2), Minv).reshape(-1, 2)
    gtop, gbot = min(p[1][1] for p in out["pages"]), max(p[2][1] for p in out["pages"])
    res = {"pages": [back(p).round(1).tolist() for p in out["pages"]],
           "gutter": back([[gx(gtop), gtop], [gx(gbot), gbot]]).round(1).tolist(),
           "gutter_fit": gut, "widths": out["widths"],
           "outer_from": {k: E[k].get("outer_from", "edge") for k in E}}
    return res


def draw_debug(debug):
    R = debug["R"].copy()
    R[debug["ink"]] = (0, 0, 255)
    for x, y in debug.get("points", []):
        cv2.circle(R, (int(x), int(y)), 2, (0, 200, 255), -1)
    out = debug["out"]
    for b in out["text"]:
        cv2.rectangle(R, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), (255, 0, 255), 1)
    for p in out["pages"]:
        cv2.polylines(R, [np.int32(p).reshape(-1, 1, 2)], True, (0, 220, 0), 2)
    return R
