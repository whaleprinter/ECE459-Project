"""Synthetic top-down camera frames of an open book, with ground truth.

Pages are typeset by ImageMagick with real fonts (6x9 in at 200 dpi, 10 pt
numbers), put side by side on a cover, shaded at the gutter, pinched where the
pages curve into the spine, then warped into a 1280x960 desk scene with a
little rotation and perspective, blur, sensor noise and JPEG compression, i.e.
roughly what the C260 should see when the book fills the frame.
"""
import random
import subprocess

import cv2
import numpy as np

FONT = "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"
FONT_SC = "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"
PAGE_W, PAGE_H, MARGIN = 1200, 1800, 150
SCENE = (1280, 960)
STYLES = ("bottom-center", "bottom-outer", "top-outer", "side-outer", "top-center")

WORDS = ("the of and to in a is that was he for it with as his on be at by had not are but from "
         "or have an they which one you were her all she there would their we him been has when who "
         "will more no if out so said what up its about into than them can only other new some could "
         "time these two may then do first any my now such like our over man me even most made after "
         "also did many before must through back years where much your way well down should because "
         "each just those people how too little state good very make world still own see men work long "
         "get here between both life being under never day same another know while last might us great "
         "old year off come since against go came right used take three house morning letter river "
         "window garden evening village silence harbour").split()

_cache = {}


def _magick(args):
    out = subprocess.run(["convert"] + args + ["png:-"], stdout=subprocess.PIPE, check=True).stdout
    return cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_GRAYSCALE)


def set_font(path):
    """Typeset the following pages in another font (held out from digits.py's training)."""
    global FONT
    FONT = path


def label_img(text, pt=28, font=None):
    font = font or FONT
    key = ("label", text, pt, font)
    if key not in _cache:
        _cache[key] = _magick(["-background", "white", "-fill", "black", "-font", font,
                               "-pointsize", str(pt), "label:" + text])
    return _cache[key]


def body_img(seed, height):
    key = ("body", seed, height, FONT)
    if key not in _cache:
        rnd = random.Random(seed)
        paras = []
        for _ in range(18):
            words = [rnd.choice(WORDS) for _ in range(rnd.randint(50, 110))]
            s = " ".join(words)
            paras.append("    " + s[0].upper() + s[1:] + ".")
        img = _magick(["-size", "%dx%d" % (PAGE_W - 2 * MARGIN, height), "-background", "white",
                       "-fill", "black", "-font", FONT, "-pointsize", "30", "-gravity", "NorthWest",
                       "caption:" + "\n".join(paras)])
        _cache[key] = img
    return _cache[key]


def _paste(page, img, x, y):
    h, w = img.shape
    x, y = int(x), int(y)
    region = page[y:y + h, x:x + w]
    np.minimum(region, img[:region.shape[0], :region.shape[1]], out=region)


def make_page(number, side, style, seed, chapter_start=False, roman=False, title="THE SILENT ARCHIVE"):
    page = np.full((PAGE_H, PAGE_W), 255, np.uint8)
    top = MARGIN + 60
    if chapter_start:
        cap = label_img("CHAPTER %d" % (seed % 20 + 1), 46, FONT_SC)
        _paste(page, cap, (PAGE_W - cap.shape[1]) / 2, 420)
        top = 620
    # a few cached tall bodies keep it fast; a per-page offset makes every page different
    body = body_img(seed % 4, 2 * PAGE_H)
    off = (seed * 7919) % (body.shape[0] - PAGE_H)
    off -= off % 38
    _paste(page, body[off:off + PAGE_H - top - MARGIN - 40], MARGIN, top)
    if number is None:
        return page
    text = number if isinstance(number, str) else str(number)
    num = label_img(text, 28)
    outer_x = MARGIN if side == "left" else PAGE_W - MARGIN - num.shape[1]
    if chapter_start and style.startswith("top"):
        style = "bottom-center"  # chapter openers move the number to the foot, or drop it
    if style == "bottom-center":
        _paste(page, num, (PAGE_W - num.shape[1]) / 2, PAGE_H - MARGIN + 30)
    elif style == "bottom-outer":
        _paste(page, num, outer_x, PAGE_H - MARGIN + 30)
    elif style == "top-center":
        _paste(page, num, (PAGE_W - num.shape[1]) / 2, MARGIN - 20)
    elif style == "top-outer":
        head = label_img(title if side == "left" else "A WINTER OF LETTERS", 24)
        hx = PAGE_W - MARGIN - head.shape[1] if side == "left" else MARGIN
        _paste(page, head, hx, MARGIN - 20)
        _paste(page, num, outer_x, MARGIN - 22)
    elif style == "side-outer":
        x = 40 if side == "left" else PAGE_W - 40 - num.shape[1]
        _paste(page, num, x, PAGE_H / 2)
    return page


