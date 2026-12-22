#!/usr/bin/env python3
"""Generate GitHub-readable Markdown mirrors for tutorial/databricks/*.ipynb.

GitHub's notebook viewer renders .ipynb in a sandboxed frame that does not load
relative images. Each tutorial/NN_<chapter>.md mirrors the corresponding .ipynb
with the same relative image paths (images/<chapter>/NN.png), so screenshots
render on GitHub while the .ipynb files remain ready for Databricks import.

Usage:
    python scripts/build_tutorial_md.py
"""
from __future__ import annotations

import re
from pathlib import Path

import nbformat

ROOT = Path(__file__).resolve().parents[1]
TUTORIAL_DIR = ROOT / "tutorial"
NOTEBOOK_DIR = TUTORIAL_DIR / "databricks"

# Rewrite inter-chapter notebook links so GitHub readers stay on .md files.
CHAPTER_LINK_RE = re.compile(r"\((0[0-6]_[a-z0-9_]+)\.ipynb\)")


def notebook_to_markdown(nb_path: Path) -> str:
    """Render one tutorial notebook to Markdown, keeping relative image paths."""
    nb = nbformat.read(nb_path, as_version=4)
    lang = (nb.metadata.get("kernelspec") or {}).get("language", "python") or "python"
    parts: list[str] = []
    for cell in nb.cells:
        if "github-only" in (cell.get("metadata", {}).get("tags") or []):
            continue
        source = cell.source if isinstance(cell.source, str) else "".join(cell.source)
        text = source.strip()
        if not text:
            continue
        if cell.cell_type == "markdown":
            parts.append(CHAPTER_LINK_RE.sub(r"(\1.md)", text).replace("](../images/", "](images/").replace("](../../", "](../"))
        elif cell.cell_type == "code":
            parts.append(f"```{lang}\n{text}\n```")
    return "\n\n".join(parts) + "\n"


def build_all(tutorial_dir: Path = TUTORIAL_DIR) -> list[Path]:
    """Write tutorial/<chapter>.md for every tutorial/databricks/<chapter>.ipynb."""
    written: list[Path] = []
    for nb_path in sorted((tutorial_dir / "databricks").glob("*.ipynb")):
        md_path = tutorial_dir / f"{nb_path.stem}.md"
        md_path.write_text(notebook_to_markdown(nb_path), encoding="utf-8")
        written.append(md_path)
    return written


if __name__ == "__main__":
    for path in build_all():
        print(f"wrote {path.relative_to(ROOT)}")
