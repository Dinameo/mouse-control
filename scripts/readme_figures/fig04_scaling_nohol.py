"""04-parallel-scaling-and-no-hol.png: throughput scaling and the SCALE-NO-HOL proof."""
from figlib import (AMBER, CORAL, CYAN, EMERALD, FAINT, INDIGO, INK, LINE, MUTED, PANEL, SLATE, C_AFTER,
                    C_BEFORE, C_CORAL, Fig, esc)


def bar_chart(f, x, y, w, title, sub, groups, ymax, ticks, unit, badges, fmt_b, fmt_a):
    """groups: list of (n, before, after). Draws title, plot, badges and a value table."""
    f.text(x, y, title, size=15, bold=True)
    f.text(x, y + 22, sub, size=13, fill=MUTED)
    AX = x + 46                     # y-axis labels live left of AX
    PW = w - 46
    top, PH = y + 64, 176
    base = top + PH
    for t in ticks:
        yy = base - t / ymax * PH
        f.line(AX, yy, x + w, yy, color=LINE, sw=1)
        f.text(AX - 8, yy + 5, f"{t:g}", size=13, fill=MUTED, anchor="end")
    f.text(AX - 8, top - 22, unit, size=13, fill=MUTED, anchor="end")
    gw = PW / len(groups)
    bw = min(30, gw * 0.3)
    for i, (n, b, a) in enumerate(groups):
        cx = AX + gw * i + gw / 2
        hb = max(b / ymax * PH, 1.5)
        ha = max(a / ymax * PH, 1.5)
        f.rect(cx - bw - 2, base - hb, bw, hb, fill=C_BEFORE, stroke=None, rx=2)
        f.rect(cx + 2, base - ha, bw, ha, fill=C_AFTER, stroke=None, rx=2)
        f.text(cx, top - 8 if False else min(base - max(hb, ha) - 10, base - 20), badges[i], size=13, bold=True,
               fill=EMERALD[2], anchor="middle")
        f.text(cx, base + 22, f"N={n}", size=13, bold=True, fill=INK, anchor="middle")
        f.text(cx, base + 44, fmt_b(b), size=13, fill=AMBER[2], anchor="middle")
        f.text(cx, base + 64, fmt_a(a), size=13, fill=EMERALD[2], anchor="middle", bold=True)
    f.line(AX, base, x + w, base, color="#94A3B8", sw=1.2)
    f.text(AX - 8, base + 44, "before", size=13, fill=AMBER[2], anchor="end")
    f.text(AX - 8, base + 64, "after", size=13, fill=EMERALD[2], anchor="end", bold=True)


