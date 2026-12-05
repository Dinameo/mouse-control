"""Rebuild all four README figures.

    python scripts/readme_figures/make_all.py [--repo <checkout>] [--out <dir>]

--repo defaults to CU_REPO, then to the repository that contains this file.
--out defaults to <repo>/docs/assets.

Needs Python 3 + Pillow, Chrome or Edge (set SLIDE_FIG_BROWSER if not in a
standard place) and the Windows fonts Segoe UI and Cascadia Mono.
Writes the four PNGs to --out, plus build/data-extract.json and build/*.svg
next to this file (build/ is ignored by git).
"""
import argparse
import hashlib
import json
import os
import pathlib

import data
import fig01_architecture
import fig02_locking
import fig03_latency_payload
import fig04_scaling_nohol

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=os.environ.get("CU_REPO") or str(REPO_ROOT))
    ap.add_argument("--out", default=None, help="output directory (default: <repo>/docs/assets)")
    a = ap.parse_args()
    out = pathlib.Path(a.out) if a.out else pathlib.Path(a.repo) / "docs" / "assets"
    out.mkdir(parents=True, exist_ok=True)
    d = data.get(a.repo)
    (HERE / "build").mkdir(exist_ok=True)
    (HERE / "build" / "data-extract.json").write_text(json.dumps(d, indent=2), encoding="utf-8")
    from PIL import Image
    for mod in (fig01_architecture, fig02_locking, fig03_latency_payload, fig04_scaling_nohol):
        png = mod.build(d, out)
        b = png.read_bytes()
        w, h = Image.open(png).size
        print(f"{png.name}  {w}x{h}  {len(b):,} bytes  sha256={hashlib.sha256(b).hexdigest()}")


if __name__ == "__main__":
    main()
