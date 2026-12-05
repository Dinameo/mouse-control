"""02-concurrency-and-locking-flow.png: legacy global lock vs Phase 3 per-HWND locking."""
from figlib import (AMBER, CORAL, CYAN, EMERALD, FAINT, INDIGO, INK, LINE, MUTED, PANEL, SLATE, C_CORAL,
                    Fig)


def build(d, outdir):
    W, H = 1100, 1010
    f = Fig(W, H)
    L, R = 30, 1070
    IL = 44
    LX = 252           # timeline start
    TX1 = 1012         # timeline end
    LANE_H, BAR_H = 46, 30

    lat = {r["label"]: r for r in d["latency"]}
    tp = {r["n"]: r for r in d["notepad_tput"]}
    hol = d["hol"]

    f.text(L, 46, "Legacy global action lock vs Phase 3 two-tier per-HWND locking", size=24, bold=True)
    f.text(L, 74, "Agents act on separate Notepad windows W1 to W4 while a contender also targets W1.",
           size=14, fill=MUTED)

    def lane_label(y, who, win):
        f.text(IL + 8, y + BAR_H / 2 + 5, [(who, {"bold": True}), ("  \u2192  ", {}), (win, {"mono": True})],
               size=14, fill=INK)

    def lanes_bg(y0, n):
        for i in range(n):
            y = y0 + i * LANE_H
            f.rect(IL, y - 6, R - 14 - IL, LANE_H - 4, fill="#FFFFFF", stroke=LINE, rx=8, sw=1)

    # ------------------------------------------------------------ BEFORE
    ya = 96
    f.rect(L, ya, R - L, 372, fill=PANEL, stroke=LINE, rx=14, name="pa")
    f.tag(IL, ya + 14, "BEFORE  117e0fb", AMBER)
    f.pill(IL + 168, ya + 14, "schematic: order of events, not to scale", fam=SLATE, size=13, mono=False, h=24,
           fill="#FFFFFF")
    f.text(IL, ya + 68, [("One named mutex ", {}), ("Local\\AgentDesktopCuActV1", {"mono": True, "fill": AMBER[2]}),
                         (" wraps every complete action (re-resolve the @ref, act, verify).", {})],
           size=14, fill=INK2 if False else INK)
    f.text(IL, ya + 92, "Its own code comment: it \u201cconservatively serializes actions on different windows too\u201d.",
           size=14, fill=MUTED)
    y0 = ya + 118
    lanes_bg(y0, 4)
    seg = (TX1 - LX) / 4
    rows = [("Agent A", "W1"), ("Agent B", "W2"), ("Agent C", "W3"), ("Contender", "W1")]
    for i, (who, win) in enumerate(rows):
        y = y0 + i * LANE_H
        lane_label(y, who, win)
        if i:
            f.hatch(LX, y, seg * i - 4, BAR_H, "#FCD34D", rx=5)
            f.text(LX + 10, y + 20, "waits for the global lock", size=13, fill=AMBER[2], bold=True, halo="#FFFFFF")
        x = LX + seg * i
        f.rect(x, y, seg - 4, BAR_H, fill="#FDE68A", stroke="#F59E0B", rx=5, sw=1.2, name=f"a{i}")
        f.text(x + 10, y + 20, f"acts on {win}, holds the lock", size=13, fill=INK, box=f"a{i}")
    yb = y0 + 4 * LANE_H + 12
    f.rect(IL, yb, R - 14 - IL, 54, fill=AMBER[0], stroke=AMBER[1], rx=8, sw=1, name="mb")
    n1, n4 = lat["Warm MCP cu_hybrid_act, N=1"], lat["Warm MCP cu_hybrid_act, N=4"]
    f.text(IL + 14, yb + 22, [("Measured before", {"bold": True}),
                              ("  Win11 Notepad, warm MCP cu_hybrid_act P50: ", {}),
                              (f"{n1['before']:.2f} ms", {"bold": True}), (" at N=1, ", {}),
                              (f"{n4['before']:.2f} ms", {"bold": True}), (" at N=4", {})],
           size=14, fill=INK, box="mb")
    f.text(IL + 14, yb + 44, f"Throughput only grows from {tp[1]['before']:.2f} to {tp[4]['before']:.2f} ops/s "
                             f"when 4 agents act on 4 different windows.", size=14, fill=MUTED, box="mb")

    # ------------------------------------------------------------ AFTER
    yA = ya + 372 + 24
    PH = 446
    f.rect(L, yA, R - L, PH, fill=PANEL, stroke=LINE, rx=14, name="pb")
    f.tag(IL, yA + 14, "AFTER  Phase 3", EMERALD)
    f.pill(IL + 150, yA + 14, "measured: SCALE-NO-HOL probe, MCP wave, to scale", fam=SLATE, size=13, mono=False,
           h=24, fill="#FFFFFF")
    f.text(IL, yA + 68, [("Tier 1: ", {"bold": True}),
                         ("Local\\computer-use-hwnd-<hwnd>", {"mono": True, "fill": EMERALD[2]}),
                         (" per window.  ", {}), ("Tier 2: ", {"bold": True}),
                         ("Local\\computer-use-physical-input", {"mono": True, "fill": AMBER[2]}),
                         (" only for Layer 2.", {})], size=14, fill=INK)
    f.text(IL, yA + 92, f"W1 to W4 run on {hol['distinct_tids_W1_W4']} distinct UI threads. "
                        "Same-window calls stay serialized and atomic.", size=14, fill=MUTED)
    y0 = yA + 118
    lanes_bg(y0, 5)
    ms = (TX1 - LX) / 400.0

    def xm(v):
        return LX + v * ms

    mcp_calls = hol["mcp"]["calls"]
    lane_label(y0, "Holder", "W1")
    f.rect(LX, y0, TX1 - LX, BAR_H, fill=CYAN[0], stroke=CYAN[1], rx=5, sw=1.2, name="hold")
    f.text(LX + 10, y0 + 20, [("holds ", {}), ("Local\\computer-use-hwnd-<W1>", {"mono": True}),
                              (" for the whole probe", {})], size=13, fill=CYAN[2], box="hold")
    for i, (who, win) in enumerate([("Agent B", "W2"), ("Agent C", "W3"), ("Agent D", "W4")]):
        y = y0 + (i + 1) * LANE_H
        lane_label(y, who, win)
        c = mcp_calls[i]
        f.rect(LX, y, xm(c["rtt"]) - LX, BAR_H, fill="#6EE7B7", stroke="#10B981", rx=5, sw=1.2)
        f.text(xm(c["rtt"]) + 10, y + 20, [(f"{c['rtt']:.1f} ms", {"bold": True}), ("  ", {}),
                                           (c["verdict"], {"mono": True, "fill": EMERALD[2]})], size=13, fill=INK)
    y = y0 + 4 * LANE_H
    lane_label(y, "Contender", "W1")
    neg = hol["neg_mcp"]
    f.hatch(LX, y, xm(neg["rtt"]) - LX, BAR_H, "#FDA4AF", rx=5)
    f.text(xm(neg["rtt"]) + 10, y + 20,
           [(neg["code"], {"bold": True, "mono": True, "fill": CORAL[2]}),
            (f" at {neg['rtt']:.2f} ms  ", {"bold": True}),
            (f"delivery={neg['disposition']['delivery']}, retry={neg['disposition']['retry']}",
             {"mono": True, "fill": CORAL[2]})], size=13, fill=INK)
    # axis
    ay = y0 + 5 * LANE_H - 2
    f.line(LX, ay, TX1, ay, color="#94A3B8", sw=1.2)
    for v in (0, 100, 200, 300, 400):
        f.line(xm(v), ay, xm(v), ay + 6, color="#94A3B8", sw=1.2)
        f.text(xm(v), ay + 24, f"{v} ms", size=13, fill=MUTED, anchor="middle")
    f.line(xm(400), y0 - 8, xm(400), ay, color=C_CORAL, sw=2, dash="6 4")

    nb = ay + 40
    f.rect(IL, nb, R - 14 - IL, 54, fill=EMERALD[0], stroke=EMERALD[1], rx=8, sw=1, name="na")
    cli, mix = hol["cli"], hol["mixed"]
    f.text(IL + 14, nb + 22, [("All waves under the 400 ms timeout while W1 is locked", {"bold": True}),
                              (f":  MCP {hol['mcp']['passed']}/{hol['mcp']['total']} (max {hol['mcp']['max_rtt']:.2f} ms), "
                               f"CLI {cli['passed']}/{cli['total']} (max {cli['max_rtt']:.2f} ms), "
                               f"mixed {mix['passed']}/{mix['total']} (max {mix['max_rtt']:.2f} ms)", {})],
           size=14, fill=INK, box="na")
    f.text(IL + 14, nb + 44, f"After release W1 recovers in {hol['recovery']['mcp']:.2f} ms (MCP) and "
                             f"{hol['recovery']['cli']:.2f} ms (CLI). Dashed red line: timeout_ms = 400.",
           size=14, fill=MUTED, box="na")

    # legend
    ly = yA + PH + 30
    x = IL
    for kind, label in [("legacy", "acts under the global lock"), ("run", "acts under its window lock"),
                        ("wait", "waits on a lock"), ("hold", "W1 lock held"), ("rej", "rejected, not delivered")]:
        if kind == "legacy":
            f.rect(x, ly - 13, 26, 16, fill="#FDE68A", stroke="#F59E0B", rx=3, sw=1)
        elif kind == "run":
            f.rect(x, ly - 13, 26, 16, fill="#6EE7B7", stroke="#10B981", rx=3, sw=1)
        elif kind == "wait":
            f.hatch(x, ly - 13, 26, 16, "#FCD34D", rx=3)
        elif kind == "hold":
            f.rect(x, ly - 13, 26, 16, fill=CYAN[0], stroke=CYAN[1], rx=3, sw=1)
        else:
            f.hatch(x, ly - 13, 26, 16, "#FDA4AF", rx=3)
        x += 34
        x += f.text(x, ly, label, size=13, fill=MUTED) + 22
    f.text(L, H - 16, "Before: global mutex in crates/windows/src/control/interprocess_lock.rs @ 117e0fb. "
                      "After: docs/phase3-parallel-benchmark-results.json, hol_probe_after.", size=13, fill=FAINT)
    return f.save("02-concurrency-and-locking-flow", outdir)


if __name__ == "__main__":
    import data
    import pathlib
    print(build(data.get(), data.REPO_ROOT / "docs" / "assets"))
