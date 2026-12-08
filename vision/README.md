# vision: the overhead book camera (deployed to `~/vision` on the Jetson)

Finds the open book, reads its page numbers wherever they are printed, tracks how many sheets each turn really moved, and appends each cropped page to a running PDF for the session. It runs on the Jetson (Python 3.6, OpenCV 4.1.1, Tesseract 4.0-beta CLI) and needs nothing installed beyond what is already there.

## What is on the Jetson (surveyed 2026-10-30)

| Item | State |
|---|---|
| Camera | Arducam 16 MP (IMX298, UVC, USB 2.0, `15aa:1555`), found automatically (it shows up as `/dev/video1`). Streams MJPEG at **4656x3496**, 10 fps; frames are kept as raw JPEG and decoded only when used (~0.3 s each). Detection, calibration (roi, background) and the setup check run on a 1280x960 copy; page crops and page numbers use the full frame (`still(full=True)`, 3 frames averaged, ~2 s). Autofocus hunts and settles badly on a page, so focus is manual (control 1-1023; ~100 on the cradle surface) and **Calibrate book sweeps it** and locks it with exposure, gain and white balance. The sweep aims at the bands along the top and bottom of each page, where the numbers are, and takes the focus that keeps the worst band nearest its own best: a curved spread puts its edges at another depth than its middle (Saxon Math, Dec 2026: middle sharpest at focus ~45, footers at ~90-110, chosen 72-80). Open it with `cv2.CAP_V4L2`. `/full.jpg` on the server gives the whole frame for checking focus. The live view (`/view.jpg`, `/raw.jpg`, shown on the console and the HDMI display) is **turned 180°** so the book reads right side up (`VIEW_ROTATE` in `bookcam.py`); `/full.jpg`, session images and calibration pictures stay as the sensor sees them. Before 2026-11-15: Logitech C260, 1280x960 (backup of that code in `~/backup_vision_c260_*`). |
| OCR | `tesseract` 4.0.0-beta.1 with `eng` and `osd`, CLI only (no pytesseract, no pip). About 0.9 s per call, most of it loading the model. LSTM only, and `tessedit_char_whitelist` is ignored. |
| Python | 3.6.9, numpy 1.13.3, OpenCV 4.1.1 (CUDA build), scipy 0.19. No Pillow, img2pdf or reportlab. |
| Tools | ImageMagick `convert`, poppler (`pdfinfo`, `pdftoppm`, `pdfunite`), ghostscript |
| Earlier code | `~/page_detect.py`, `~/page_detect_1.py`: Canny contour plus OCR in a fixed box through pytesseract (not installed, so it never read anything). Kept for reference. |
| Disk | ~1.3 GB free: a capture costs ~0.4 MB (raw frame plus two page crops) |
| Clock | **Wrong** (reads 2023-03-02). The PDF footers and logs use it. Set it with `sudo date -s ...` or enable NTP when the Jetson has a network. |

## Files

| File | Does |
|---|---|
| `camera.py` | V4L2 capture, fresh averaged stills, exposure / gain / white-balance controls (ioctl) |
| `tune.py` | setup check: sweeps test exposures, picks the best, reports on mount, focus, light, background |
| `book.py` | rough spread outline, corners, rectified crops, calibration, optional pixel-to-mm homography |
| `pages.py` | each page on its own: gutter line, top page edges (not the page stack), page-width check |
| `pagenum.py` | page-number candidates, one batched Tesseract call per spread, joint left/right decoding, orientation, `PageTracker` |
| `wholenum.py` | whole-number matching for tiny numbers: renders candidates and correlates them with the crop, scored as left/right pairs |
| `digits.py` | small digit reader (HOG + kNN) for numbers too small for Tesseract; learns the book's own digits |
| `pdfout.py` | append-only session PDF (incremental updates, page labels, footers) |
| `session.py` | capture, detect, crop, read, track, append to the PDF, log |
| `bookcam.py` | CLI, and the camera server behind the app in `host/arm_host`; `selftest` |
| `results.py` | what the Results view reads; corrections, rescans and the rebuilt `session_corrected.pdf` |
| `synth.py` | synthetic top-down book frames with ground truth, for `selftest` |

