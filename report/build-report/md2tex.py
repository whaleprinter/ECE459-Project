#!/usr/bin/env python3
"""Builds BuildReport.tex from docs/BUILD_REPORT.md, so the Markdown and the
PDF say the same thing. Handles only the Markdown the report uses: headings,
paragraphs, bold, italic, code, links, images, tables, lists and code blocks.

    python3 md2tex.py            # writes BuildReport.tex next to this file
    latexmk -pdf BuildReport.tex # or pdflatex twice
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(ROOT, "docs", "BUILD_REPORT.md")
OUT = os.path.join(HERE, "BuildReport.tex")
REPO = "https://github.com/whaleprinter/ECE459-Project/blob/main/"

PREAMBLE = r"""\documentclass[11pt]{article}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{textcomp}
\usepackage{newunicodechar}
\usepackage[margin=1in]{geometry}
\usepackage{graphicx}
\usepackage{xcolor}
\usepackage{sectsty}
\usepackage{booktabs}
\usepackage{tabularx}
\usepackage{array}
\usepackage{float}
\usepackage{enumitem}
\usepackage{fancyvrb}
\usepackage{caption}
\usepackage[hidelinks]{hyperref}
\usepackage{amsmath}

\definecolor{dukeBlue}{rgb}{0.0, 0.0, 0.61}
\definecolor{dukeRoyalBlue}{rgb}{0, 0.32549, 0.60784}
\definecolor{dukeCopper}{rgb}{0.87451, 0.61569, 0.22353}
\sectionfont{\color{dukeBlue}}
\subsectionfont{\color{dukeRoyalBlue}}
\subsubsectionfont{\color{dukeCopper}}
\hypersetup{colorlinks, linkcolor={dukeBlue}, citecolor={dukeCopper}, urlcolor={dukeRoyalBlue}}
\graphicspath{{../../docs/images/}}
\setlist{itemsep=2pt, topsep=4pt}
\captionsetup{font=small}
\renewcommand{\arraystretch}{1.15}
\newcolumntype{Y}{>{\raggedright\arraybackslash}X}
\setlength{\parindent}{0pt}
\setlength{\parskip}{6pt}

\newunicodechar{θ}{\ensuremath{\theta}}
\newunicodechar{τ}{\ensuremath{\tau}}
\newunicodechar{Ω}{\ensuremath{\Omega}}
\newunicodechar{µ}{\textmu}
\newunicodechar{°}{\textdegree}
\newunicodechar{×}{\ensuremath{\times}}
\newunicodechar{≥}{\ensuremath{\geq}}
\newunicodechar{≤}{\ensuremath{\leq}}
\newunicodechar{−}{\ensuremath{-}}
\newunicodechar{→}{\ensuremath{\rightarrow}}
\newunicodechar{≈}{\ensuremath{\approx}}
\newunicodechar{²}{\ensuremath{^2}}
\newunicodechar{¾}{\textthreequarters}
\newunicodechar{·}{\ensuremath{\cdot}}
\newunicodechar{÷}{\ensuremath{\div}}
\newunicodechar{Δ}{\ensuremath{\Delta}}

\title{\color{dukeBlue}Automated Book Page Turner\\[4pt]\large Build Report}
\author{Roshan Sundaram \and Lalitha Pingali \and Amrita Ganeriwalla\\[2pt]\small ECE 459, Duke University, Fall 2026}
\date{December 2026}

