# README figures: sources

Rebuild the four README charts in `docs/assets/` from the repository root:

```powershell
python scripts/readme_figures/make_all.py                 # --repo defaults to this checkout, --out to <repo>/docs/assets
python scripts/readme_figures/make_all.py --out out/figs  # write somewhere else to compare before replacing
```

- `data.py` reads `docs/phase3-parallel-benchmark-results.json` and `docs/phase1-benchmark-results.json`,
  writes `build/data-extract.json`, and stops with `DATA MISMATCH` if any value differs from the numbers quoted
  in the root `README.md`.
- `figlib.py` draws SVG with text measured from the real fonts, checks overflow, label overlap and wires
  crossing labels before rendering, renders through headless Chrome or Edge at 2x, and palette-compresses the PNG
  (no metadata chunks).
- `fig01_architecture.py` to `fig04_scaling_nohol.py` build one figure each; `build/` (ignored by git) keeps the
  SVG and HTML page of each figure.

Needs Python 3 with Pillow, Chrome or Edge (`SLIDE_FIG_BROWSER` to override), and the Windows fonts Segoe UI and
Cascadia Mono. Render to a separate `--out` directory first and compare the result with the committed PNGs
before replacing them.
