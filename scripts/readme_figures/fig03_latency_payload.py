"""03-latency-and-payload-benchmark.png: before/after latency and wire payload size."""
from figlib import (AMBER, CORAL, CYAN, EMERALD, FAINT, INDIGO, INK, LINE, MUTED, PANEL, SLATE, C_AFTER,
                    C_BEFORE, Fig, text_width)

ROWS = [
    ("Warm MCP cu_hybrid_act, N=1", "Warm MCP act", "cu_hybrid_act, N=1"),
    ("Warm MCP cu_hybrid_act, N=4", "Warm MCP act", "cu_hybrid_act, N=4"),
    ("MCP cu_list_windows, N=1", "List windows", "MCP cu_list_windows, N=1"),
    ("Snapshot 13 tabs + Settings, MCP full", "Snapshot, 13 tabs + Settings", "MCP, full tree"),
    ("Snapshot 1 tab, MCP full", "Snapshot, 1 tab", "MCP, full tree"),
    ("Snapshot 1 tab, MCP delta", "Snapshot, 1 tab", "MCP, incremental delta"),
    ("Cold CLI cu act, N=1", "Cold CLI act", "cu act, N=1"),
    ("Cold CLI cu act, N=4", "Cold CLI act", "cu act, N=4"),
]


def fmt(v, nd=2):
    return f"{v:,.{nd}f}"


