"""Setup check: sweeps the camera through a suite of test exposures on the
book in the cradle, picks the settings that make the text clearest, and
reports how good the setup itself is (mount, focus, lighting, background),
with advice and a comparison against the previous run.

  1. reference  auto exposure settles on the scene; the book is found once
                (nothing moves during the sweep, so every trial uses that
                outline even when it is too dark or bright to detect).
  2. white bal. at auto's exposure: the paper should come out grey. First,
                because with the wrong white balance one colour channel
                clips long before the paper is bright.
  3. exposure   gain 0, the camera's distinct exposure steps, upward until
                the paper clips. Gain is added only if nothing clipped and
                the longest exposure is still dark. `full` also tries every
                exposure at gains 32 and 64.
  4. final      the chosen settings, measured and with page numbers read.

Each run is saved in calib/tune/run_NNN/ (report.json, report.html,
contact.jpg, best.jpg) and summarised in calib/tune/history.jsonl.
"""
import json
import os
import time

import cv2
import numpy as np

import book
import pagenum

# The C260 snaps exposure (units of 0.1 ms) to steps: 250..333 all give the
# same picture, as do 417..470. These are its distinct steps (probed
# 2026-11-02); brightness rises at every one.
# 0.1 ms units. The C260 snapped to steps like these; the Arducam takes any
# value 1-5000 (white balance 2800-6500 K; values out of range are clamped).
EXPOSURES = [50, 83, 167, 250, 360, 417, 500, 625, 700, 833, 1000, 1250, 1600, 2000]
WBS = [2800, 3500, 4200, 5000, 5600, 6500]
GAINS_DARK = [16, 32, 64, 96]
FRAME_TIME = 1e4 / 7.5                      # longer exposures drop below 7.5 fps
CLIP = 250


# ---------------------------------------------------------------- measuring

def _page_quads(det):
    if det.get("pages"):
        return [np.float32(q) for q in det["pages"]]
    q = np.float32(det["page_quad"])
    if det.get("gutter"):
        (gx0, gy0), (gx1, gy1) = det["gutter"]
        return [np.float32([q[0], [gx0, gy0], [gx1, gy1], q[3]]),
                np.float32([[gx0, gy0], q[1], q[2], [gx1, gy1]])]
    return [q]


