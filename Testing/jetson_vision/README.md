# jetson_vision: the overhead book camera

Finds the open book, reads its page numbers wherever they are printed, tracks how many sheets each turn really moved, and appends each cropped page to a running PDF for the session. It runs on the Jetson (Python 3.6, OpenCV 4.1.1, Tesseract 4.0-beta CLI) and needs nothing installed beyond what is already there.

## What is on the Jetson (surveyed 2026-10-30)

| Item | State |
|---|---|
| Camera | Logitech C260 (`046d:081a`) on `/dev/video0`, max **1280x960**. Open it with `cv2.CAP_V4L2`: the default GStreamer backend fails on any resolution change. YUYV at 1280x960 runs at 7.5 fps and gives clean stills. MJPEG runs at 15 fps but prints "Corrupt JPEG data" on most frames. |
| OCR | `tesseract` 4.0.0-beta.1 with `eng` and `osd`, CLI only (no pytesseract, no pip). About 0.9 s per call, most of it loading the model. LSTM only, and `tessedit_char_whitelist` is ignored. |
| Python | 3.6.9, numpy 1.13.3, OpenCV 4.1.1 (CUDA build), scipy 0.19. No Pillow, img2pdf or reportlab. |
| Tools | ImageMagick `convert`, poppler (`pdfinfo`, `pdftoppm`, `pdfunite`), ghostscript |
| Earlier code | `~/page_detect.py`, `~/page_detect_1.py`: Canny contour plus OCR in a fixed box through pytesseract (not installed, so it never read anything). Kept for reference. |
| Disk | ~1.3 GB free: a capture costs ~0.4 MB (raw frame plus two page crops) |
| Clock | **Wrong** (reads 2023-03-02). The PDF footers and logs use it. Set it with `sudo date -s ...` or enable NTP when the Jetson has a network. |

## Files

| File | Does |
|---|---|
| `camera.py` | V4L2 capture, fresh averaged stills |
| `book.py` | book and page-block detection, corners, gutter, rectified crops, calibration, optional pixel-to-mm homography |
| `pagenum.py` | page-number candidates, one batched Tesseract call per spread, joint left/right decoding, orientation, `PageTracker` |
| `digits.py` | small digit reader (HOG + kNN) for numbers too small for Tesseract; learns the book's own digits |
| `pdfout.py` | append-only session PDF (incremental updates, page labels, footers) |
| `session.py` | capture, detect, crop, read, track, append to the PDF, log |
| `bookcam.py` | CLI and the live web page; `selftest` |
| `synth.py` | synthetic top-down book frames with ground truth, for `selftest` |

Copy to the Jetson from the repo root:

```bash
scp Testing/jetson_vision/*.py lalitha@192.168.55.1:vision/
```

## Once the camera is mounted

1. Start the live page and aim and focus the camera (the C260 is fixed focus). The book should fill as much of the frame as it can; see "Resolution" below.
   ```bash
   ssh lalitha@192.168.55.1 'cd ~/vision && (setsid nohup python3 -u bookcam.py serve > ~/vision/serve.log 2>&1 < /dev/null &)'
   ```
   Open http://192.168.55.1:8001. The overlay draws the page block (green), the cover (blue), the gutter (red) and the corners TL/TR/BR/BL.
2. **Background**: empty cradle, no book, arm out of view, then press "1. Background".
3. **Book**: book open and flat, arm out of view, then press "2. Book". Optionally give the spread width in mm first so PDF pages come out at true size and corners can be scaled. Calibration learns:
   - the paper colour (Lab), so cream or grey paper works,
   - the book's size and shape in the frame (later frames that differ by more than 30%, such as the arm in view, are rejected rather than misread),
   - the search area around the book,
   - the gutter position,
   - which way up the book is (from the ascender/descender balance of the text; Tesseract's confidence can't tell upside-down pages apart).

   Run it again whenever the camera or cradle moves, or for a new book.
4. The first session builds the digit reader's font set once (~25 s) and caches it in `calib/digits_fonts.npz`.

Stop the page (it holds the camera) with:

```bash
ssh lalitha@192.168.55.1 'pkill -f "[b]ookcam.py serve"'
```

## A session

From the page (Start, Capture turn, Finish) or from the command line:

```bash
python3 bookcam.py session start mybook --first 1 --last 320
python3 bookcam.py session turn
python3 bookcam.py session turn --sheets 1
python3 bookcam.py session finish
```

The first `session start` command names the session; `--first`/`--last` (optional) give the fraction read. The first `turn` is the starting spread. Every later `turn` is called after the arm turns and the page settles. `session finish --ocr` also writes a searchable `session_ocr.pdf`; it takes a few seconds per page.

From the arm host (Python):