def build(d, outdir):
    W, H = 1100, 1188
    f = Fig(W, H)
    L, R = 30, 1070
    IL = 44
    X0, X1 = 330, 900
    lat = {r["label"]: r for r in d["latency"]}
    meta = d["meta"]

    f.text(L, 46, "Latency before vs after, and payload on the wire", size=24, bold=True)
    f.text(L, 74, "Real Windows 11 WinUI3 Notepad. Every number is read from the benchmark JSON in docs/.",
           size=14, fill=MUTED)

    # ------------------------------------------------------------ panel A
    ya = 96
    rowh = 54
    pa_h = 98 + len(ROWS) * rowh + 40
    f.rect(L, ya, R - L, pa_h, fill=PANEL, stroke=LINE, rx=14)
    f.text(IL, ya + 34, [("A  ", {"fill": INDIGO[2]}), ("Latency P50 in ms", {}),
                         ("   lower is better", {"bold": False, "fill": MUTED})], size=17, bold=True)
    lx = IL
    ly = ya + 66
    f.rect(lx, ly - 12, 22, 14, fill=C_BEFORE, stroke=None, rx=3)
    lx += 30
    lx += f.text(lx, ly, f"Before ({meta['before_sha']})", size=13, fill=INK) + 22
    f.rect(lx, ly - 12, 22, 14, fill=C_AFTER, stroke=None, rx=3)
    lx += 30
    lx += f.text(lx, ly, "After (Phase 3)", size=13, fill=INK) + 22
    f.pill(lx, ly - 17, "speedup = before / after", fam=SLATE, size=13, mono=False, h=24, fill="#FFFFFF")

    top = ya + 92
    vmax = 1400.0
    sx = (X1 - X0) / vmax
    for v in range(0, 1401, 200):
        x = X0 + v * sx
        f.line(x, top - 4, x, top + len(ROWS) * rowh, color=LINE, sw=1)
        f.text(x, top + len(ROWS) * rowh + 22, f"{v:,}", size=13, fill=MUTED, anchor="middle")
    f.text(1056, top - 12, "speedup", size=13, fill=MUTED, anchor="end", bold=True)
    for i, (key, t1, t2) in enumerate(ROWS):
        r = lat[key]
        y = top + i * rowh
        if i % 2 == 0:
            f.rect(IL, y - 2, R - 14 - IL, rowh - 2, fill="#FFFFFF", stroke=None, rx=6)
        f.text(IL + 8, y + 20, t1, size=14, bold=True, fill=INK)
        f.text(IL + 8, y + 40, t2, size=13, fill=MUTED, mono="cu_" in t2 or "cu act" in t2)
        bw = r["before"] * sx
        aw = max(r["after"] * sx, 2)
        f.rect(X0, y + 6, bw, 17, fill=C_BEFORE, stroke=None, rx=3)
        f.text(X0 + bw + 8, y + 19, f"{fmt(r['before'])} ms", size=13, fill=AMBER[2])
        f.rect(X0, y + 27, aw, 17, fill=C_AFTER, stroke=None, rx=3)
        f.text(X0 + aw + 8, y + 40, f"{fmt(r['after'])} ms", size=13, fill=EMERALD[2], bold=True)
        bx = 1056
        f.pill(bx, y + 12, f"{r['speedup']:.2f}x", fam=EMERALD, size=15, mono=False, bold=True, h=28,
               anchor="end", fill="#FFFFFF" if r["speedup"] < 20 else EMERALD[0])

    # ------------------------------------------------------------ panel B
    p = d["payload"]
    yb = ya + pa_h + 24
    rows_b = [
        ("Screenshot, base64 for a VLM", f"Phase 1 capture, {p['screenshot_resolution']}", p["screenshot_base64_bytes"],
         "#FDA4AF", CORAL[2], ""),
        ("Screenshot, PNG", f"Phase 1 capture, {p['screenshot_resolution']}", p["screenshot_png_bytes"], "#FDA4AF",
         CORAL[2], ""),
        ("Full UIA snapshot JSON", "MCP, Notepad 1 tab", p["mcp_full"], "#A5B4FC", INDIGO[2], ""),
        ("Full UIA snapshot JSON", "CLI, Notepad 1 tab", p["cli_full"], "#A5B4FC", INDIGO[2], ""),
        ("Incremental delta", "MCP, Notepad 1 tab", p["mcp_delta"], C_AFTER, EMERALD[2],
         f"-{p['mcp_reduction_pct']:.2f}% vs full JSON"),
        ("Incremental delta", "CLI snapshot --diff", p["cli_delta"], C_AFTER, EMERALD[2],
         f"-{p['cli_reduction_pct']:.2f}% vs full JSON"),
    ]
    rh = 46
    pb_h = 98 + len(rows_b) * rh + 84
    f.rect(L, yb, R - L, pb_h, fill=PANEL, stroke=LINE, rx=14)
    f.text(IL, yb + 34, [("B  ", {"fill": INDIGO[2]}), ("Observation payload in bytes", {}),
                         ("   linear scale, smaller is better", {"bold": False, "fill": MUTED})], size=17, bold=True)
    f.text(IL, yb + 62, f"Structured UIA JSON for Notepad ({p['notepad_nodes']} nodes, {p['notepad_controls']} controls) "
                        "vs a screenshot an agent would send to a vision model.", size=14, fill=MUTED)
    top = yb + 92
    bmax = 450_000
    sx = (X1 - X0) / bmax
    for v in range(0, 450_001, 100_000):
        x = X0 + v * sx
        f.line(x, top - 4, x, top + len(rows_b) * rh, color=LINE, sw=1)
        f.text(x, top + len(rows_b) * rh + 22, "0" if v == 0 else f"{v // 1000:,} KB", size=13, fill=MUTED,
               anchor="middle")
    for i, (t1, t2, val, col, tcol, note) in enumerate(rows_b):
        y = top + i * rh
        if i % 2 == 0:
            f.rect(IL, y - 2, R - 14 - IL, rh - 2, fill="#FFFFFF", stroke=None, rx=6)
        f.text(IL + 8, y + 18, t1, size=14, bold=True, fill=INK)
        f.text(IL + 8, y + 36, t2, size=13, fill=MUTED)
        bw = max(val * sx, 2)
        f.rect(X0, y + 10, bw, 22, fill=col, stroke=None, rx=3)
        tx = X0 + bw + 8
        w = f.text(tx, y + 26, f"{val:,} B", size=14, bold=True, fill=tcol)
        if note:
            f.text(tx + w + 12, y + 26, note, size=13, fill=EMERALD[2])
    ny = top + len(rows_b) * rh + 50
    f.text(IL, ny, "The screenshot baseline is a full 1920x1080 capture from the Phase 1 benchmark, not the same "
                   "Notepad window;", size=13, fill=MUTED)
    f.text(IL, ny + 20, "it shows the order of magnitude an image costs, while the JSON and delta rows are measured "
                        "on Notepad.", size=13, fill=MUTED)

    f.text(L, H - 16, "Sources: docs/phase3-parallel-benchmark-results.json (win11_notepad_before / _after) and "
                      "docs/phase1-benchmark-results.json (payload_footprint).", size=13, fill=FAINT)
    return f.save("03-latency-and-payload-benchmark", outdir)


if __name__ == "__main__":
    import data
    import pathlib
    print(build(data.get(), data.REPO_ROOT / "docs" / "assets"))
