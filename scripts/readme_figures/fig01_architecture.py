"""01-system-architecture.png: end-to-end mouse-control architecture."""
import sys

from figlib import (AMBER, CORAL, CYAN, EMERALD, FAINT, INDIGO, INK, LINE, MUTED, PANEL, SLATE, C_CYAN,
                    Fig, text_width)


def build(d, outdir):
    W, H = 1100, 1206
    f = Fig(W, H)
    L, R = 30, 1070
    IL, IR = 44, 1056

    lo, hi = d["payload"]["wire_reduction_range_pct"]
    s4 = {r["n"]: r for r in d["s4"]}

    f.text(L, 46, "mouse-control architecture: accessibility-first, dual-layer, multi-cursor", size=24, bold=True)
    f.text(L, 74, "One binary (mouse-control / mc) serves MCP and CLI agents over Windows UI Automation. "
                  "Code reference: main @ ef438dd.", size=14, fill=MUTED)

    def band(y, h, label, fam):
        f.rect(L, y, R - L, h, fill=PANEL, stroke=LINE, rx=14, sw=1.2, name=label)
        f.tag(IL, y + 12, label, fam)

    def harrow(x1, x2, y, color=MUTED):
        f.wire([(x1 + 3, y), (x2 - 4, y)], color=color, sw=2)

    # ------------------------------------------------ band 1: clients
    band(94, 152, "1  CLIENT / AGENT SURFACE", SLATE)
    f.rect(IL, 136, 616, 96, fill=INDIGO[0], stroke=INDIGO[1], rx=10, sw=1.4, name="mcp")
    f.text(IL + 14, 162, [("MCP server over stdio  ", {}), ("mouse-control mcp", {"mono": True, "bold": False})],
           size=16, bold=True, box="mcp")
    f.text(IL + 14, 186, "McpWorkerPool: 8 warm MTA worker threads, FIFO queue of 64 calls", size=14,
           fill=MUTED, box="mcp")
    f.text(IL + 14, 210, "cu_list_windows | cu_structured_snapshot | cu_hybrid_act | cu_multicursor_hub",
           size=13, mono=True, fill=INDIGO[2], box="mcp")
    x2 = IL + 616 + 20
    f.rect(x2, 136, IR - x2, 96, fill=SLATE[0], stroke=SLATE[1], rx=10, sw=1.4, name="cli")
    f.text(x2 + 14, 162, [("CLI  ", {}), ("mouse-control mc / mc", {"mono": True, "bold": False})], size=16, bold=True,
           box="cli")
    f.text(x2 + 14, 186, "windows | snapshot [--diff] | act | hub | ocr", size=13, mono=True, fill=SLATE[2], box="cli")
    f.text(x2 + 14, 210, "one cold process per call, same core", size=14, fill=MUTED, box="cli")

    # arrow band1 -> band2
    f.wire([(550, 246), (550, 282)], color=INDIGO[2], sw=2)
    f.text(562, 270, "observe and act requests", size=13, fill=MUTED)

    # ------------------------------------------------ band 2: observe pipeline
    y2 = 284
    band(y2, 176, "2  OBSERVE PIPELINE", INDIGO)
    bw, gap = 232, (IR - IL - 4 * 232) / 3
    by, bh = y2 + 46, 116
    xs = [IL + i * (bw + gap) for i in range(4)]
    obs = [
        ("list_windows_live", ["per-call PID process cache", ("QueryFullProcessImageNameW", True)], SLATE),
        ("BulkUiaTreeSource", ["single-RPC FindAllBuildCache", "thin_tree, CDP opt-in"], INDIGO),
        ("StructuredSnapshot", ["regions: FxHasher content hash", ("controls: @s<id>:e<n>", True)], INDIGO),
        ("IncrementalDiffEngine", [f"wire bytes -{lo:.1f}% to -{hi:.1f}%", "full fallback above 40% change"],
         EMERALD),
    ]
    for x, (title, rows, fam) in zip(xs, obs):
        f.rect(x, by, bw, bh, fill=fam[0], stroke=fam[1], rx=10, sw=1.4, name=title)
        f.text(x + 14, by + 30, title, size=16, bold=True, box=title)
        yy = by + 58
        for r in rows:
            mono = isinstance(r, tuple)
            f.text(x + 14, yy, r[0] if mono else r, size=13 if mono else 14, mono=mono,
                   fill=fam[2] if mono else MUTED, box=title)
            yy += 24
    for a, b in zip(xs, xs[1:]):
        harrow(a + bw, b, by + bh / 2, color=INDIGO[2])

    # arrow band2 -> band3
    f.wire([(550, y2 + 176), (550, y2 + 176 + 36)], color=INDIGO[2], sw=2)
    f.text(562, y2 + 176 + 24, "act resolves an @ref from the latest snapshot", size=13, fill=MUTED)

    # ------------------------------------------------ band 3: execution & safety
    y3 = y2 + 176 + 38
    B3H = 482
    band(y3, B3H, "3  HYBRID EXECUTION AND SAFETY PIPELINE", EMERALD)
    ay, ah = y3 + 46, 100
    aw = (IR - IL - 2 * 34) / 3
    ax = [IL + i * (aw + 34) for i in range(3)]
    row_a = [
        ("6-tier TargetResolver", ["resolves a saved @ref through", "the control_refs cache"], SLATE),
        ("StaleRef guard", ["ElementFingerprint: bogus ref,", "element gone, bounds shifted"], CORAL),
        ("Dual-layer router", ["UIA pattern available: Layer 1", "otherwise, only if allowed: Layer 2"], INDIGO),
    ]
    for x, (title, rows, fam) in zip(ax, row_a):
        f.rect(x, ay, aw, ah, fill=fam[0], stroke=fam[1], rx=10, sw=1.4, name=title)
        f.text(x + 14, ay + 30, title, size=16, bold=True, box=title)
        f.text(x + 14, ay + 58, rows[0], size=14, fill=MUTED, box=title)
        f.text(x + 14, ay + 80, rows[1], size=14, fill=MUTED, box=title)
    for a, b in zip(ax, ax[1:]):
        harrow(a + aw, b, ay + ah / 2)

    # Layer 1 / Layer 2
    ly, lh = ay + ah + 40, 150
    l1w = 600
    f.rect(IL, ly, l1w, lh, fill=EMERALD[0], stroke=EMERALD[1], rx=10, sw=1.6, name="l1")
    f.pill(IL + 14, ly + 12, "LAYER 1  DEFAULT", fam=EMERALD, size=13, mono=False, bold=True, h=24, fill="#FFFFFF")
    f.text(IL + 14, ly + 62, "Headless UIA control patterns", size=16, bold=True, box="l1")
    px = IL + 14
    for p in ["Invoke", "Value", "Toggle", "SelectionItem", "ExpandCollapse", "Scroll"]:
        px += f.pill(px, ly + 76, p, fam=EMERALD, size=13, fill="#FFFFFF") + 8
    f.text(IL + 14, ly + 130, [("lock: per-HWND WindowActionMutex  ", {}),
                               ("Local\\computer-use-hwnd-<hwnd>", {"mono": True, "fill": EMERALD[2]})],
           size=14, fill=MUTED, box="l1")

    l2x = IL + l1w + 32
    f.rect(l2x, ly, IR - l2x, lh, fill=AMBER[0], stroke=AMBER[1], rx=10, sw=1.6, name="l2")
    f.pill(l2x + 14, ly + 12, "LAYER 2  GUARDED FALLBACK", fam=AMBER, size=13, mono=False, bold=True, h=24,
           fill="#FFFFFF")
    f.text(l2x + 14, ly + 62, "Physical input, opt-in only", size=16, bold=True, box="l2")
    f.text(l2x + 14, ly + 88, "SendInput, DPI-calibrated", size=14, fill=MUTED, box="l2")
    f.text(l2x + 14, ly + 110, "PhysicalInputMutex (Layer 2 only)", size=14, fill=MUTED, box="l2")
    f.text(l2x + 14, ly + 132, "targeted BitBlt crop and OCR", size=14, fill=MUTED, box="l2")

    rx3 = ax[2]
    f.wire([(rx3 + 70, ay + ah), (rx3 + 70, ay + ah + 20), (IL + 300, ay + ah + 20), (IL + 300, ly - 3)],
           color=EMERALD[2], sw=2)
    f.wire([(rx3 + aw - 60, ay + ah), (rx3 + aw - 60, ly - 3)], color=AMBER[2], sw=2, dash="6 4")

    # verifier + error contract
    vy, vh = ly + lh + 36, 96
    vw = 600
    f.rect(IL, vy, vw, vh, fill=SLATE[0], stroke=SLATE[1], rx=10, sw=1.4, name="ver")
    f.text(IL + 14, vy + 30, "Post-action UiaVerifier", size=16, bold=True, box="ver")
    f.text(IL + 14, vy + 56, "re-reads the target with bounded exponential backoff", size=14, fill=MUTED, box="ver")
    f.text(IL + 14, vy + 80, [("success verdict: ", {}), ("delivered_verified", {"mono": True, "fill": EMERALD[2]})],
           size=14, fill=MUTED, box="ver")
    ex = IL + vw + 32
    f.rect(ex, vy, IR - ex, vh, fill=CORAL[0], stroke=CORAL[1], rx=10, sw=1.4, name="err")
    f.text(ex + 14, vy + 30, "Error contract", size=16, bold=True, box="err")
    f.text(ex + 14, vy + 56, "TIMEOUT, STALE_REF, WINDOW_NOT_FOUND", size=13, mono=True, fill=CORAL[2], box="err")
    f.text(ex + 14, vy + 80, "delivery=not_delivered, retry=safe", size=13, mono=True, fill=CORAL[2], box="err")
    f.wire([(IL + 300, ly + lh), (IL + 300, vy - 3)], color=EMERALD[2], sw=2)
    f.wire([(l2x + 90, ly + lh), (l2x + 90, ly + lh + 18), (IL + 470, ly + lh + 18), (IL + 470, vy - 3)],
           color=AMBER[2], sw=2, dash="6 4")
    f.wire([(IL + vw + 3, vy + vh / 2), (ex - 4, vy + vh / 2)], color=CORAL[2], sw=2)

    # ------------------------------------------------ band 4: telemetry
    y4 = y3 + B3H + 38
    f.text(IL + 472, y3 + B3H + 26, "cursor update per action", size=13, fill=MUTED)
    band(y4, 140, "4  MULTI-AGENT CONCURRENCY TELEMETRY", CYAN)
    hy, hh = y4 + 48, 80
    f.wire([(IL + 460, vy + vh), (IL + 460, hy - 3)], color=CYAN[2], sw=2)
    f.rect(IL, hy, 600, hh, fill=CYAN[0], stroke=CYAN[1], rx=10, sw=1.4, name="hub")
    f.text(IL + 14, hy + 30, [("MultiCursorHub", {}),
                              (f"   Named Pipe IPC, RTT P50 {s4[4]['rtt_p50_us']} \u00b5s (N=4), "
                               f"{s4[8]['rtt_p50_us']} \u00b5s (N=8)", {"bold": False, "fill": MUTED})],
           size=16 if False else 15, bold=True, box="hub")
    f.text(IL + 14, hy + 58, [("try_connect_fast", {"mono": True, "fill": CYAN[2]}),
                              (" skips in under 0.2 ms when no hub is running", {})],
           size=14, fill=MUTED, box="hub")
    ox = IL + 600 + 32
    f.rect(ox, hy, IR - ox, hh, fill=CYAN[0], stroke=CYAN[1], rx=10, sw=1.4, name="ovl")
    f.text(ox + 14, hy + 30, "Win32 click-through overlay", size=15, bold=True, box="ovl")
    f.text(ox + 14, hy + 58, "one colored cursor and name per agent", size=14, fill=MUTED, box="ovl")
    f.wire([(IL + 600 + 3, hy + hh / 2), (ox - 4, hy + hh / 2)], color=CYAN[2], sw=2)

    f.text(L, H - 18, "Names from crates/core, crates/windows, src/mcp and src/dispatch/cu.rs. Figures from "
                      "docs/phase3-parallel-benchmark-results.json (Win11 Notepad tiers, S4).", size=13, fill=FAINT)
    return f.save("01-system-architecture", outdir)


if __name__ == "__main__":
    import data
    import pathlib
    print(build(data.get(), data.REPO_ROOT / "docs" / "assets"))
