"""Finished scans: what the Results view reads, and corrections to them.

The running session.pdf is never touched. A correction (a page number or a
rescanned page) goes in corrections.json, keyed by PDF page, because page file
names hold the old number. rebuild() writes a new session_corrected.pdf from
the saved pages.
"""
import json
import os
import re
import time

from pdfout import SessionPDF

SERVED = ("session.pdf", "session_corrected.pdf", "session_ocr.pdf", "log.jsonl", "summary.json")
PAGE_RE = re.compile(r"^(\d{4})_p(.+)\.jpg$")


def _dir(root, name):
    if not name or name != os.path.basename(name) or name.startswith("."):
        raise ValueError("bad session name")
    d = os.path.join(root, name)
    if not os.path.isdir(d):
        raise ValueError("no session called " + name)
    return d


def _log(d):
    path = os.path.join(d, "log.jsonl")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def _corrections(d):
    path = os.path.join(d, "corrections.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


def _save_corrections(d, c):
    path = os.path.join(d, "corrections.json")
    with open(path + ".tmp", "w") as f:
        json.dump(c, f, indent=1)
    os.replace(path + ".tmp", path)


def _pages(d):
    """[(pdf page, label as printed in the file name, file name)]"""
    out = []
    folder = os.path.join(d, "pages")
    for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        m = PAGE_RE.match(fn)
        if m:
            out.append((int(m.group(1)), m.group(2).replace("x", "?"), fn))
    return out


def list_sessions(root):
    out = []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        d = os.path.join(root, name)
        if not os.path.isdir(d):
            continue
        out.append({"name": name, "pages": len(_pages(d)), "captures": len(_log(d)),
                    "modified": os.path.getmtime(d)})
    out.sort(key=lambda s: -s["modified"])
    return out


def detail(root, name):
    d = _dir(root, name)
    log = _log(d)
    fixes = _corrections(d)
    by_page = {}
    for rec in log:
        for i, n in enumerate(rec.get("pdf_pages") or []):
            by_page[n] = (rec, i)
    pages = []
    for n, label, fn in _pages(d):
        rec, side = by_page.get(n, ({}, 0))
        reading = rec.get("reading") or {}
        ev = rec.get("event") or {}
        fix = fixes.get(str(n)) or {}
        pages.append({"pdf": n, "label": label, "file": "pages/" + fn, "side": side, "turn": rec.get("turn"),
                      "kind": rec.get("kind"), "note": ev.get("note") or ev.get("warning"),
                      "source": reading.get("left_src" if side == 0 else "right_src"),
                      "guesses": [g.get("left") for g in reading.get("guesses") or []],
                      "seconds": rec.get("seconds"), "time": rec.get("time"), "raw": rec.get("raw"),
                      "value": fix.get("value"), "rescan": fix.get("rescan")})
    return {"name": name, "pages": pages, "captures": len(log),
            "log": [{"turn": r.get("turn"), "kind": r.get("kind"), "time": r.get("time"), "seconds": r.get("seconds"),
                     "pdf_pages": r.get("pdf_pages"), "note": (r.get("event") or {}).get("note")} for r in log],
            "files": [f for f in SERVED if os.path.exists(os.path.join(d, f))],
            "corrections": len(fixes)}


def file_path(root, name, sub):
    """The file behind a URL, only from the places a session keeps results."""
    d = _dir(root, name)
    parts = sub.split("/")
    ok = (len(parts) == 1 and parts[0] in SERVED) or (
        len(parts) == 2 and parts[0] in ("pages", "raw", "rescans") and parts[1] == os.path.basename(parts[1])
        and not parts[1].startswith("."))
    path = os.path.join(d, *parts)
    if not ok or not os.path.isfile(path):
        raise ValueError("no such file")
    return path


def correct(root, name, pdf_page, value):
    d = _dir(root, name)
    if int(pdf_page) not in [p[0] for p in _pages(d)]:
        raise ValueError("no PDF page %s" % pdf_page)
    c = _corrections(d)
    entry = c.setdefault(str(int(pdf_page)), {})
    text = str(value).strip() if value is not None else ""
    if text:
        entry["value"] = text
    else:
        entry.pop("value", None)
        if not entry:
            c.pop(str(int(pdf_page)))
    _save_corrections(d, c)
    return {"ok": True, "corrections": len(c)}


def rescan(root, name, pdf_page, pages_now):
    """pages_now: the crops of the spread showing now. The book must be open at
    this page. Keeps the old crop; the new one is used by the next rebuild."""
    d = _dir(root, name)
    n = int(pdf_page)
    side = 0
    for rec in _log(d):
        if n in (rec.get("pdf_pages") or []):
            side = rec["pdf_pages"].index(n)
    if side >= len(pages_now):
        raise ValueError("the camera does not show that side of the book")
    import cv2
    folder = os.path.join(d, "rescans")
    os.makedirs(folder, exist_ok=True)
    fn = "%04d.jpg" % n
    cv2.imwrite(os.path.join(folder, fn), pages_now[side], [cv2.IMWRITE_JPEG_QUALITY, 88])
    c = _corrections(d)
    c.setdefault(str(n), {})["rescan"] = "rescans/" + fn
    _save_corrections(d, c)
    return {"ok": True, "file": "rescans/" + fn, "corrections": len(c)}


def rebuild(root, name, px_per_mm=None):
    """A new PDF from the saved pages. The running PDF is left alone."""
    import cv2
    d = _dir(root, name)
    fixes = _corrections(d)
    tmp = os.path.join(d, ".corrected_tmp.pdf")
    for old in (tmp, tmp + ".state.json"):
        if os.path.exists(old):
            os.remove(old)
    pdf = SessionPDF(tmp, title="Scan %s, corrected" % name)
    for n, label, fn in _pages(d):
        fix = fixes.get(str(n)) or {}
        path = os.path.join(d, fix.get("rescan") or "pages/" + fn)
        with open(path, "rb") as f:
            jpg = f.read()
        img = cv2.imread(path)
        shown = fix.get("value") or label
        digits = str(shown).rstrip("?")
        lab = {"value": int(digits), "style": "D"} if digits.isdigit() else {"prefix": str(shown) + "-"}
        pdf.add_page(jpg, img.shape[1], img.shape[0], label=lab,
                     footer="p. %s  |  PDF page %d  |  %s" % (shown, n, "corrected" if fix else "as scanned"),
                     flag=False, px_per_mm=px_per_mm)
    os.replace(tmp, os.path.join(d, "session_corrected.pdf"))
    os.remove(tmp + ".state.json")
    return {"ok": True, "file": "session_corrected.pdf", "pages": pdf.page_count,
            "time": time.strftime("%Y-%m-%d %H:%M:%S")}
