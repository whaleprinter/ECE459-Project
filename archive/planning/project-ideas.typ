#import "@local/roshan:0.2.0": *
#import "@preview/fletcher:0.5.8" as fletcher: diagram as fdiagram, node, edge

#show: article.with(
  title: [Automated Book Page Turner],
  subtitle: [Project Proposal],
  course: "ECE 459",
  authors: [Amrita Ganeriwalla, Roshan Sundaram],
)

= Summary
We propose to build a desktop machine that holds an open book, measures its dimensions, and turns exactly one page each time it is told to. Our minimum viable product (MVP) is the page-turning system and its command interface. Scanning pages with a camera is a bell/whistle that can be added later; it is not within the scope of this project.

= Motivation
The main applications of this system would be (1) for individuals who find it difficult to turn the pages of a book and (2) for automatically scanning the pages of a book without human intervention. Regarding (1), the project targets people with limited hand mobility, musicians reading sheet music while playing, and anyone whose hands are busy. Commercial page turners cost thousands of dollars and are not accessible to hobbyists or home users who would like to digitize their collections. We want a low-cost turner that adjusts to the book it is given and reports when a turn fails.

= MVP Scope
The MVP consists of the blocks inside the dashed boundary in @fig:block. A Raspberry Pi coordinates two subsystems:

+ *Turning Controller.* Drives the actuators and reads the sensors.
  - _Book detection:_ when a book is placed in the machine, sensors measure its thickness and page dimensions, and the controller sets the arm and grabber positions to match. The distance between the system and the page is measured using a distance sensor of some sort.
  - _Grabber:_ lifts the page with a small vacuum, then lets go once the page has been turned.
  - _Arm:_ a servo- or stepper-driven arm that carries the lifted page across the spine and holds it flat. Additional mechanisms will be used to hold the page down.
  - _Sensors:_ a time-of-flight distance sensor to measure book thickness and page height, IR break-beam or reflectance sensors to confirm the page was lifted and cleared, and limit switches for homing.
  - The controller reports *Success* or *Error* (no page lifted, more than one page lifted, or arm stall) for every turn.
+ *User Timer/Human Interface.* Sends a *Turn signal*, either when the user presses a button or foot pedal (manual mode) or at a fixed interval (timed mode). It shows errors and pauses the machine until the fault is cleared.

// ------------------------------------------------------------ block diagram --j
#let blk(title, desc, width: 1.05in) = box(width: width, align(center)[
  *#title* \
  #text(size: 0.85em, style: "italic", desc)
])

#figure(
  {
    set text(size: 9pt, hyphenate: false)
    set par(justify: false, leading: 0.45em)
    show: pad.with(top: 0.6em)
    fdiagram(
      spacing: (0.62in, 0.9em),
      node-stroke: 0.7pt,
      node-inset: 7pt,
      edge-stroke: 0.7pt,
      mark-scale: 80%,

      // Peripherals
      node((0, -1), [Arm], shape: circle, radius: 2.2em, name: <arm>),
      node((0, 0), [Grabber], shape: circle, radius: 2.2em, name: <grab>),
      node((0, 1), [Sensors], shape: circle, radius: 2.2em, name: <sens>),

      // Core blocks
      node((1, 0), name: <tc>, shape: rect, blk([Turning Controller],
        [FSM that handles all page turning based on input from an external device and sensors.])),
      node((2, 0), name: <ut>, shape: rect, blk([User Timer/Human],
        [User-facing system that allows manual page turning or turning at a set interval.])),

      // Out of scope (bells & whistles)
      node((3, 0), name: <ss>, shape: rect, stroke: (dash: "dashed", thickness: 0.7pt), blk([Scanning System],
        [OCR system that captures page images from a camera, processes and converts them, and stores them in a file system.], width: 1.15in)),
      node((3, 1), [Camera/Scanner], name: <cam>, shape: rect, stroke: (dash: "dashed", thickness: 0.7pt)),

      // MVP boundary
      node(enclose: (<arm>, <grab>, <sens>, <tc>, <ut>), name: <mvp>,
        stroke: (paint: luma(120), dash: "dashed", thickness: 0.6pt),
        inset: 10pt, corner-radius: 4pt),
      node((2, 1.25), text(fill: luma(90), size: 0.9em, style: "italic")[MVP scope], stroke: none),

      // Connections
      edge(<tc>, <arm>, "-|>"),
      edge(<tc>, <grab>, "-|>"),
      edge(<sens>, <tc>, "-|>"),
      edge(<ut>, <tc>, "-|>", text(size: 7.5pt)[Turn signal], label-side: left, shift: 6pt),
      edge(<tc>, <ut>, "-|>", text(size: 7.5pt)[Error/Success], label-side: left, shift: 6pt),
      edge(<ut>, <ss>, "<|-|>", text(size: 7.5pt)[Comm.], label-side: left),
      edge(<ss>, <cam>, "<|-|>"),
    )
  },
  caption: [System block diagram. Dashed blocks are bells and whistles outside the MVP.],
) <fig:block>

= Deliverables and Success Criteria
- Measures book thickness and page size at startup and supports books within a stated range (for example, trade paperbacks up to standard textbooks).
- Turns one page per command with at least 90% success over a 50-page run.
- Detects and reports at least 80% of failed or double turns, with no silent errors.
- Finishes each turn within a few seconds of the command.
- Offers both manual (button or pedal) and timed modes.

= Estimated Budget
Roughly \$100--200: a Raspberry Pi, servos or steppers with drivers, a small vacuum pump or roller, ToF and IR sensors, a button or foot pedal, and 3D-printed or laser-cut frame parts.

= Bells and Whistles
- _Scanning System:_ an overhead camera that photographs each page after a confirmed turn and talks to the timer over the Communication link, so a new turn waits until the capture is finished.
- OCR and PDF export of scanned pages.
- Turning pages backward.
