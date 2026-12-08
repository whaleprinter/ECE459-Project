"""A small digit reader for page numbers too small for Tesseract.

At 1280x960 with the book filling the frame, 10 pt numbers are ~9 px tall and
Tesseract drops or misreads many of them. Page numbers are only digits, so:

  glyphs()   splits a short margin line into characters (4x upscale, Otsu,
             connected parts; wide parts are split at their thinnest column)
  feature()  HOG of the glyph centred in a square, plus its aspect ratio
  DigitKNN   k-nearest neighbours over
               - digits rendered in the fonts installed on the Jetson and
                 shrunk to 7-14 px with blur, i.e. camera-sized, and
               - the book's own digits, added whenever the page sequence
                 confirms a reading (learn()), saved next to calib.json.

A line is only reported as a number when every glyph is a confident, close
match and the glyphs share one height (digits are all cap height; words mix
x-height and ascenders).
"""
import glob
import os
import subprocess

import cv2
import numpy as np

UP = 4
FONT_GLOBS = ["/usr/share/fonts/truetype/liberation*/Liberation{Serif,Sans}-{Regular,Bold}.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVu{Serif,Sans}{,-Bold}.ttf",
              "/usr/share/fonts/truetype/freefont/Free{Serif,Sans}{,Bold}.ttf",
              "/usr/share/fonts/truetype/ubuntu/Ubuntu-{R,B}.ttf",
              "/usr/share/fonts/truetype/ttf-bitstream-vera/Vera{,Se}.ttf",
              "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
              "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
              "/Library/Fonts/*.ttf"]
_HOG = cv2.HOGDescriptor((24, 24), (12, 12), (6, 6), (6, 6), 9)


def _expand(pattern):
    if "{" not in pattern:
        return glob.glob(pattern)
    pre, rest = pattern.split("{", 1)
    opts, post = rest.split("}", 1)
    out = []
    for o in opts.split(","):
        out += _expand(pre + o + post)
    return out


