"""Render README.md (single source) into an exact 2-page A4 README.pdf via Playwright and verify page count."""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent


def _inline_md(text: str) -> str:
    esc = html.escape(text)
    esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
    esc = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", esc)
    esc = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", esc)
    return esc


def md_to_html(md: str) -> str:
    lines = md.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped == "<!-- PAGE BREAK -->":
            out.append('<div class="page-break"></div>')
            i += 1
            continue

        if not stripped:
            i += 1
            continue

        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            code_lines: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(html.escape(lines[i]))
                i += 1
            i += 1
            out.append(f'<pre class="code-block" data-lang="{html.escape(lang)}"><code>' + "\n".join(code_lines) + "</code></pre>")
            continue

        if stripped.startswith("# "):
            out.append(f"<h1>{_inline_md(stripped[2:])}</h1>")
            i += 1
            continue
        if stripped.startswith("## "):
            out.append(f"<h2>{_inline_md(stripped[3:])}</h2>")
            i += 1
            continue
        if stripped.startswith("### "):
            out.append(f"<h3>{_inline_md(stripped[4:])}</h3>")
            i += 1
            continue

        if stripped.startswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|"):
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2  # skip separator row
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            tbl = ["<table><thead><tr>"]
            for h in headers:
                tbl.append(f"<th>{_inline_md(h)}</th>")
            tbl.append("</tr></thead><tbody>")
            for r in rows:
                tbl.append("<tr>" + "".join(f"<td>{_inline_md(c)}</td>" for c in r) + "</tr>")
            tbl.append("</tbody></table>")
            out.append("".join(tbl))
            continue

        if stripped.startswith("- ") or stripped.startswith("* "):
            items: list[str] = []
            while i < len(lines) and (lines[i].strip().startswith("- ") or lines[i].strip().startswith("* ")):
                items.append(f"<li>{_inline_md(lines[i].strip()[2:])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        # Paragraph
        para_lines = [stripped]
        i += 1
        while (
            i < len(lines)
            and lines[i].strip()
            and not lines[i].strip().startswith(("#", "|", "- ", "* ", "```", "<!--"))
        ):
            para_lines.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline_md(' '.join(para_lines))}</p>")

    return "\n".join(out)


def render_pdf(md_path: Path, pdf_path: Path, preview_dir: Path | None = None) -> int:
    body_html = md_to_html(md_path.read_text(encoding="utf-8"))
    full_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  @page {{
    size: A4;
    margin: 10mm 12mm;
  }}
  body {{
    font-family: system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif;
    color: #0f1e36;
    font-size: 9.2pt;
    line-height: 1.35;
    margin: 0;
  }}
  h1 {{
    font-size: 14.5pt;
    margin: 0 0 4px 0;
    border-bottom: 1.5px solid #0f1e36;
    padding-bottom: 3px;
  }}
  h2 {{
    font-size: 10.6pt;
    margin: 8px 0 3px 0;
    color: #1d4ed8;
  }}
  h3 {{
    font-size: 9.5pt;
    margin: 6px 0 2px 0;
  }}
  p {{
    margin: 3px 0 5px 0;
  }}
  ul {{
    margin: 2px 0 5px 0;
    padding-left: 16px;
  }}
  li {{
    margin-bottom: 2px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 4px 0 6px 0;
    font-size: 8.3pt;
    font-variant-numeric: tabular-nums;
  }}
  th, td {{
    border: 1px solid #cbd5e1;
    padding: 3px 5px;
    text-align: left;
    vertical-align: top;
  }}
  th {{
    background: #f1f5f9;
    font-weight: 700;
  }}
  code {{
    font-family: ui-monospace, Consolas, monospace;
    font-size: 8.2pt;
    background: #f1f5f9;
    padding: 0 3px;
    border-radius: 3px;
  }}
  pre.code-block {{
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 5px 7px;
    margin: 3px 0 6px 0;
    white-space: pre-wrap;
  }}
  pre.code-block code {{
    background: transparent;
    padding: 0;
    font-size: 7.9pt;
  }}
  .page-break {{
    break-before: page;
    page-break-before: always;
  }}
</style>
</head>
<body>
{body_html}
</body>
</html>
"""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 794, "height": 1123})
        page.set_content(full_html, wait_until="load")
        page.pdf(
            path=str(pdf_path),
            format="A4",
            print_background=True,
            margin={"top": "10mm", "bottom": "10mm", "left": "12mm", "right": "12mm"},
        )
        if preview_dir is not None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            # Also capture HTML page previews for visual inspection
            page.screenshot(path=str(preview_dir / "readme_preview_full.png"), full_page=True)
        browser.close()

    reader = PdfReader(str(pdf_path))
    n_pages = len(reader.pages)
    print(f"Generated {pdf_path} with {n_pages} A4 page(s).")
    if n_pages != 2:
        print(f"WARNING: Expected exactly 2 pages, got {n_pages}!", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    preview = ROOT / "artifacts_preview"
    # Keep temporary preview outside repo if desired, or pass None by default
    return render_pdf(ROOT / "README.md", ROOT / "README.pdf", preview_dir=None)


if __name__ == "__main__":
    raise SystemExit(main())