Copy to the Jetson from the repo root:

```bash
scp vision/*.py lalitha@192.168.55.1:vision/
```

## Once the camera is mounted

1. Start the live page and aim and focus the camera (the C260 is fixed focus). The book should fill as much of the frame as it can; see "Resolution" below.
   ```bash
   ssh lalitha@192.168.55.1 'cd ~/vision && (setsid nohup python3 -u bookcam.py serve > ~/vision/serve.log 2>&1 < /dev/null &)'
   ```
   Open http://192.168.55.1:8001. The overlay draws the page block (green), the cover (blue), the gutter (red) and the corners TL/TR/BR/BL.
2. **Book**: book open and flat, the whole spread in view, arm out of view, then press "Book". Optionally give the spread width in mm first so PDF pages come out at true size and corners can be scaled. Calibration:
   - lets auto exposure and white balance settle on the book, then **locks** them with the gain (`calib["camera"]`), reapplied whenever the camera is opened. The setup check below picks better settings than auto does. Left on auto, the camera darkens everything as soon as the white book is in view.
   - learns the book's size and shape in the frame (later frames that differ by more than 30%, such as the arm in view, are rejected rather than misread), the search area and the gutter position,
   - sets which way up the book is. The text decides only when it is clear (ascender ratio beyond 1.25 either way); otherwise the last setting is kept, because the camera and cradle fix the orientation, not the book. Force it with the orientation menu (or `--flip up|down`).
   - refuses an outline that runs off the frame or isn't close to a rectangle, instead of saving it.

   Run it again whenever the camera or cradle moves, or for a new book.
3. **Background** (optional, after step 2, book removed): press "Background". It is used only when it was taken at the same locked exposure as the book calibration.
4. The first session builds the digit reader's font set once (~25 s) and caches it in `calib/digits_fonts.npz`.

Stop the page (it holds the camera) with:

```bash
ssh lalitha@192.168.55.1 'pkill -f "[b]ookcam.py serve"'
```

## Setup check (test exposures)

Run it whenever you change the mount, the background or the lighting: book open in the cradle, whole spread in view, arm out of the way. On the page: **Run test exposures** (add a note such as "black felt, lamp left" so runs are easy to tell apart). From the command line (stop `serve` first):

```bash
python3 bookcam.py tune --note "black felt, two lamps"
python3 bookcam.py tune --no-apply     # report only, keep the current settings
python3 bookcam.py tune --full         # every exposure at gains 0, 32, 64 too
```

About a minute (the live view pauses). It:
1. lets auto mode settle and finds the book once (nothing moves during the sweep),
2. tries 8 white balances at auto's exposure and keeps the one where the paper is greyest. This comes first, because with the wrong white balance one colour channel clips long before the paper is bright,
3. steps up through the camera's exposures at gain 0 until the paper clips. The C260 snaps exposure to steps (250–333 give the same picture), so the sweep uses its real steps: 50, 83, 167, 250, 360, 417, 500, 625, 700, 833, 1000, 1250 (units of 0.1 ms). Gain is added only if nothing clipped and the longest exposure is still dark,
4. keeps the exposure with the clearest text (ink-to-paper contrast over noise) whose paper doesn't clip, reads the page numbers with it, and (unless "use the best settings" is unticked) locks it into the calibration.

Every trial waits until the frame brightness stops changing, so it never measures the previous setting.