def measure_page(page):
    """Paper, ink, noise, colour and focus of one rectified page crop."""
    h, w = page.shape[:2]
    m = int(0.05 * min(h, w))
    page = page[m:h - m, m:w - m]
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
    bg = cv2.medianBlur(gray, 31)
    diff = bg.astype(np.int16) - gray.astype(np.int16)
    ink = diff > np.maximum(12, 0.15 * bg)
    near_ink = cv2.dilate(ink.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    paper = ~near_ink
    if paper.sum() < 1000:
        return None
    pv = gray[paper]
    out = {"paper": float(np.median(pv)),
           "clip": float((page.max(2) >= CLIP).mean()),
           "noise": float(1.4826 * np.median(np.abs(diff[paper] - np.median(diff[paper])))) + 0.5,
           "even": float(np.percentile(bg, 5) / max(1.0, np.percentile(bg, 95))),
           "ink_frac": float(ink.mean())}
    if ink.sum() > 50:
        out["ink"] = float(np.median(gray[ink]))
        out["contrast"] = out["paper"] - out["ink"]
        out["cnr"] = out["contrast"] / out["noise"]
        gm = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
        # edge steepness per unit of contrast: blur flattens it, exposure doesn't
        out["sharp"] = float(np.percentile(gm[near_ink], 95) / max(1.0, out["contrast"]))
    lab = cv2.cvtColor(page, cv2.COLOR_BGR2LAB).reshape(-1, 3)[paper.ravel()].astype(np.float32)
    a, b = float(np.median(lab[:, 1])) - 128, float(np.median(lab[:, 2])) - 128
    out.update(a=a, b=b, chroma=float(np.hypot(a, b)))
    return out


def measure(img, det):
    """Everything about one frame, using a known book outline."""
    H, W = img.shape[:2]
    res = {"frame_mean": float(img.mean()), "frame_clip": float((img.max(2) >= CLIP).mean())}
    if not det or not det.get("page_quad"):
        return res
    quads = _page_quads(det)
    pages = []
    for q in quads:
        pw, ph = book.rect_size(q)
        dst = np.float32([[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]])
        crop = cv2.warpPerspective(img, cv2.getPerspectiveTransform(q, dst), (pw, ph))
        pages.append(measure_page(crop))
    res["pages"] = pages
    good = [p for p in pages if p]
    if not good:
        return res
    mask = np.zeros((H, W), np.uint8)
    for q in quads:
        cv2.fillConvexPoly(mask, np.int32(q), 255)
    around = cv2.dilate(mask, np.ones((61, 61), np.uint8)) == 0
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    paper = float(np.mean([p["paper"] for p in good]))
    res.update(paper=paper, paper_min=min(p["paper"] for p in good), paper_max=max(p["paper"] for p in good),
               clip=max(p["clip"] for p in good),
               cnr=float(np.mean([p.get("cnr", 0) for p in good])),
               chroma=float(np.mean([p["chroma"] for p in good])))
    if len(good) == 2:
        res["page_balance"] = res["paper_min"] / max(1.0, res["paper_max"])
        res["cast_diff"] = float(np.hypot(good[0]["a"] - good[1]["a"], good[0]["b"] - good[1]["b"]))
    if around.sum() > 1000:
        bgv = gray[around]
        res["bg"] = float(np.median(bgv))
        res["bg_sep"] = (paper - res["bg"]) / max(1.0, paper)   # 1 = black background
        res["bg_texture"] = float(np.std(bgv))
    return res


def _score(m):
    """Exposure trials: clearest text, but never clipped paper."""
    if "cnr" not in m:
        return -1e9
    s = m["cnr"]
    if m["clip"] > 0.003 or m["paper_max"] > 242:
        s -= 1000 * m["clip"] + 2 * max(0, m["paper_max"] - 242) + 5
    if m["paper"] < 110:
        s -= (110 - m["paper"]) / 10.0
    return s


# ---------------------------------------------------------------- sweeping

def _settle(cam, max_frames=15):
    """Reads frames until the brightness stops changing: the camera takes a
    few frames to apply new settings, and a trial must not measure the last."""
    last = None
    steady = 0
    for _ in range(max_frames):
        m = float(cam.frame()[::8, ::8].mean())
        if last is not None and abs(m - last) < max(0.6, 0.005 * last):
            steady += 1
            if steady >= 2:
                return
        else:
            steady = 0
        last = m


def sweep(cam, calib, full=False, log=print):
    """Runs the trials on a live camera. -> (trials, reference detection).
    Each trial: {"settings", "tag", "metrics", "frame"}. The caller owns the
    camera (in the server: hold its lock for the whole sweep).

    White balance goes first, at the exposure auto mode chose: with the wrong
    white balance one colour channel clips long before the paper is bright,
    which would cut the exposure short."""
    trials = []

    def trial(settings, tag):
        cam.apply(settings, settle_frames=1)
        _settle(cam)
        img = cam.still()
        m = measure(img, ref)
        trials.append({"settings": dict(settings), "tag": tag, "metrics": m, "frame": img})
        log("  %-8s exp %4d gain %3d wb %5d  paper %5s  clip %5s  cnr %5s  tint %5s" % (
            tag, settings["exposure"], settings["gain"], settings["wb"],
            "%.0f" % m["paper"] if "paper" in m else "-", "%.2f%%" % (100 * m["clip"]) if "clip" in m else "-",
            "%.1f" % m["cnr"] if "cnr" in m else "-", "%.1f" % m["chroma"] if "chroma" in m else "-"))
        return m

    auto = cam.match_auto(2.5) if hasattr(cam, "match_auto") else (cam.auto(2.5) or cam.settings())
    cam.apply(auto)
    _settle(cam)
    img = cam.still()
    ref = book.detect(img, {k: v for k, v in calib.items() if k not in ("camera",)})
    if not ref["ok"] and ref.get("page_quad") is None:
        ref = None
    trials.append({"settings": auto, "tag": "auto", "metrics": measure(img, ref), "frame": img})
    log("  auto     exp %4d gain %3d wb %5d" % (auto["exposure"], auto["gain"], auto["wb"]))

    # 1. white balance, at auto's exposure
    for w in WBS:
        trial(dict(auto, wb=w), "wb")
    wb_trials = [t for t in trials if t["tag"] == "wb" and "chroma" in t["metrics"]]
    wb = min(wb_trials, key=lambda t: t["metrics"]["chroma"])["settings"]["wb"] if wb_trials else auto["wb"]

    # 2. exposure at gain 0 (least noise), up until the paper clips
    clipped = False
    for g in ([0, 32, 64] if full else [0]):
        for e in EXPOSURES:
            m = trial({"exposure": e, "gain": g, "wb": wb}, "exposure")
            if m.get("clip", m["frame_clip"]) > 0.05:
                clipped = True
                break  # brighter only clips more
    best = max([t for t in trials if t["tag"] == "exposure"], key=lambda t: _score(t["metrics"]))

    # 3. still dark at the longest exposure: add gain
    if not clipped and not full and best["metrics"].get("paper", 255) < 140:
        e = max(x for x in EXPOSURES if x <= FRAME_TIME)
        for g in GAINS_DARK:
            m = trial({"exposure": e, "gain": g, "wb": wb}, "gain")
            if m.get("clip", m["frame_clip"]) > 0.01:
                break
        best = max([t for t in trials if t["tag"] in ("exposure", "gain")], key=lambda t: _score(t["metrics"]))

    trial(dict(best["settings"]), "final")
    return trials, ref


# ---------------------------------------------------------------- report

def _check(name, status, value, advice=""):
    return {"check": name, "status": status, "value": value, "advice": advice}


def checks(final, ref, reading, settings, char_px):
    m = final["metrics"]
    out = []
    if ref is None:
        out.append(_check("Book in view", "fail", "no book found",
                          "Open a book in the cradle, whole spread in view, arm out of the way."))
        return out
    ok = ref.get("ok")
    out.append(_check("Book in view", "pass" if ok else "fail",
                      "found" if ok else ref.get("reason", "?"),
                      "" if ok else "The whole spread must be inside the frame with the arm out of the way."))
    fill = ref.get("area_frac", 0)
    out.append(_check("Book fills the frame", "pass" if fill >= 0.5 else "warn" if fill >= 0.35 else "fail",
                      "%.0f%% of the frame" % (100 * fill),
                      "" if fill >= 0.5 else "Mount the camera lower (or zoom) so the spread fills more of the frame; "
                      "every pixel counts for reading page numbers."))
    if char_px:
        st = "pass" if char_px >= 12 else "warn" if char_px >= 8 else "fail"
        out.append(_check("Text size", st, "letters ~%.0f px tall" % char_px,
                          "" if st == "pass" else "Page numbers are about this size. Under ~10 px they are hard to "
                          "read: bring the camera closer or use a higher-resolution camera."))
    sv = [p["sharp"] for p in m.get("pages") or [] if p and "sharp" in p]
    sharp = float(np.mean(sv)) if sv else None
    if sharp is not None:
        # a step edge blurred by sigma has its steepest Sobel response at
        # 8 C / (sigma sqrt(2 pi)): sigma ~ 3.19 / sharp (thin strokes read a bit low)
        blur = 3.19 / max(sharp, 1e-3)
        st = "pass" if blur <= 0.7 else "warn" if blur <= 1.0 else "fail"
        out.append(_check("Focus", st, "edges blurred by ~%.1f px" % blur,
                          "" if st == "pass" else "Text is soft. The C260 is fixed focus: try a slightly different "
                          "camera height, make sure the lens is clean, and compare runs."))
    if "page_balance" in m:
        b = m["page_balance"]
        st = "pass" if b >= 0.85 else "warn" if b >= 0.7 else "fail"
        out.append(_check("Light: left vs right page", st, "dimmer page at %.0f%% of the brighter" % (100 * b),
                          "" if st == "pass" else "Light the two pages equally: lamps on both sides, block window light."))
    evens = [p["even"] for p in m.get("pages") or [] if p]
    if evens:
        e = min(evens)
        st = "pass" if e >= 0.8 else "warn" if e >= 0.65 else "fail"
        out.append(_check("Light: across each page", st, "darkest part at %.0f%% of the brightest" % (100 * e),
                          "" if st == "pass" else "One side of a page is in shade: diffuse the light or move the lamp "
                          "further away; check for the arm's or camera's shadow."))
    if "cast_diff" in m:
        c = m["cast_diff"]
        st = "pass" if c < 6 else "warn" if c < 12 else "fail"
        out.append(_check("Light colour", st, "pages differ by %.1f in colour (Lab)" % c,
                          "" if st == "pass" else "The pages are lit by different light (daylight on one, lamp on the "
                          "other). Use one kind of light."))
    if "chroma" in m:
        st = "pass" if m["chroma"] < 8 else "warn" if m["chroma"] < 15 else "fail"
        out.append(_check("White balance", st, "paper tint %.1f (Lab chroma)" % m["chroma"],
                          "" if st == "pass" else "Paper isn't grey at any white balance the camera has: the light is "
                          "strongly coloured."))
    clip0 = m.get("clip", 0)
    st = "pass" if clip0 < 0.002 else "warn" if clip0 < 0.01 else "fail"
    out.append(_check("Glare", st, "%.2f%% of the page blown out" % (100 * clip0),
                      "" if st == "pass" else "Bright spots on the page: move lamps off to the sides at a low angle, "
                      "and keep glossy surfaces out of the light path."))
    if "cnr" in m:
        st = "pass" if m["cnr"] >= 12 else "warn" if m["cnr"] >= 7 else "fail"
        out.append(_check("Text contrast", st, "ink-to-paper contrast %.1f x noise" % m["cnr"],
                          "" if st == "pass" else "More light lets the camera use a shorter exposure and no gain: "
                          "less noise, crisper text."))
    if "bg_sep" in m:
        s = m["bg_sep"]
        st = "pass" if s >= 0.5 else "warn" if s >= 0.3 else "fail"
        out.append(_check("Background", st, "%.0f%% darker than the paper%s" % (
            100 * s, ", textured" if m.get("bg_texture", 0) > 20 else ""),
            "" if st == "pass" else "A matte dark background (black felt, black foam board) makes the page "
            "edges unmistakable."))
    if settings["exposure"] > FRAME_TIME:
        out.append(_check("Frame rate", "warn", "exposure %.0f ms" % (settings["exposure"] / 10.0),
                          "Exposure is longer than a frame (133 ms): the live view slows down and the arm must be "
                          "still longer. More light fixes it."))
    if reading is not None:
        L, R = reading.get("left"), reading.get("right")
        srcs = (reading.get("left_src"), reading.get("right_src"))
        st = "pass" if srcs == ("read", "read") else "warn" if L is not None else "fail"
        out.append(_check("Page numbers", st, "%s / %s (%s / %s)" % (L, R, srcs[0], srcs[1]),
                          "" if st == "pass" else "Not every number could be read on this spread; see the text size "
                          "and focus checks."))
    return out


def _thumb(t, best_key):
    img = cv2.resize(t["frame"], (320, 240), interpolation=cv2.INTER_AREA)
    s, m = t["settings"], t["metrics"]
    lines = ["%s e%d g%d wb%d" % (t["tag"], s["exposure"], s["gain"], s["wb"]),
             "paper %s clip %s" % ("%.0f" % m["paper"] if "paper" in m else "-",
                                    "%.1f%%" % (100 * m["clip"]) if "clip" in m else "-"),
             "cnr %s tint %s" % ("%.1f" % m["cnr"] if "cnr" in m else "-",
                                 "%.1f" % m["chroma"] if "chroma" in m else "-")]
    cv2.rectangle(img, (0, 0), (320, 58), (0, 0, 0), -1)
    for i, ln in enumerate(lines):
        cv2.putText(img, ln, (6, 17 + 18 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    if (t["tag"], tuple(sorted(s.items()))) == best_key:
        cv2.rectangle(img, (1, 1), (318, 238), (0, 220, 0), 4)
    return img


def contact_sheet(trials, final, cols=5):
    key = (final["tag"], tuple(sorted(final["settings"].items())))
    th = [_thumb(t, key) for t in trials]
    while len(th) % cols:
        th.append(np.zeros_like(th[0]))
    return np.vstack([np.hstack(th[i:i + cols]) for i in range(0, len(th), cols)])


def _run_dir(root):
    os.makedirs(root, exist_ok=True)
    n = 1 + max([int(d[4:]) for d in os.listdir(root) if d.startswith("run_") and d[4:].isdigit()] or [0])
    path = os.path.join(root, "run_%03d" % n)
    os.makedirs(path)
    return path


def _summary(report):
    m = report["final_metrics"]
    keep = ("paper", "cnr", "chroma", "page_balance", "cast_diff", "bg_sep", "clip")
    s = {k: round(m[k], 3) for k in keep if k in m}
    s.update(run=report["run"], time=report["time"], settings=report["settings"],
             char_px=report.get("char_px"), fill=report.get("fill"),
             sharp=report.get("sharp"), status={c["check"]: c["status"] for c in report["checks"]})
    return s


def report(trials, ref, calib, note=None, read=True):
    """Picks the result, reads page numbers, writes the run folder.
    -> report dict (also saved as report.json)."""
    final = [t for t in trials if t["tag"] == "final"][-1]
    m = final["metrics"]
    char_px, reading, overlay = None, None, final["frame"].copy()
    if ref is not None:
        det = book.detect(final["frame"], {k: v for k, v in calib.items() if k not in ("camera",)})
        use = det if det.get("page_quad") is not None else ref
        _, pages = book.crop_pages(final["frame"], use)
        hs = []
        for p in pages:
            _, ch = pagenum.text_lines(pagenum.flatten(cv2.cvtColor(p, cv2.COLOR_BGR2GRAY)))
            if ch:
                hs.append(ch)
        char_px = float(np.median(hs)) if hs else None
        if read and det.get("ok") and len(pages) == 2:
            import digits
            reading = pagenum.read_spread(pages, ("left", "right"), knn=digits.DigitKNN(calib.get("_dir", ".")))
            reading.pop("_glyphs", None)
        overlay = book.draw(final["frame"], use)
    sharp = None
    if m.get("pages"):
        vals = [p["sharp"] for p in m["pages"] if p and "sharp" in p]
        sharp = round(float(np.mean(vals)), 3) if vals else None
    root = os.path.join(calib.get("_dir", "."), "tune")
    path = _run_dir(root)
    rep = {"run": os.path.basename(path), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "note": note,
           "settings": final["settings"], "auto_settings": trials[0]["settings"],
           "final_metrics": m, "char_px": char_px, "sharp": sharp,
           "fill": ref.get("area_frac") if ref else None,
           "checks": checks(final, ref, reading, final["settings"], char_px),
           "reading": {k: reading.get(k) for k in ("left", "right", "left_src", "right_src")} if reading else None,
           "trials": [{"tag": t["tag"], "settings": t["settings"],
                       "metrics": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in t["metrics"].items()
                                   if k != "pages"}} for t in trials]}
    hist = os.path.join(root, "history.jsonl")
    prev = None
    if os.path.exists(hist):
        with open(hist) as f:
            lines = [ln for ln in f if ln.strip()]
        prev = json.loads(lines[-1]) if lines else None
    rep["previous"] = prev
    cv2.imwrite(os.path.join(path, "contact.jpg"), contact_sheet(trials, final), [cv2.IMWRITE_JPEG_QUALITY, 85])
    cv2.imwrite(os.path.join(path, "best.jpg"), overlay, [cv2.IMWRITE_JPEG_QUALITY, 90])
    cv2.imwrite(os.path.join(path, "best_raw.png"), final["frame"])
    with open(os.path.join(path, "report.json"), "w") as f:
        json.dump(rep, f, indent=1, default=float)
    with open(os.path.join(path, "report.html"), "w") as f:
        f.write(html(rep))
    with open(hist, "a") as f:
        f.write(json.dumps(_summary(rep), default=float) + "\n")
    rep["dir"] = path
    return rep


_COL = {"pass": "#1a7f37", "warn": "#9a6700", "fail": "#cf222e"}


def html(rep, img_prefix=""):
    rows = "".join('<tr><td>%s</td><td style="color:%s;font-weight:600">%s</td><td>%s</td><td>%s</td></tr>' % (
        c["check"], _COL[c["status"]], c["status"], c["value"], c["advice"]) for c in rep["checks"])
    s = rep["settings"]
    prev = rep.get("previous")
    cmp_rows = ""
    if prev:
        cur = _summary(rep)
        for k, label in (("cnr", "text contrast (x noise)"), ("page_balance", "left/right light"),
                         ("cast_diff", "colour difference"), ("bg_sep", "background darkness"),
                         ("chroma", "paper tint"), ("char_px", "letter height px"), ("sharp", "focus (higher is sharper)"),
                         ("fill", "frame fill")):
            if cur.get(k) is not None and prev.get(k) is not None:
                cmp_rows += "<tr><td>%s</td><td>%.2f</td><td>%.2f</td></tr>" % (label, prev[k], cur[k])
        cmp_rows = ("<h3>Compared with %s (%s)</h3><table><tr><th></th><th>before</th><th>now</th></tr>%s</table>"
                    % (prev["run"], prev["time"], cmp_rows))
    return """<!doctype html><html><head><meta charset="utf-8"><title>Setup check %s</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font:14px system-ui,sans-serif;margin:16px;max-width:1700px;color:#222;background:#f6f6f4}
table{border-collapse:collapse;margin:6px 0 14px;background:#fff}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}
img{max-width:100%%;border:1px solid #999}</style></head><body>
<h2>Setup check %s</h2><p>%s%s</p>
<p><b>Chosen:</b> exposure %d (%.1f ms), gain %d, white balance %d K. Auto mode had chosen exposure %d, gain %d, %d K.</p>
<table><tr><th>check</th><th></th><th>measured</th><th>what to do</th></tr>%s</table>%s
<h3>Chosen setting</h3><img src="%sbest.jpg">
<h3>All test exposures</h3><p>Green box: chosen. cnr = ink/paper contrast over noise, tint = paper colour (0 = grey).</p>
<img src="%scontact.jpg"></body></html>""" % (
        rep["run"], rep["run"], rep["time"], (" - " + rep["note"]) if rep.get("note") else "",
        s["exposure"], s["exposure"] / 10.0, s["gain"], s["wb"],
        rep["auto_settings"]["exposure"], rep["auto_settings"]["gain"], rep["auto_settings"]["wb"],
        rows, cmp_rows, img_prefix, img_prefix)


def latest(calib_dir):
    root = os.path.join(calib_dir, "tune")
    runs = sorted(d for d in os.listdir(root) if d.startswith("run_")) if os.path.isdir(root) else []
    return os.path.join(root, runs[-1]) if runs else None