\begin{document}
\sloppy
\maketitle
"""

SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
           "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def esc(t):
    return "".join(SPECIAL.get(c, c) for c in t)


def link_target(url):
    if url.startswith("http"):
        return url
    if url.startswith("#"):
        return None
    path = os.path.normpath(os.path.join("docs", url.split("#")[0]))
    return REPO + path


def inline(t):
    links = []

    def keep(m):
        links.append((m.group(1), m.group(2)))
        return "\x00%d\x00" % (len(links) - 1)
    t = re.sub(r"\[((?:`[^`]*`|[^\]])+)\]\(([^)]+)\)", keep, t)

    def put(m):
        text, url = links[int(m.group(1))]
        target = link_target(url)
        label = inline(text)
        if not target:
            return label
        return r"\href{%s}{%s}" % (target.replace("%", r"\%").replace("#", r"\#"), label)

    out = []
    for i, part in enumerate(re.split(r"(`[^`]+`)", t)):
        if i % 2:
            out.append(r"\texttt{" + esc(part[1:-1]).replace("/", r"/\allowbreak{}") + "}")
            continue
        urls = []

        def keep_url(m):
            urls.append(m.group(0))
            return "\x01%d\x01" % (len(urls) - 1)
        part = re.sub(r"https?://[^\s\x00]+", keep_url, part)
        part = esc(part)
        part = re.sub(r'"([^"]*)"', r"``\1''", part)
        part = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", part)
        part = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\\emph{\1}", part)
        part = re.sub(r"\[TBD([^\]]*)\]", r"\\textcolor{red!70!black}{[TBD\1]}", part)
        part = re.sub("\x01(\\d+)\x01", lambda m: r"\url{%s}" % urls[int(m.group(1))], part)
        out.append(part)
    return re.sub("\x00(\\d+)\x00", put, "".join(out))


def image(caption, path):
    name = os.path.basename(path)
    width = r"0.9\linewidth"
    try:
        from PIL import Image
        w, h = Image.open(os.path.join(ROOT, "docs", path)).size
        if h > w:
            width = r"0.45\linewidth"
        elif name.startswith(("grabber", "pcb-assembled", "switch")):
            width = r"0.6\linewidth"
    except Exception:
        pass
    return ("\\begin{figure}[H]\n\\centering\n\\includegraphics[width=%s]{%s}\n\\caption{%s}\n\\end{figure}\n"
            % (width, name, inline(caption)))


def table(rows):
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    head, body = cells[0], cells[2:]
    n = len(head)
    longest = [max(len(r[i]) if i < len(r) else 0 for r in [head] + body) for i in range(n)]
    spec = "".join("Y" if l > 22 else "l" for l in longest)
    if "Y" not in spec:
        spec = spec[:-1] + "Y"
    lines = [r"\begin{table}[H]", r"\small", r"\begin{tabularx}{\linewidth}{@{}%s@{}}" % spec, r"\toprule",
             " & ".join(r"\textbf{%s}" % inline(h) for h in head) + r" \\", r"\midrule"]
    for r in body:
        r = (r + [""] * n)[:n]
        lines.append(" & ".join(inline(c) for c in r) + r" \\")
    lines += [r"\bottomrule", r"\end{tabularx}", r"\end{table}", ""]
    return "\n".join(lines)


def convert(md):
    lines = md.split("\n")
    out, i = [PREAMBLE], 0
    # title block: skip up to the first "---"; keep the intro paragraph
    while not lines[i].startswith("This report"):
        i += 1
    intro = lines[i]
    out.append(inline(intro.split(" The shorter course report")[0]) + "\n")
    out.append(r"The shorter course report, the operating guide (\texttt{docs/GUIDE.md}) and the architecture "
               r"notes (\texttt{docs/ARCHITECTURE.md}) are in the repository: "
               r"\url{https://github.com/whaleprinter/ECE459-Project}." + "\n\n\\tableofcontents\n\\newpage\n")
    while not lines[i].startswith("## 1."):
        i += 1
    para, lst = [], None

    def flush():
        if para:
            out.append(inline(" ".join(para)) + "\n")
            para.clear()

    def close_list():
        nonlocal lst
        if lst:
            out.append("\\end{%s}\n" % lst)
            lst = None

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            flush()
            j = i + 1
            code = []
            while not lines[j].strip().startswith("```"):
                code.append(lines[j].strip() if lst else lines[j])
                j += 1
            out.append("\\begin{Verbatim}[fontsize=\\small,frame=single]\n" + "\n".join(code) + "\n\\end{Verbatim}\n")
            i = j + 1
            continue
        if s == "---":
            flush(); close_list(); i += 1; continue
        m = re.match(r"(#{2,3}) (\d+(?:\.\d+)?\.?) (.*)", s)
        if m:
            flush(); close_list()
            cmd = "section" if len(m.group(1)) == 2 else "subsection"
            out.append("\\%s{%s}\n" % (cmd, inline(m.group(3))))
            i += 1
            continue
        if s.startswith("|"):
            flush(); close_list()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i]); i += 1
            out.append(table(rows))
            continue
        m = re.match(r"!\[(.*)\]\((.*)\)$", s)
        if m:
            flush(); close_list()
            out.append(image(m.group(1), m.group(2)))
            i += 1
            continue
        m = re.match(r"(- |\d+\. )(.*)", ln)
        if m:
            flush()
            kind = "itemize" if m.group(1) == "- " else "enumerate"
            if lst != kind:
                close_list(); out.append("\\begin{%s}\n" % kind); lst = kind
            item = [m.group(2)]
            i += 1
            while i < len(lines) and lines[i].startswith("   ") and not lines[i].strip().startswith("```"):
                item.append(lines[i].strip()); i += 1
            out.append("\\item " + inline(" ".join(item)) + "\n")
            continue
        if not s:
            flush()
            if lst and not (i + 1 < len(lines) and (re.match(r"(- |\d+\. )", lines[i + 1]) or lines[i + 1].startswith("   "))):
                close_list()
            i += 1
            continue
        para.append(s)
        i += 1
    flush(); close_list()
    out.append("\\end{document}\n")
    return "\n".join(out)


if __name__ == "__main__":
    with open(SRC, encoding="utf-8") as f:
        tex = convert(f.read())
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(tex)
    print("wrote", OUT)
