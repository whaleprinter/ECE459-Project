# Archive

Older material, kept so the history of the project is still there. Nothing in here is needed to build or run the page turner. The current files are in `firmware/`, `host/`, `vision/`, `hardware/`, `docs/` and `report/`.

| Folder | What it is |
|---|---|
| [`breadboard/`](breadboard) | Arduino sketches from the breadboard build, one per step of the original build plan, and the first Jetson host. They use the breadboard pins: **do not flash them onto a Mega with the shield fitted** (D4 is the pump relay on the shield). |
| [`planning/`](planning) | The early planning documents: project ideas, the v0.4 specification, the arm concept page, the system plan, the breadboard build plan and the record of the Jetson track. |
| [`presentations/proposal/`](presentations/proposal) | The proposal presentation (Beamer source, PDF and concept images). |
| [`report-drafts/`](report-drafts) | An earlier draft of the course report and a snapshot of the book-camera code taken while writing it. |
| [`pcb-backups/`](pcb-backups) | KiCad's automatic backups of the Mega Shield, the board from before it was renamed (3 November 2026), the old project files and an empty schematic left over from the first layout. |
| [`pcb_test_early/`](pcb_test_early) | The first shield test sketch. Superseded by `firmware/pcb_test_limit_switches`. |
| [`photos-full-res/`](photos-full-res) | The full-resolution originals of the photos and Fusion renders in `docs/images` (location data removed). The 4K originals of the videos in `docs/videos` are not in the repository. |
| [`third-party/`](third-party) | **Third-party material, not ours**: see below. |

## Third-party material

These files were written or made by others. They are kept only as references we used and are not covered by this repository's license.

| File | What it is |
|---|---|
| `third-party/Bresenham.pdf` | A. Zingl, *A Rasterizing Algorithm for Drawing Curves* (Technikum-Wien, 2016), on Bresenham-style line and curve stepping, read while planning the step generator |
| `third-party/17HE15-1504S-stepper-datasheet.pdf` | StepperOnline datasheet for the θ motor |
| `third-party/LPKF-EasyContac-via-sizes.xls` | LPKF's table of EasyContac rivet and drill sizes, used to resize the shield's pads |
| `third-party/traditional_assembly_w_identifiers.jpg.webp` | A labelled diagram of a lead-screw linear stage (motor, coupler, lead screw and nut, rail), used as a reference when designing the slide |
