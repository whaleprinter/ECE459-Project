"""A running session PDF that grows one page at a time.

Standard library only (no Pillow / img2pdf / reportlab on the Jetson). Each
page is appended as a PDF incremental update: the new image, page, page tree
and catalog objects plus a new xref section pointing back at the previous one.
The file is a complete, valid PDF after every append and is never rewritten,
and a crash mid-append is undone on the next open by cutting the file back to
the last good length kept in `<pdf>.state.json`.

Pages carry:
  - the JPEG as captured (DCTDecode, no re-encoding by the PDF),
  - a PDF page label set to the printed page number ("47", "xiv"), so a viewer
    shows the book's numbering,
  - a one-line footer (page number, turn, event, time), red when flagged.
"""
import json
import os
import time

CATALOG, PAGES, FONT, INFO = 1, 2, 3, 4
FOOTER_PT = 16


def _pdf_str(s):
    s = s.encode("latin-1", "replace").decode("latin-1")
    return "(" + s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def _obj(num, body):
    if isinstance(body, str):
        body = body.encode("latin-1")
    return b"%d 0 obj\n" % num + body + b"\nendobj\n"


def _stream(dict_items, data):
    head = "<< %s /Length %d >>\nstream\n" % (dict_items, len(data))
    return head.encode("latin-1") + data + b"\nendstream"


def _label_dict(label):
    """label: {"value": 47, "style": "D"|"r"} or {"prefix": "?"}"""
    if label and label.get("value") is not None:
        return "<< /S /%s /St %d >>" % ("r" if label.get("style") == "r" else "D", label["value"])
    return "<< /P %s >>" % _pdf_str((label or {}).get("prefix", "?"))


class SessionPDF:
    def __init__(self, path, title="Book scan"):
        self.path = path
        self.state_path = path + ".state.json"
        if os.path.exists(self.state_path) and os.path.exists(path):
            with open(self.state_path) as f:
                self.st = json.load(f)
            if os.path.getsize(path) != self.st["length"]:
                with open(path, "r+b") as f:  # drop a half-written append
                    f.truncate(self.st["length"])
        else:
            self.st = {"title": title, "next_obj": 5, "kids": [], "labels": [],
                       "xref": None, "length": 0}

    @property
    def page_count(self):
        return len(self.st["kids"])

    def add_page(self, jpeg, width_px, height_px, label=None, footer="", flag=False,
                 px_per_mm=None, dpi=100):
        st = self.st
        k = 72.0 / 25.4 / px_per_mm if px_per_mm else 72.0 / dpi
        W, H = width_px * k, height_px * k
        fh = FOOTER_PT if footer else 0
        img_n, content_n, page_n = st["next_obj"], st["next_obj"] + 1, st["next_obj"] + 2
        st["next_obj"] += 3

        content = "q %.2f 0 0 %.2f 0 %d cm /Im0 Do Q" % (W, H, fh)
        if footer:
            color = "0.8 0 0 rg" if flag else "0.25 g"
            content += " BT %s /F1 7 Tf 6 5 Td %s Tj ET" % (color, _pdf_str(footer))
        content = content.encode("latin-1")

        objs = []
        if st["length"] == 0:
            now = time.strftime("D:%Y%m%d%H%M%S")
            objs.append((FONT, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                               "/Encoding /WinAnsiEncoding >>"))
            objs.append((INFO, "<< /Title %s /Producer (jetson_vision) /CreationDate (%s) >>"
                               % (_pdf_str(st["title"]), now)))
        objs.append((img_n, _stream("/Type /XObject /Subtype /Image /Width %d /Height %d "
                                    "/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode"
                                    % (width_px, height_px), jpeg)))
        objs.append((content_n, _stream("", content)))
        objs.append((page_n, "<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] "
                             "/Resources << /XObject << /Im0 %d 0 R >> /Font << /F1 %d 0 R >> >> "
                             "/Contents %d 0 R >>" % (PAGES, W, H + fh, img_n, FONT, content_n)))
        st["kids"].append(page_n)
        st["labels"].append(_label_dict(label))
        objs.append((PAGES, "<< /Type /Pages /Count %d /Kids [%s] >>"
                            % (len(st["kids"]), " ".join("%d 0 R" % n for n in st["kids"]))))
        nums = " ".join("%d %s" % (i, d) for i, d in enumerate(st["labels"]))
        objs.append((CATALOG, "<< /Type /Catalog /Pages %d 0 R /PageLabels << /Nums [%s] >> >>"
                              % (PAGES, nums)))
        self._append(objs)
        return self.page_count

    def _append(self, objs):
        st = self.st
        mode = "r+b" if os.path.exists(self.path) and st["length"] else "wb"
        with open(self.path, mode) as f:
            f.seek(st["length"])
            f.truncate()
            pos = st["length"]
            if pos == 0:
                head = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
                f.write(head)
                pos += len(head)
            offsets = {}
            for num, body in objs:
                data = _obj(num, body)
                offsets[num] = pos
                f.write(data)
                pos += len(data)
            xref_pos = pos
            out = [b"xref\n"]
            nums = sorted(offsets)
            if st["xref"] is None:
                nums = [0] + nums
                offsets[0] = None
            i = 0
            while i < len(nums):  # contiguous runs -> subsections
                j = i
                while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                    j += 1
                out.append(b"%d %d\n" % (nums[i], j - i + 1))
                for n in nums[i:j + 1]:
                    out.append(b"0000000000 65535 f \n" if offsets[n] is None
                               else b"%010d 00000 n \n" % offsets[n])
                i = j + 1
            trailer = "trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" % (
                st["next_obj"], CATALOG, INFO,
                "" if st["xref"] is None else " /Prev %d" % st["xref"], xref_pos)
            out.append(trailer.encode("latin-1"))
            f.write(b"".join(out))
            f.flush()
            os.fsync(f.fileno())
            st["xref"] = xref_pos
            st["length"] = f.tell()
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, self.state_path)
