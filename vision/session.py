"""One reading session: every capture is detected, cropped, read, tracked,
appended to the session PDF and logged.

sessions/<name>/
  raw/turn_0003.jpg     full camera frame of each capture
  pages/0005_p47.jpg    each cropped page, numbered by its PDF page
  session.pdf           the running PDF (+ session.pdf.state.json)
  log.jsonl             one JSON record per capture
  state.json            tracker state, so a session survives restarts

The arm host is expected to call `Session.capture(frame, expected_sheets=1)`
after each turn has settled (expected_sheets=0 for the first capture).
"""
import json
import os
import subprocess
import time

import cv2

import book
import digits
import pagenum
from pdfout import SessionPDF

SAME_PAGE = 0.93       # similarity above this = the same page is still showing
DUPLICATE_KINDS = ("no_turn", "same")
FLAG_KINDS = ("extra", "backward", "suspect", "no_turn", "short", "no_book")


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


class Session:
    def __init__(self, root, calib, name=None, first_page=None, last_page=None):
        name = name or time.strftime("%Y%m%d-%H%M%S")
        self.dir = os.path.join(root, name)
        self.calib = calib
        for sub in ("raw", "pages"):
            os.makedirs(os.path.join(self.dir, sub), exist_ok=True)
        self.state_path = os.path.join(self.dir, "state.json")
        if os.path.exists(self.state_path):
            with open(self.state_path) as f:
                self.st = json.load(f)
        else:
            self.st = {"name": name, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "turn": 0, "tracker": None, "prior": {}, "prev_pages": None,
                       "first_page": first_page, "last_page": last_page}
        self.tracker = pagenum.PageTracker(self.st["tracker"])
        start = self.st.get("first_page")
        if self.st["turn"] == 0 and start:
            self.tracker.start_at(start - start % 2)  # the left page of that spread
        self.prior = pagenum.PositionPrior(self.st["prior"])
        self.pdf = SessionPDF(os.path.join(self.dir, "session.pdf"), title="Scan " + name)
        self.knn = digits.DigitKNN(calib.get("_dir", self.dir))

    @property
    def name(self):
        return self.st["name"]

    def capture(self, frame, expected_sheets=None, force_pdf=False):
        st = self.st
        turn = st["turn"]
        if expected_sheets is None:
            expected_sheets = 0 if turn == 0 else 1
        t0 = time.time()
        raw_name = "raw/turn_%04d.jpg" % turn
        cv2.imwrite(os.path.join(self.dir, raw_name), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
        rec = {"turn": turn, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "raw": raw_name,
               "expected_sheets": expected_sheets}

        det = book.detect(frame, self.calib)
        rec["book"] = {k: det.get(k) for k in ("ok", "reason", "page_quad", "book_quad", "gutter",
                                               "gutter_method", "page_quad_mm")}
        if not det["ok"]:
            rec.update(kind="no_book", pdf_pages=[])
            return self._done(rec, t0)

        spread, pages = book.crop_pages(frame, det)
        sides = ("left", "right") if len(pages) == 2 else ("single",)
        expected = self.tracker.expected_left(expected_sheets)
        reading = pagenum.read_spread(book.reading_pages(frame, det), sides, self.prior.as_prior(), expected, knn=self.knn,
                                      cold=expected is None)
        ev = self.tracker.update(reading, expected_sheets)
        if ev["kind"] == "ok" and ev.get("left_now") is not None:
            # the page sequence confirms these numbers: learn this book's digits
            learned = 0
            for i in range(len(pages)):
                feats = reading.get("_glyphs", {}).get((i, ev["left_now"] + i))
                learned += self.knn.learn(feats, ev["left_now"] + i)
            ev["digits_learned"] = learned

        # Picture check: the same page still showing means no turn, whatever OCR says.
        prev = st.get("prev_pages")
        if prev and turn > 0:
            old = cv2.imread(os.path.join(self.dir, prev[-1]))
            if old is not None:
                ev["similarity"] = round(pagenum.similarity(old, pages[-1]), 3)
                if ev["similarity"] > SAME_PAGE and expected_sheets > 0 and ev["kind"] != "no_turn":
                    if ev["kind"] in ("unread", "suspect") and self.tracker.s["last"] is not None:
                        self.tracker.s["last"] -= 2 * expected_sheets  # undo the assumed turn
                        ev["left_now"] = self.tracker.s["last"]
                        if "pages_from_start" in ev:
                            ev["pages_from_start"] -= 2 * expected_sheets
                            ev["sheets_from_start"] -= expected_sheets
                        ev.update(kind="no_turn", note="number not read, page image unchanged")
                    else:
                        ev["warning"] = "page image barely changed"

        if reading.get("left_src") == "read" and reading.get("right_src") == "read":
            self.prior.add("left", reading.get("left_key"))
            self.prior.add("right", reading.get("right_key"))
        elif reading.get("confidence", 0) >= 1.0 and len(sides) == 1:
            self.prior.add("single", reading.get("left_key"))

        rec.update(kind=ev["kind"], event=ev,
                   reading={k: reading.get(k) for k in ("left", "right", "left_src", "right_src",
                                                         "style", "confidence", "guesses", "match_margin")},
                   candidates=reading.get("candidates", [])[:12])
        self._position(rec, ev)

        rec["pdf_pages"] = []
        if force_pdf or turn == 0 or ev["kind"] not in DUPLICATE_KINDS:
            left_now = ev.get("left_now")
            names = []
            for i, (page, side) in enumerate(zip(pages, sides)):
                value = None if left_now is None else left_now + i
                lab = {"value": value, "style": reading.get("style", "D")} if value is not None \
                    else {"prefix": "?t%d%s-" % (turn, side[0].upper())}
                src = reading.get("%s_src" % ("left" if i == 0 else "right")) or ev.get("left_src")
                shown = pagenum.label(value, reading.get("style", "D"))
                if src not in ("read", "matched"):
                    shown += "?"
                footer = "p. %s  |  turn %d  |  %s  |  %s" % (shown, turn, self._describe(ev), rec["time"])
                ok, jpg = cv2.imencode(".jpg", page, [cv2.IMWRITE_JPEG_QUALITY, 88])
                n = self.pdf.add_page(jpg.tobytes(), page.shape[1], page.shape[0], label=lab,
                                      footer=footer, flag=ev["kind"] in FLAG_KINDS,
                                      px_per_mm=self.calib.get("px_per_mm"))
                fname = "pages/%04d_p%s.jpg" % (n, shown.replace("?", "x"))
                with open(os.path.join(self.dir, fname), "wb") as f:
                    f.write(jpg.tobytes())
                names.append(fname)
                rec["pdf_pages"].append(n)
            st["prev_pages"] = names
        return self._done(rec, t0)

    def _position(self, rec, ev):
        fp, lp = self.st.get("first_page"), self.st.get("last_page")
        now = ev.get("left_now")
        if now is not None and fp is not None and lp is not None and lp > fp:
            rec["fraction_read"] = round(min(1.0, max(0.0, (now - fp) / float(lp - fp))), 4)

    @staticmethod
    def _describe(ev):
        k = ev["kind"]
        if k == "ok":
            return "turned %g sheet%s ok" % (ev["expected_sheets"], "" if ev["expected_sheets"] == 1 else "s")
        if k == "extra":
            return "TURNED %g SHEETS, %g EXTRA - pages %s not scanned" % (
                ev["sheets"], ev["extra_sheets"], ",".join(str(p) for p in ev["missing_pages"]))
        if k == "no_turn":
            return "NO TURN"
        if k == "backward":
            return "WENT BACK %g sheets" % -ev["sheets"]
        if k == "short":
            return "turned %g of %g sheets" % (ev["sheets"], ev["expected_sheets"])
        if k == "suspect":
            return "number misread? " + ev.get("note", "")
        if k == "reanchored":
            return "page count corrected: " + ev.get("note", "")
        if k == "unread":
            return "number not read, " + ev.get("note", "")
        return k

    def _done(self, rec, t0):
        rec["seconds"] = round(time.time() - t0, 2)
        self.st["turn"] += 1
        self.st["tracker"] = self.tracker.s
        self.st["prior"] = self.prior.counts
        self.st["pdf_page_count"] = self.pdf.page_count
        self.st["last_record"] = {k: rec.get(k) for k in ("turn", "kind", "time", "pdf_pages")}
        with open(os.path.join(self.dir, "log.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")
        _write_json(self.state_path, self.st)
        return rec

    def status(self):
        t = self.tracker.s
        out = {"name": self.name, "dir": self.dir, "captures": self.st["turn"],
               "pdf_pages": self.pdf.page_count, "start_page": t["start"], "left_page_now": t["last"],
               "left_page_src": t["last_src"], "last": self.st.get("last_record")}
        if t["start"] is not None and t["last"] is not None:
            out["pages_from_start"] = t["last"] - t["start"]
        return out

    def finish(self, ocr=False):
        """Writes summary.json; with ocr=True also a searchable session_ocr.pdf
        (Tesseract over every cropped page; slow: a few seconds per page)."""
        events = []
        with open(os.path.join(self.dir, "log.jsonl")) as f:
            for line in f:
                r = json.loads(line)
                if r.get("kind") in FLAG_KINDS + ("unread",):
                    events.append({"turn": r["turn"], "kind": r["kind"], "event": r.get("event")})
        summary = dict(self.status(), problems=events)
        if ocr:
            pages = sorted(os.listdir(os.path.join(self.dir, "pages")))
            lst = os.path.join(self.dir, "pages.txt")
            with open(lst, "w") as f:
                f.write("\n".join(os.path.join(self.dir, "pages", p) for p in pages) + "\n")
            subprocess.run(["tesseract", lst, os.path.join(self.dir, "session_ocr"), "pdf"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            summary["ocr_pdf"] = os.path.join(self.dir, "session_ocr.pdf")
        _write_json(os.path.join(self.dir, "summary.json"), summary)
        return summary