def binarize(gray_crop):
    up = cv2.resize(gray_crop, None, fx=UP, fy=UP, interpolation=cv2.INTER_CUBIC)
    _, ink = cv2.threshold(up, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return deslant(ink)


def deslant(ink, min_skew=0.08):
    """Shears italic numbers upright. The slant comes from the ink's second
    moments: in a row of upright digits x and y are uncorrelated, in italics
    the tops lean right. Upright text (the rendered training digits) measures
    ~0 and is left alone."""
    m = cv2.moments(ink, binaryImage=True)
    if m["mu02"] < 1e-6:
        return ink
    skew = m["mu11"] / m["mu02"]
    if abs(skew) < min_skew:
        return ink
    skew = float(np.clip(skew, -0.6, 0.6))
    h, w = ink.shape
    cy = m["m01"] / m["m00"]
    pad = int(abs(skew) * h) + 2
    A = np.float32([[1, -skew, skew * cy + pad], [0, 1, 0]])  # x' = x - skew*(y - cy)
    return cv2.warpAffine(ink, A, (w + 2 * pad, h), flags=cv2.INTER_NEAREST)


def blobs(gray_crop):
    """-> list of (x, y, w, h, mask) ink blobs in upscaled pixels, left to right.
    A blob may hold several touching digits; see split()."""
    ink = binarize(gray_crop)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    parts = [list(stats[i][:4]) + [[i]] for i in range(1, n) if stats[i][4] >= 6 * UP]
    if not parts:
        return []
    hmax = max(p[3] for p in parts)
    parts = [p for p in parts if p[3] >= 0.55 * hmax]  # drop dots, dashes, commas
    parts.sort(key=lambda p: p[0])
    merged = []
    for p in parts:  # a glyph broken in two pieces stacked on top of each other
        if merged:
            q = merged[-1]
            ov = min(q[0] + q[2], p[0] + p[2]) - max(q[0], p[0])
            if ov > 0.5 * min(q[2], p[2]):
                x0, y0 = min(q[0], p[0]), min(q[1], p[1])
                x1, y1 = max(q[0] + q[2], p[0] + p[2]), max(q[1] + q[3], p[1] + p[3])
                merged[-1] = [x0, y0, x1 - x0, y1 - y0, q[4] + p[4]]
                continue
        merged.append(p)
    return [(x, y, w, h, np.isin(lab[y:y + h, x:x + w], ids).astype(np.uint8) * 255)
            for x, y, w, h, ids in merged]


def split(blob, k):
    """Cut a blob into k glyphs at its thinnest columns near the even cuts."""
    x, y, w, h, g = blob
    if k == 1:
        return [blob]
    col = g.sum(0).astype(np.float32)
    cuts = []
    for j in range(1, k):
        c = int(j * w / float(k))
        lo, hi = max(1, c - w // (3 * k)), min(w - 1, c + w // (3 * k))
        cuts.append(lo + int(np.argmin(col[lo:hi])) if hi > lo else c)
    edges = [0] + cuts + [w]
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        sub = g[:, a:b]
        rows = np.where(sub.any(1))[0]
        if b - a < 2 or not len(rows):
            return None
        out.append((x + a, y + rows[0], b - a, rows[-1] - rows[0] + 1, sub[rows[0]:rows[-1] + 1]))
    return out


def glyphs(gray_crop):
    """Blobs split by width alone (used for the rendered training digits)."""
    out = []
    for b in blobs(gray_crop):
        k = max(1, int(round(b[2] / (0.62 * b[3]))))
        out += split(b, k) or [b]
    return out


def feature(g):
    h, w = g.shape
    s = max(h, w)
    sq = np.zeros((s, s), np.uint8)
    sq[(s - h) // 2:(s - h) // 2 + h, (s - w) // 2:(s - w) // 2 + w] = g
    sq = cv2.resize(sq, (24, 24), interpolation=cv2.INTER_AREA)
    f = _HOG.compute(sq).ravel()
    return np.concatenate([f, [2.0 * w / float(h)]]).astype(np.float32)


def _render(font, text, pt=72):
    out = subprocess.run(["convert", "-background", "white", "-fill", "black", "-font", font,
                          "-pointsize", str(pt), "label:" + text, "png:-"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    if not out:
        return None
    return cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_GRAYSCALE)


def synth_samples(seed=0):
    """Camera-sized digits in every installed font. Rendered as the pairs
    00..99 and shrunk together, so touching neighbours get split the same way
    as on a real page."""
    rnd = np.random.RandomState(seed)
    fonts = sorted(set(f for p in FONT_GLOBS for f in _expand(p)))
    text = "\n".join(" ".join("%d%d" % (a, b) for b in range(10)) for a in range(10))
    X, y = [], []
    for font in fonts:
        big = _render(font, text)
        if big is None:
            continue
        n, _, st, _ = cv2.connectedComponentsWithStats((big < 128).astype(np.uint8), connectivity=8)
        comps = sorted([st[i] for i in range(1, n) if st[i][4] > 30], key=lambda s: s[1])
        rows = []
        for c in comps:  # group into the 10 text lines, left to right
            if rows and abs(c[1] + c[3] / 2.0 - rows[-1][0]) < 0.5 * c[3]:
                rows[-1][1].append(c)
            else:
                rows.append([c[1] + c[3] / 2.0, [c]])
        rows = [sorted(r[1], key=lambda s: s[0]) for r in rows]
        if len(rows) != 10 or any(len(r) != 20 for r in rows):
            continue  # a font whose digits are not one piece each
        for a, row in enumerate(rows):
            for b in range(10):
                c1, c2 = row[2 * b], row[2 * b + 1]
                x0, y0 = min(c1[0], c2[0]), min(c1[1], c2[1])
                x1 = max(c1[0] + c1[2], c2[0] + c2[2])
                y1 = max(c1[1] + c1[3], c2[1] + c2[3])
                gh = y1 - y0
                pair = big[max(0, y0 - 8):y1 + 8, max(0, x0 - 8):x1 + 8]
                for H, blur in ((7, 0.7), (9, 0.6), (9, 1.0), (12, 0.8)):
                    sc = H / float(gh)
                    small = cv2.resize(pair, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
                    small = cv2.GaussianBlur(small, (0, 0), blur).astype(np.float32)
                    small = np.clip(small + rnd.randn(*small.shape) * 4, 0, 255).astype(np.uint8)
                    bl = blobs(small)
                    gl = split(bl[0], 2) if len(bl) == 1 else bl if len(bl) == 2 else None
                    if gl:
                        for g, d in zip(gl, (a, b)):
                            X.append(feature(g[4]))
                            y.append(d)
    return np.array(X, np.float32), np.array(y, np.int32), len(fonts)


FONT_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calib", "digits_fonts.npz")
N_PCA = 40
MAX_NEAR_READ = 6.0   # glyphs this close to known digits may name a number
MAX_NEAR_TEST = 9.0   # this close: only tested against the expected number


class DigitKNN:
    """book_dir holds this book's learned digits (next to calib.json); the
    rendered-font set is built once (~1 min) and shared by all books."""

    def __init__(self, book_dir, k=9, font_cache=FONT_CACHE):
        self.k = k
        self.book_path = os.path.join(book_dir, "digits_book.npz")
        if os.path.exists(font_cache):
            z = np.load(font_cache)
            Xf, self.yb, self.mean, self.basis = z["X"], z["y"], z["mean"], z["basis"]
        else:
            X, self.yb, _ = synth_samples()
            self.mean, self.basis = cv2.PCACompute(X, mean=None, maxComponents=N_PCA)
            Xf = cv2.PCAProject(X, self.mean, self.basis)
            os.makedirs(os.path.dirname(font_cache), exist_ok=True)
            np.savez(font_cache, X=Xf, y=self.yb, mean=self.mean, basis=self.basis)
        self.Xb = Xf.astype(np.float32)
        if os.path.exists(self.book_path):
            z = np.load(self.book_path)
            self.Xo, self.yo = list(z["X"]), list(z["y"])
        else:
            self.Xo, self.yo = [], []
        self._train()

    def _train(self):
        X, y = self.Xb, self.yb
        if self.Xo:  # the book's own glyphs count three times
            Xo = np.array(self.Xo, np.float32)
            yo = np.array(self.yo, np.int32)
            X = np.vstack([X] + [Xo] * 3)
            y = np.concatenate([y] + [yo] * 3)
        self.knn = cv2.ml.KNearest_create()
        self.knn.train(X, cv2.ml.ROW_SAMPLE, y.reshape(-1, 1))
        if not hasattr(self, "d_ref"):  # typical neighbour distance within the font set
            _, _, _, d = self.knn.findNearest(self.Xb[::max(1, len(self.Xb) // 300)], 2)
            self.d_ref = float(np.median(d[:, 1]))
        self.n_book = len(self.Xo)

    def _probs(self, gl):
        """-> (P: glyphs x 10 digit probabilities, mean distance, features)"""
        feats = cv2.PCAProject(np.array([feature(g[4]) for g in gl], np.float32), self.mean, self.basis)
        _, _, nb, dist = self.knn.findNearest(feats, self.k)
        P = np.full((len(gl), 10), 0.2, np.float32)
        for i, row in enumerate(nb):
            for lbl in row:
                P[i, int(lbl)] += 1
        P /= P.sum(1, keepdims=True)
        return P, float((dist.min(1) / max(self.d_ref, 1e-6)).mean()), feats

    def read(self, gray_crop):
        """-> {"text", "conf", "P", "feats"} or None. "text" is None when the
        glyphs are digit-like but no digit wins clearly; prob() can still test
        a hypothesis against them. Touching digits: each blob is tried as 1..4
        glyphs and the cut whose pieces look most like digits wins."""
        bl = blobs(gray_crop)
        if not 1 <= len(bl) <= 4:
            return None
        hs = [b[3] for b in bl]
        if max(hs) > 1.3 * min(hs):
            return None  # words mix x-height and ascenders; digits do not
        Ps, feats, worst = [], [], 0.0
        for b in bl:
            guess = b[2] / (0.55 * b[3])
            best = None
            for k in range(1, 5):
                if abs(k - guess) > 1.3:
                    continue
                gl = split(b, k)
                if not gl:
                    continue
                P, near, f = self._probs(gl)
                if best is None or near < best[1]:
                    best = (P, near, f)
            if best is None or best[1] > MAX_NEAR_TEST:
                return None
            worst = max(worst, best[1])
            Ps.append(best[0])
            feats.append(best[2])
        P = np.vstack(Ps)
        if len(P) > 4:
            return None
        top = P.max(1)
        text = "".join(str(int(i)) for i in P.argmax(1))
        if top.min() < 0.45 or (len(text) > 1 and text[0] == "0") or worst > MAX_NEAR_READ:
            text = None
        return {"text": text, "conf": float(np.exp(np.log(top).mean())), "P": P,
                "feats": np.vstack(feats), "near": round(worst, 2)}

    @staticmethod
    def prob(reading, value):
        """Geometric-mean probability that the glyphs spell `value`."""
        s = str(value)
        P = reading["P"]
        if len(s) != len(P):
            return 0.0
        return float(np.exp(np.mean([np.log(P[i, int(c)]) for i, c in enumerate(s)])))

    def learn(self, feats, value):
        s = str(value)
        if feats is None or len(feats) != len(s):
            return False
        self.Xo += [f for f in feats]
        self.yo += [int(c) for c in s]
        self.Xo, self.yo = self.Xo[-600:], self.yo[-600:]
        np.savez(self.book_path, X=np.array(self.Xo, np.float32), y=np.array(self.yo, np.int32))
        self._train()
        return True
