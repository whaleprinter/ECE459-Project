# Reports

| Folder | What is in it |
|---|---|
| [`course/`](course) | The ECE 459 technical report, five pages (`FinalProject.tex`, `FinalProject.pdf`) |
| [`build-report/`](build-report) | The full build report as a PDF. `BuildReport.tex` is generated from [`docs/BUILD_REPORT.md`](../docs/BUILD_REPORT.md) by `md2tex.py`: edit the Markdown, then run `python3 md2tex.py && latexmk -pdf BuildReport.tex` |
| [`demo-plan/`](demo-plan) | The talking points and fault tests for the final demo on 8 December 2026 |
| [`figures-src/`](figures-src) | LaTeX sources of the architecture and switch-filter diagrams in `docs/images` |

Both reports take their images from `docs/images`.