The report (http://192.168.55.1:8001/tune, also `calib/tune/run_NNN/report.html`) has pass / warn / fail checks with what to do:

| Check | Measures | Pass |
|---|---|---|
| Book in view, fills the frame | detection, share of the frame | ≥ 50% |
| Text size | median letter height in px (page numbers are about this size) | ≥ 12 px |
| Focus | edge blur from the steepest edges per unit contrast | ≤ 0.7 px |
| Light: left vs right page | dimmer page / brighter | ≥ 85% |
| Light: across each page | darkest / brightest part of the paper | ≥ 80% |
| Light colour | colour difference between the pages (mixed daylight and lamp light) | < 6 Lab |
| White balance | paper tint at the best setting | < 8 Lab |
| Glare | blown-out page pixels | < 0.2% |
| Text contrast | ink-to-paper contrast over noise | ≥ 12 |
| Background | how much darker than the paper, and whether it is textured | ≥ 50% darker |
| Page numbers | both read? | both read |

It also shows a **before/now table against the previous run**, the chosen frame with the detected pages, and a contact sheet of every test exposure. `calib/tune/history.jsonl` keeps one line per run.

First runs (2026-11-02, wood and acrylic background, window light): exposure 417, gain 0, 10000 K. Fails on text size (~8 px letters) and light colour (pages differ by ~20); warns on left/right light (72%) and paper tint (13: the light is bluer than the camera's white balance can correct).

## A session

From the page (Start, Capture turn, Finish) or from the command line:

```bash
python3 bookcam.py session start mybook --first 1 --last 320
python3 bookcam.py session turn
python3 bookcam.py session turn --sheets 1
python3 bookcam.py session finish
```

The first `session start` command names the session. **`--first` (the "starting p." box) is the page showing at the start, and it anchors the session**: with numbers this small the first reading alone is not reliable. `--first`/`--last` also give the fraction read. A wrong starting page is corrected only by a strong reading, which may not come. The first `turn` is the starting spread. Every later `turn` is called after the arm turns and the page settles. `session finish --ocr` also writes a searchable `session_ocr.pdf`; it takes a few seconds per page.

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

**Book edges.**
1. *Rough outline.* Paper is "bright and unsaturated" (Otsu on V − S). Its blobs are merged, the hull is cut to 4 corners and each side refitted with a robust line fit. The learned paper colour is off by default (`use_paper_colour`): under window light one page came out blue and the other grey.
2. *Each page* (`pages.py`). The rough spread is rectified with a margin.
   - Letters are found (small dark components on paper-bright ground), and each page's text block is its densest span of ink, so specks along the page stack drop out.
   - The gutter is a robust line through the darkest column of many row bands, so a slanted spine is fine.
   - From the text block outward, every row (column, for top and bottom) is scanned until the smooth margin stops: a brightness step, page-stack stripes or the background. A robust line through those points is the edge.
   - Both pages are the same width, and a missed edge always lands too far out (on the stack or the cover), so when the widths disagree by more than 2% the narrower one is used for both. On the first real book the right-hand stack was invisible under the light, and this put the edge on the top page.
3. Each page is cropped from its own quad. If the per-page fit fails, the old single-outline split at the gutter is used.

**Page numbers, wherever they are.**
1. On each page, text lines are found from connected ink.
2. The candidates are the outermost lines: the top three and bottom three rows. Page numbers are in the running head or the footer, and which one a book uses is not assumed: both are read and the spread is decoded from whichever gives a consistent pair; the session then learns the band. Side-margin numbers (problem and lesson references in textbooks, "(38)") are not read, and numbers in parentheses or ending in a period (list items, "21.") are rejected. Long lines (running heads) contribute only their two ends.
   The pages are read from **padded crops** (`book.reading_pages`), not the PDF crops: each page grown 5% past its top and bottom and 6% past its outer edge, and a page fitted narrower than the other widened to match. A folio often sits outside the body text column, and the fitted edge could land on a printed rule inside the page (Saxon's side column), which cut "352" off the crop. The edge scan (`pages._scan`) now steps over a thin dark stroke when clean margin-bright paper continues past it: past a real page edge come the stack's stripes, the cover or shadow. Lines thinner than 0.6 character heights (rules, shadow lines) or mostly solid ink (screws, the gap past the page) are not text.
3. Every candidate from both pages goes into one stacked image for a single Tesseract call. Short lines go in at three scales and their readings vote.
4. The digit reader reads the same short lines. Italic numbers are sheared upright first (slant from the ink's moments). Glyphs close to known digits (distance ≤ 6) can name a number; looser matches (≤ 9) are only tested against the expected number ("is this 48?"), which rescues blurry numbers, and are learned once the page sequence confirms them.
5. The spread is decoded jointly: right = left + 1, left even and right odd, the token alone or at the end of its line, in the zone where this book's numbers were found before, and near the expected page.

**Numbers too small to read (~7 px).** Blur fuses the digits of "185", so a reader that cuts a number into digits goes wrong at the cut. `wholenum.py` never cuts: it renders a candidate number in book-like fonts at the ink's size and blur and correlates the whole picture, scoring left L and right L+1 together, at the same place on both pages.
- *With an expected page* (a session, or the "expected left p." box): unless the readers got a clean pair (both read, same place, near the expected page), it decides among expected −3 to +4 sheets. The expected spread gets a small head start, and a winner needs a lead of 0.04 (0.08 counts as strong).
- *Cold* (no expected page): only a short list of guesses, ~30 s. Measured on real frames the truth is often not even in the top 5, so a cold reading the matcher doesn't support is dropped rather than reported. **Give a starting page.**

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

It runs 5 synthetic books (one upside down) × 6 captures each, including a chapter opener, a 3-sheet over-turn, and a turn that didn't happen. Numbers are placed bottom-outer, top-outer with a running head, bottom-center, bottom-outer upside down, and top-center (no side-margin book since Dec 2026: those are not read). Four of the five books are set in fonts the digit reader was not trained on. Frames are made the way the C260 should see them: 1280×960, numbers ~9 px tall, perspective, blur, noise, JPEG. Last run (2026-10-30):

- position in the book right on **30/30** captures,
- events right on **29/30** (the miss is a misread "0", correctly flagged `suspect` with the position kept),
- corner error ≤ 3.2 px, gutter error ≤ 2.8 px,
- ~2 s per capture.

## First real book (2026-11-02)

Hardcover physics text, pp. 216/217, window daylight from one side, C260 at 1280×960.
- Outline: both pages fitted, crops hold only the top page (left edge found, right edge from the left page's width).
- Numbers: italic, ~7 px tall. "216" read by Tesseract (2 scales) and confirmed by the digit reader (P = 0.80 vs ≤ 0.42 for neighbours); "217" is not readable and is inferred.
- Saved test frames on the Jetson: `~/vision/out/real0.jpg`, `real1.jpg`, `wb10000_e250.jpg` (locked exposure), `real2_cut_top.jpg` (book partly out of frame; correctly rejected).

## Page-number results on real frames (2026-11-04)

Numbers ~7 px tall, italic. 5 frames of 3 spreads (184, 214, 216), JPEG and lossless:
- Told the right page: read correctly on 5/5.
- Told a page 1 to 3 sheets off: mostly finds the true page, which is how an over-turn shows up. Misses: a stray "10" not corrected at 3 sheets off (now dropped), and a JPEG frame of 216 that agreed with a wrong expected 214.
- Cold: 184 came out as "144, 134, 154, 184, 174". Not usable alone.
- Session started at the wrong page (180 on a 184 spread): not corrected.

The 1280x960 mode is real detail, not an upscale of 640x480 (checked by comparing the two). Stills average 6 frames.

Locked settings belong to the light they were tuned under. If the lamp goes off or daylight changes, frames go dark or tinted and detection fails: run the setup check again.

## Limits and next steps

- **Resolution is the main risk.** With the C260 at 1280×960 and the book filling the frame, 10 pt page numbers are ~9 px tall, the edge of what anything can read. Mount the camera so the book fills the frame. A higher-resolution camera (1080p or more) would give much more margin. Tesseract alone misses many numbers at this size, which is why `digits.py` exists.
- **Setup**: a matte dark background and even lighting from both sides (no window light) would make every step more reliable.
- Synthetic frames are not a real book: keep retuning on the mounted camera (`calib/book_calibration.jpg`, `log.jsonl` candidates). Real books add page curl near the gutter (no de-warping yet), glare and the arm's shadow.
- Only lowercase roman numerals (front matter) and arabic numbers are read.
- `H_machine` (pixel to machine mm through `book.set_machine_points`) is supported, but no target has been measured yet.