```python
import sys; sys.path.insert(0, "/home/lalitha/vision")
import book, camera, session
cal = book.load_calib("/home/lalitha/vision/calib/calib.json")
cam = camera.Camera()
s = session.Session("/home/lalitha/vision/sessions", cal, "mybook")
rec = s.capture(cam.still(), expected_sheets=0)   # starting spread
rec = s.capture(cam.still(), expected_sheets=1)   # after each turn
rec["kind"]        # start | ok | extra | no_turn | backward | short | unread | suspect | reanchored | no_book
rec["event"]       # sheets, extra_sheets, missing_pages, pages_from_start, left_now, ...
rec["book"]        # page_quad / book_quad / gutter in pixels, page_quad_mm if calibrated
```

Each session folder holds `session.pdf`, `log.jsonl` (one record per capture), `raw/` full frames, `pages/` crops, and `state.json` (a session survives restarts).

Other commands: `snap`, `detect [--image f.jpg]`, `read [--image f.jpg]`. Any command that takes a frame accepts `--image` instead of the camera. Only one program can hold the camera, so stop `serve` before using the camera from the command line.

## How it works

**Book edges.** The paper mask comes from the learned paper colour (or "bright and unsaturated" before calibration), limited to pixels that differ from the empty-cradle background. Its blobs (one per page when the gutter shadow splits them) are merged. Their hull is cut to 4 corners, and each side is refitted to the outline with a robust line fit, so corners land between bowed page edges. The corners are ordered so the rectified spread is landscape and upright. The gutter is the darkest column near the middle (the spine shadow), or failing that the notch where the curved pages dip into the spine. The page block is warped to a rectangle and split at the gutter.

**Page numbers, wherever they are.**
1. On each page, text lines are found from connected ink.
2. The candidates are the outermost lines: top two and bottom two rows, plus short lines in the outer margins. Long lines (running heads) contribute only their two ends.
3. Every candidate from both pages goes into one stacked image for a single Tesseract call. Short lines go in at three scales and their readings vote.
4. The digit reader reads the same short lines. Given the expected number, it also scores "is this 48?" directly against the glyphs, which rescues blurry numbers.
5. The spread is decoded jointly: right = left + 1, left even and right odd, the token alone or at the end of its line, in the zone where this book's numbers were found before, and near the expected page.

**Tracking.**
- `PageTracker` turns each spread into an event, the left page now, and pages/sheets from the start.
- Anything other than the expected turn needs a strong reading: both pages read and consecutive, or one page read on several scales at high confidence. A weak contradicting reading is logged as `suspect` and the expected number is kept.
- If a strong reading contradicts the tracker but agrees with the previous strong reading, the tracker re-anchors (`reanchored`).
- When no number is read, the turn is assumed to have happened, unless the page image is unchanged, which means `no_turn`.
- Each reading the sequence confirms teaches the digit reader this book's digits (`calib/digits_book.npz`).

**PDF.** Each page is appended as a PDF incremental update, so the file is valid after every capture and is never rewritten. A crash mid-append is cut back on the next open. Each page has:
- a PDF page label set to the printed number, so the viewer shows "47" or "xiv",
- a footer with the page number, turn, event and time,
- red footers for problems ("TURNED 3 SHEETS, 2 EXTRA - pages 52,53,54,55 not scanned").

Unchanged spreads (no turn) are not added twice.

## Self test

```bash
python3 bookcam.py selftest
```

It runs 5 synthetic books (one upside down) × 6 captures each, including a chapter opener, a 3-sheet over-turn, and a turn that didn't happen. Numbers are placed bottom-outer, top-outer with a running head, bottom-center, side margin and top-center. Four of the five books are set in fonts the digit reader was not trained on. Frames are made the way the C260 should see them: 1280×960, numbers ~9 px tall, perspective, blur, noise, JPEG. Last run (2026-10-30):

- position in the book right on **30/30** captures,
- events right on **29/30** (the miss is a misread "0", correctly flagged `suspect` with the position kept),
- corner error ≤ 3.2 px, gutter error ≤ 2.8 px,
- ~2 s per capture.

## Limits and next steps

- **Resolution is the main risk.** With the C260 at 1280×960 and the book filling the frame, 10 pt page numbers are ~9 px tall, the edge of what anything can read. Mount the camera so the book fills the frame. A higher-resolution camera (1080p or more) would give much more margin. Tesseract alone misses many numbers at this size, which is why `digits.py` exists.
- Synthetic frames are not a real book: retune on the mounted camera (`calib/book_calibration.jpg`, `log.jsonl` candidates). Real books add page curl near the gutter (no de-warping yet), glare and the arm's shadow.
- Only lowercase roman numerals (front matter) and arabic numbers are read.
- `H_machine` (pixel to machine mm through `book.set_machine_points`) is supported, but no target has been measured yet.