def build(d, outdir):
    W, H = 1100, 956
    f = Fig(W, H)
    L, R = 30, 1070
    IL, IR = 44, 1056

    f.text(L, 46, "Parallel scaling and zero head-of-line blocking", size=24, bold=True)
    f.text(L, 74, "Agents act on separate windows, each on its own UI thread (distinct TIDs = N).", size=14,
           fill=MUTED)

    # ------------------------------------------------------------ panel A
    ya = 96
    PA = 430
    f.rect(L, ya, R - L, PA, fill=PANEL, stroke=LINE, rx=14)
    f.text(IL, ya + 34, [("A  ", {"fill": INDIGO[2]}), ("Throughput as agents are added", {}),
                         ("   higher is better", {"bold": False, "fill": MUTED})], size=17, bold=True)
    lx, ly = IL, ya + 64
    f.rect(lx, ly - 12, 22, 14, fill=C_BEFORE, stroke=None, rx=3)
    lx += 30
    lx += f.text(lx, ly, f"Before ({d['meta']['before_sha']})", size=13) + 22
    f.rect(lx, ly - 12, 22, 14, fill=C_AFTER, stroke=None, rx=3)
    lx += 30
    lx += f.text(lx, ly, "After (Phase 3)", size=13) + 22
    f.text(lx, ly, "Green numbers above bars: the badge named under each title.", size=13, fill=MUTED)

    cw = (IR - IL - 2 * 34) / 3
    cy = ya + 106
    np_ = d["notepad_tput"]
    bar_chart(f, IL, cy, cw, "Win11 Notepad, warm MCP act",
              "cu_hybrid_act ops/s. Badge: after / before",
              [(r["n"], r["before"], r["after"]) for r in np_], 250, (0, 50, 100, 150, 200, 250), "ops/s",
              [f"{r['after'] / r['before']:.1f}x" for r in np_], lambda v: f"{v:.2f}", lambda v: f"{v:.2f}")
    s2 = d["s2"]
    bar_chart(f, IL + cw + 34, cy, cw, "S2 Layer-1 act, fixture",
              "ops/s. Badge: S(N), after vs N=1",
              [(r["n"], r["before"], r["after"]) for r in s2], 300, (0, 100, 200, 300), "ops/s",
              [f"{r['s_n_after']:.2f}x" for r in s2], lambda v: f"{v:.1f}", lambda v: f"{v:.1f}")
    s5 = d["s5"]
    bar_chart(f, IL + 2 * (cw + 34), cy, cw, "S5 warm MCP, 5-op cycle",
              "cycles/s. Badge: cycle P50 before / after",
              [(r["n"], r["before"], r["after"]) for r in s5], 12, (0, 4, 8, 12), "cyc/s",
              [f"{r['cycle_speedup']:.2f}x" for r in s5], lambda v: f"{v:.2f}", lambda v: f"{v:.2f}")

    # ------------------------------------------------------------ panel B
    yb = ya + PA + 24
    PB = 360
    f.rect(L, yb, R - L, PB, fill=PANEL, stroke=LINE, rx=14)
    f.text(IL, yb + 34, [("B  ", {"fill": INDIGO[2]}), ("SCALE-NO-HOL: W1 is locked, W2 to W4 still act", {}),
                         ], size=17, bold=True)
    hol = d["hol"]
    f.text(IL, yb + 60, [("Probe holds ", {}), ("Local\\computer-use-hwnd-<W1>", {"mono": True, "fill": CYAN[2]}),
                         (", then fires calls at W2 to W4 in parallel with timeout_ms = 400.", {})],
           size=14, fill=MUTED)

    PX0, PX1 = 262, 616
    vmax = 450.0
    sx = (PX1 - PX0) / vmax

    def xm(v):
        return PX0 + v * sx

    top = yb + 100
    rh = 50
    rows = [
        ("MCP wave", "3 x warm MCP, W2 to W4", hol["mcp"], "mcp"),
        ("CLI wave", "3 x cold CLI, W2 to W4", hol["cli"], "cli"),
        ("Mixed wave", "2 x MCP + 1 x CLI", hol["mixed"], "mixed"),
    ]
    for i in range(4):
        y = top + i * rh
        f.rect(IL, y, 784 - IL, rh - 6, fill="#FFFFFF", stroke=LINE, rx=8, sw=1)
    for t in (0, 100, 200, 300, 400):
        f.line(xm(t), top - 6, xm(t), top + 4 * rh - 6, color=LINE, sw=1)
        f.text(xm(t), top + 4 * rh + 16, f"{t} ms", size=13, fill=MUTED, anchor="middle")
    for i, (t1, t2, wv, _) in enumerate(rows):
        y = top + i * rh
        f.text(IL + 12, y + 19, t1, size=14, bold=True)
        f.text(IL + 12, y + 37, t2, size=13, fill=MUTED)
        cyy = y + (rh - 6) / 2
        for k, c in enumerate(wv["calls"]):
            dy = (k - 1) * 8
            col = "#10B981"
            stroke = "#047857" if c["iface"] == "mcp" else "#065F46"
            shape = (f'<circle cx="{xm(c["rtt"]):.1f}" cy="{cyy + dy:.1f}" r="6" fill="{col}" stroke="{stroke}" '
                     f'stroke-width="1.2"/>') if c["iface"] == "mcp" else (
                f'<rect x="{xm(c["rtt"]) - 6:.1f}" y="{cyy + dy - 6:.1f}" width="12" height="12" rx="2" '
                f'fill="#34D399" stroke="{stroke}" stroke-width="1.2"/>')
            f.raw(shape)
        f.text(628, y + 19, f"{wv['passed']}/{wv['total']} under 400 ms", size=13, bold=True, fill=EMERALD[2])
        f.text(628, y + 37, f"max {wv['max_rtt']:.2f} ms", size=13, fill=INK)
    # negative control row
    y = top + 3 * rh
    f.text(IL + 12, y + 19, "W1 contender", size=14, bold=True, fill=CORAL[2])
    f.text(IL + 12, y + 37, "negative control, lock held", size=13, fill=MUTED)
    cyy = y + (rh - 6) / 2
    for k, (key, iface) in enumerate([("neg_mcp", "mcp"), ("neg_mcp_busy", "mcp"), ("neg_cli", "cli")]):
        v = hol[key]["rtt"]
        x = xm(v)
        dy = (k - 1) * 8
        f.raw(f'<path d="M{x - 5:.1f},{cyy + dy - 5:.1f} L{x + 5:.1f},{cyy + dy + 5:.1f} M{x + 5:.1f},{cyy + dy - 5:.1f} '
              f'L{x - 5:.1f},{cyy + dy + 5:.1f}" stroke="{C_CORAL}" stroke-width="2.6" stroke-linecap="round"/>')
    disp = hol["neg_mcp"]["disposition"]
    f.text(628, y + 19, f"3/3 {hol['neg_mcp']['code']}", size=13, bold=True, fill=CORAL[2], mono=True)
    f.text(628, y + 37, f"{disp['delivery']}, {disp['retry']}", size=13, fill=INK)
    f.line(xm(400), top - 10, xm(400), top + 4 * rh - 4, color=C_CORAL, sw=2, dash="6 4")

    # key under plot
    ky = top + 4 * rh + 44
    f.raw(f'<circle cx="{IL + 8}" cy="{ky - 5}" r="6" fill="#10B981" stroke="#047857" stroke-width="1.2"/>')
    kx = IL + 22
    kx += f.text(kx, ky, "MCP call, delivered_verified", size=13, fill=MUTED) + 20
    f.raw(f'<rect x="{kx}" y="{ky - 11}" width="12" height="12" rx="2" fill="#34D399" stroke="#065F46" '
          f'stroke-width="1.2"/>')
    kx += 20
    kx += f.text(kx, ky, "CLI call, delivered_verified", size=13, fill=MUTED) + 20
    f.raw(f'<path d="M{kx},{ky - 10} L{kx + 10},{ky} M{kx + 10},{ky - 10} L{kx},{ky}" stroke="{C_CORAL}" '
          f'stroke-width="2.6" stroke-linecap="round"/>')
    kx += 18
    kx += f.text(kx, ky, "rejected before delivery, retry safe", size=13, fill=MUTED) + 20
    f.line(kx, ky - 5, kx + 22, ky - 5, color=C_CORAL, sw=2, dash="6 4")
    f.text(kx + 30, ky, "timeout_ms = 400", size=13, fill=MUTED)

    # S4 box
    s4 = {r["n"]: r for r in d["s4"]}
    bx, by, bw, bh = 804, yb + 86, IR - 804, 236
    f.rect(bx, by, bw, bh, fill=CYAN[0], stroke=CYAN[1], rx=10, sw=1.4, name="s4")
    f.text(bx + 14, by + 28, "S4  MultiCursorHub IPC", size=15, bold=True, box="s4")
    f.text(bx + 14, by + 48, "Named Pipe RTT P50, mixed load", size=13, fill=MUTED, box="s4")
    f.text(bx + 14, by + 88, f"{s4[4]['rtt_p50_us']} \u00b5s", size=28, bold=True, fill=CYAN[2], box="s4")
    f.text(bx + 136, by + 88, f"N={s4[4]['n']}", size=14, fill=MUTED, box="s4")
    f.text(bx + 14, by + 128, f"{s4[8]['rtt_p50_us']} \u00b5s", size=28, bold=True, fill=CYAN[2], box="s4")
    f.text(bx + 136, by + 128, f"N={s4[8]['n']}", size=14, fill=MUTED, box="s4")
    errs = sum(r["ipc_errors"] for r in d["s4"])
    msgs = sum(r["msgs"] for r in d["s4"])
    f.text(bx + 14, by + 162, f"ipc_error_count = {errs}", size=13, mono=True, fill=INK, box="s4")
    ok = all(r["profile_ok"] for r in d["s4"])
    f.text(bx + 14, by + 184, f"profile_integrity_verified", size=13, mono=True, fill=INK, box="s4")
    f.text(bx + 14, by + 204, f"  = {str(ok).lower()}", size=13, mono=True, fill=INK, box="s4")
    f.text(bx + 14, by + 226, f"{msgs:,} IPC messages in total", size=13, fill=MUTED, box="s4")

    f.text(L, H - 16, "Sources: docs/phase3-parallel-benchmark-results.json: win11_notepad_*, s1_s4_* (S2, S4), "
                      "s5_* (warm_mcp_stdio), hol_probe_after.", size=13, fill=FAINT)
    return f.save("04-parallel-scaling-and-no-hol", outdir)


if __name__ == "__main__":
    import data
    import pathlib
    print(build(data.get(), data.REPO_ROOT / "docs" / "assets"))