def make_spread(left_num, style, seed, chapter_left=False, chapter_right=False, roman=False,
                drop_chapter_numbers=False):
    def txt(n):
        if n is None:
            return None
        if roman:
            from pagenum import int_to_roman
            return int_to_roman(n)
        return n
    ln, rn = txt(left_num), txt(left_num + 1)
    if drop_chapter_numbers:
        ln = None if chapter_left else ln
        rn = None if chapter_right else rn
    left = make_page(ln, "left", style, seed * 2, chapter_left)
    right = make_page(rn, "right", style, seed * 2 + 1, chapter_right)
    spread = np.hstack([left, right]).astype(np.float32)
    w = spread.shape[1]
    x = np.arange(w, dtype=np.float32)
    shade = 1 - 0.45 * np.exp(-((x - w / 2.0) ** 2) / (2 * 45.0 ** 2)) \
        - 0.10 * np.exp(-((x - w / 2.0) ** 2) / (2 * 220.0 ** 2))
    spread *= shade[None, :]
    paper = np.array([228, 238, 244], np.float32) / 255.0  # warm off-white (BGR)
    spread = (spread[..., None] * paper[None, None, :]).astype(np.uint8)
    # pinch the page block towards the spine: the notch seen from above
    H = spread.shape[0]
    xs, ys = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(H, dtype=np.float32))
    pinch = 0.035 * np.exp(-np.abs(xs - w / 2.0) / 160.0)
    cy = H / 2.0
    map_y = cy + (ys - cy) / (1 - pinch)
    spread = cv2.remap(spread, xs, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                       borderValue=(0, 0, 0))
    valid = cv2.remap(np.full((H, w), 255, np.uint8), xs, map_y, cv2.INTER_NEAREST,
                      borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return spread, valid


def desk(seed):
    rnd = np.random.RandomState(seed)
    W, H = SCENE
    base = np.array([70, 95, 120], np.float32)  # brown-grey desk (BGR)
    noise = cv2.GaussianBlur(rnd.randn(H, W).astype(np.float32), (0, 0), 6) * 25
    grain = cv2.GaussianBlur(rnd.randn(H, W // 8).astype(np.float32), (0, 0), 2)
    grain = cv2.resize(grain, (W, H)) * 10
    img = base[None, None, :] + (noise + grain)[..., None]
    return np.clip(img, 0, 255).astype(np.uint8)


def scene(spread, valid, seed, background=None, flip=False, cover=(40, 30, 120), width_px=None,
          jitter=1.0):
    """Warp the spread (with a cover around it) into the camera frame.
    Returns (frame, ground truth dict)."""
    rnd = np.random.RandomState(seed)
    W, H = SCENE
    bg = desk(1) if background is None else background.copy()
    sh, sw = spread.shape[:2]
    m = 50  # cover margin in spread pixels
    big = np.zeros((sh + 2 * m, sw + 2 * m, 3), np.uint8)
    big[:] = cover
    mask = np.full(big.shape[:2], 255, np.uint8)
    region = big[m:m + sh, m:m + sw]
    region[valid > 0] = spread[valid > 0]
    bw = width_px or rnd.uniform(1120, 1200)
    s = bw / float(big.shape[1])
    ang = np.deg2rad(rnd.uniform(-4, 4) * jitter)
    cx, cy = W / 2.0 + rnd.uniform(-20, 20) * jitter, H / 2.0 + rnd.uniform(-15, 15) * jitter
    src = np.array([[0, 0], [big.shape[1], 0], [big.shape[1], big.shape[0]], [0, big.shape[0]]], np.float32)
    R = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    dst = ((src - [big.shape[1] / 2.0, big.shape[0] / 2.0]) * s).dot(R.T) + [cx, cy]
    dst += rnd.uniform(-12, 12, dst.shape) * jitter  # perspective: camera not quite square
    if flip:
        dst = np.roll(dst, 2, axis=0)
    M = cv2.getPerspectiveTransform(src, dst.astype(np.float32))
    warped = cv2.warpPerspective(big, M, (W, H), flags=cv2.INTER_AREA)
    wmask = cv2.warpPerspective(mask, M, (W, H), flags=cv2.INTER_LINEAR)
    a = (wmask.astype(np.float32) / 255.0)[..., None]
    frame = (bg * (1 - a) + warped * a)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    vign = 1 - 0.25 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2) * 2
    frame = frame * vign[..., None]
    frame = cv2.GaussianBlur(frame, (0, 0), 0.8)
    frame += rnd.randn(*frame.shape) * 3
    frame = np.clip(frame, 0, 255).astype(np.uint8)
    ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    frame = cv2.imdecode(jpg, cv2.IMREAD_COLOR)
    page_src = np.array([[m, m], [m + sw, m], [m + sw, m + sh], [m, m + sh]], np.float32).reshape(-1, 1, 2)
    gutter_src = np.array([[m + sw / 2.0, m], [m + sw / 2.0, m + sh]], np.float32).reshape(-1, 1, 2)
    gt = {"page_quad": cv2.perspectiveTransform(page_src, M).reshape(-1, 2).tolist(),
          "gutter": cv2.perspectiveTransform(gutter_src, M).reshape(-1, 2).tolist(),
          "px_per_spread_px": s}
    return frame, gt


def empty_frame():
    frame = desk(1).astype(np.float32)
    W, H = SCENE
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    vign = 1 - 0.25 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2) * 2
    frame = cv2.GaussianBlur(frame * vign[..., None], (0, 0), 0.8)
    return np.clip(frame, 0, 255).astype(np.uint8)
