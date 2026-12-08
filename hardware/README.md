# Hardware

| Folder | What is in it |
|---|---|
| [`cad/`](cad) | The Fusion 360 model of the whole machine and of the arm, STEP exports and the drawings |
| [`pcb/`](pcb) | The Mega Shield: KiCad 9 project, schematic PDF, fabrication files and the design notes |
| [`parts/`](parts) | The parts list (Markdown and CSV) and the course purchasing sheet |

## CAD (`cad/`)

| File | What it is |
|---|---|
| `page-turner-assembly.f3z` | The whole machine in Fusion 360: base, cradle, pivot, arm, camera mast, switch posts |
| `arm.f3z` | The arm on its own: acrylic plates, slide, carriage, boom and grabber |
| `page-turner-assembly.step.zip`, `arm.step.zip` | The same two models as STEP (zipped: the assembly STEP is 102 MB) |
| `page-turner-assembly-drawing.pdf` | 16 sheets: exploded view with the parts list, overall dimensions (690.9 × 635.2 × 364.3 mm), baseplate, book platform, cradle mounts, motor mount, switch posts and taps |
| `arm-drawing.pdf` | 9 sheets: exploded arm with balloons, arm dimensions, lead screw, plates, gear hub, carriage, switch, grabber |

Open a `.f3z` in Fusion 360 with **File → Open → Open from my computer**. Any CAD tool can read the STEP files. To print a part, export its body from Fusion as STL or 3MF.

## PCB (`pcb/`)

Open `Mega_Shield.kicad_pro` in KiCad 9 or newer. The root sheet is `Mega_Shield.kicad_sch`; it uses the hierarchical sheet `stepper_channel.kicad_sch` twice (θ and r). The board is `Mega_Shield.kicad_pcb`, and the Arduino mounting-hole footprints are in `Arduino_MountingHole.pretty` (linked through `fp-lib-table`).

| File | What it is |
|---|---|
| `Mega_Shield-schematic.pdf` | The schematic, all three sheets |
| `Mega_Shield.step` | 3D model of the assembled board |
| `fabrication/` | Gerbers and drill files as sent on 3 November 2026, and the same set zipped |
| `Mega-Shield-design-notes.pdf` | The design document written before layout (29 Oct 2026): pin map, every part and why, power, relay and filter maths, KiCad workflow. It predates fabrication: the board was milled in-house rather than ordered, and the 9 V buck was never fitted. See the build report for what changed |
