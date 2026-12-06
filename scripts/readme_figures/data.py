"""Extract every number drawn on the charts straight from the repository JSON.

Usage: python data.py [--repo <path to computer-use checkout>]
       (or set CU_REPO; defaults to the repository that contains this file).
       Writes build/data-extract.json next to this file and asserts that each
       value matches the figures quoted in README.md.
"""
import argparse
import json
import os
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent


def r2(x):
    return round(float(x), 2)


def r1(x):
    return round(float(x), 1)


def load(repo):
    repo = pathlib.Path(repo)
    p3 = json.loads((repo / "docs" / "phase3-parallel-benchmark-results.json").read_text(encoding="utf-8"))
    p1 = json.loads((repo / "docs" / "phase1-benchmark-results.json").read_text(encoding="utf-8"))
    return p1, p3


def extract(repo):
    p1, p3 = load(repo)
    nb, na = p3["win11_notepad_before"], p3["win11_notepad_after"]

    def pm(side, iface, op, n):
        return side["parallel_matrix"][iface][op][f"N{n}"]

    def p50(side, iface, op, n):
        return pm(side, iface, op, n)["per_call_rtt_ms"]["p50_median"]

    def tier(side, t, key):
        return side["tier_comparison"][t][key]["p50_median"]

    T2, T3 = "tier2_winui3_notepad_1tab", "tier3_winui3_notepad_large"

    lat_raw = [
        ("Warm MCP cu_hybrid_act, N=1", p50(nb, "mcp", "act_set_value", 1), p50(na, "mcp", "act_set_value", 1)),
        ("Warm MCP cu_hybrid_act, N=4", p50(nb, "mcp", "act_set_value", 4), p50(na, "mcp", "act_set_value", 4)),
        ("MCP cu_list_windows, N=1", p50(nb, "mcp", "list_windows", 1), p50(na, "mcp", "list_windows", 1)),
        ("Snapshot 13 tabs + Settings, MCP full", tier(nb, T3, "mcp_full_rtt_ms"), tier(na, T3, "mcp_full_rtt_ms")),
        ("Snapshot 1 tab, MCP full", tier(nb, T2, "mcp_full_rtt_ms"), tier(na, T2, "mcp_full_rtt_ms")),
        ("Snapshot 1 tab, MCP delta", tier(nb, T2, "mcp_delta_rtt_ms"), tier(na, T2, "mcp_delta_rtt_ms")),
        ("Cold CLI cu act, N=1", p50(nb, "cli", "act_set_value", 1), p50(na, "cli", "act_set_value", 1)),
        ("Cold CLI cu act, N=4", p50(nb, "cli", "act_set_value", 4), p50(na, "cli", "act_set_value", 4)),
    ]
    latency = [
        {"label": l, "before": r2(b), "after": r2(a), "speedup": r2(b / a)} for l, b, a in lat_raw
    ]

    t2a, t3a = na["tier_comparison"][T2], na["tier_comparison"][T3]
    pf = p1["payload_footprint"]
    payload = {
        "screenshot_png_bytes": pf["screenshot_png_bytes"],
        "screenshot_base64_bytes": pf["screenshot_base64_bytes"],
        "screenshot_resolution": p1["observe_latency_ms"]["local_screenshot_capture_and_png_encode"]["resolution"],
        "mcp_full": t2a["mcp_full_wire_bytes"],
        "mcp_delta": t2a["mcp_delta_wire_bytes"],
        "mcp_reduction_pct": t2a["mcp_wire_reduction_pct"],
        "cli_full": t2a["cli_full_payload_bytes"],
        "cli_delta": t2a["cli_delta_payload_bytes"],
        "cli_reduction_pct": t2a["cli_payload_reduction_pct"],
        "notepad_nodes": t2a["nodes_observed"],
        "notepad_controls": t2a["control_count"],
        "wire_reduction_range_pct": [
            min(t2a["mcp_wire_reduction_pct"], t3a["mcp_wire_reduction_pct"],
                t2a["cli_payload_reduction_pct"], t3a["cli_payload_reduction_pct"]),
            max(t2a["mcp_wire_reduction_pct"], t3a["mcp_wire_reduction_pct"],
                t2a["cli_payload_reduction_pct"], t3a["cli_payload_reduction_pct"]),
        ],
    }

    notepad_tput = [
        {"n": n,
         "before": pm(nb, "mcp", "act_set_value", n)["throughput_ops_per_sec"],
         "after": pm(na, "mcp", "act_set_value", n)["throughput_ops_per_sec"]}
        for n in (1, 2, 4)
    ]
    s2b = {r["n_agents"]: r for r in p3["s1_s4_before"]["s2_act"]["runs"]}
    s2a = {r["n_agents"]: r for r in p3["s1_s4_after"]["s2_act"]["runs"]}
    s2 = [
        {"n": n, "tids": s2a[n]["distinct_tids"],
         "before": r1(s2b[n]["throughput_ops_per_sec"]), "after": r1(s2a[n]["throughput_ops_per_sec"]),
         "s_n_after": r2(s2a[n]["speedup_s_n"])}
        for n in (1, 2, 4, 8)
    ]
    s5b = {r["n_agents"]: r for r in p3["s5_before"]["interfaces"]["warm_mcp_stdio"]["runs"]}
    s5a = {r["n_agents"]: r for r in p3["s5_after"]["interfaces"]["warm_mcp_stdio"]["runs"]}
    s5 = [
        {"n": n, "tids": s5a[n]["distinct_tids"],
         "before": s5b[n]["cycles_per_sec"], "after": s5a[n]["cycles_per_sec"],
         "cycle_p50_before": r2(s5b[n]["cycle_total_ms"]["p50"]) if "p50" in s5b[n]["cycle_total_ms"] else None,
         "cycle_p50_after": r2(s5a[n]["cycle_total_ms"]["p50"]) if "p50" in s5a[n]["cycle_total_ms"] else None,
         "cycle_speedup": r2(p3["s5_before"]["comparison_by_n"][f"n_{n}"]["mcp_cycle_p50_ms"]
                             / p3["s5_after"]["comparison_by_n"][f"n_{n}"]["mcp_cycle_p50_ms"])}
        for n in (1, 2, 4, 8)
    ]

    hol = p3["hol_probe_after"]
    neg = hol["negative_control_w1_blocked"]

    def wave(key):
        w = hol[key]
        return {"passed": w["passed_under_400ms"], "total": w["total"], "max_rtt": r2(w["max_rtt_ms"]),
                "batch_wall": r2(w["batch_wall_ms"]),
                "calls": [{"iface": c.get("interface", key.split("_")[0]), "rtt": r2(c["rtt_ms"]),
                           "verdict": c["verdict_or_error"]} for c in w["calls"]]}

    holsum = {
        "held_mutex_name": hol["held_mutex_name"],
        "mcp": wave("mcp_wave_W2_W4"), "cli": wave("cli_wave_W2_W4"), "mixed": wave("mixed_wave_W2_W4"),
        "neg_mcp": {"code": neg["mcp_detail"]["error_code"], "rtt": r2(neg["mcp_detail"]["rtt_ms"]),
                    "disposition": neg["mcp_detail"]["error"]["disposition"]},
        "neg_cli": {"code": neg["cli_detail"]["error_code"], "rtt": r2(neg["cli_detail"]["rtt_ms"]),
                    "disposition": neg["cli_detail"]["error"]["disposition"]},
        "neg_mcp_busy": {"code": neg["mcp_window_busy_detail"]["error_code"],
                         "rtt": r2(neg["mcp_window_busy_detail"]["rtt_ms"]),
                         "kind": neg["mcp_window_busy_detail"]["structured_error"]["details"]["kind"],
                         "disposition": neg["mcp_window_busy_detail"]["structured_error"]["disposition"]},
        "recovery": {"mcp": r2(hol["post_release_w1_recovery"]["mcp_rtt_ms"]),
                     "cli": r2(hol["post_release_w1_recovery"]["cli_rtt_ms"])},
        "gate_passed": hol["gate_scale_no_hol_passed"],
        "mutex_released_cleanly": hol["mutex_released_cleanly"],
        "distinct_tids_W1_W4": na["isolation_and_cleanup"]["distinct_tids_W1_to_W4"],
    }
    s4 = [{"n": r["n_agents"], "rtt_p50_us": r["hub_ipc_rtt_us"]["p50"], "ipc_errors": r["ipc_error_count"],
           "profile_ok": r["profile_integrity_verified"], "tids": r["distinct_tids"],
           "overwrites": r["profile_overwritten_count"], "cross_blocking": r["cross_blocking_detected"],
           "msgs": r["total_ipc_messages"]}
          for r in p3["s1_s4_after"]["s4_hub_mixed"]["runs"]]

    md = p3["metadata"]
    meta = {
        "before_sha": md["before_commit_sha"][:7],
        "after_sha_s1_s4": md["after_commit_sha"][:7],
        "after_sha_s5": p3["s5_after"]["commit_sha"][:7],
        "after_sha_notepad": na["metadata"]["commit_sha"][:7],
        "cpu": md["cpu"], "notepad": md["notepad_version"],
    }
    return {"meta": meta, "latency": latency, "payload": payload, "notepad_tput": notepad_tput,
            "s2": s2, "s5": s5, "hol": holsum, "s4": s4}


# Values quoted in README.md; every one must match the JSON.
EXPECTED_LATENCY = {
    "Warm MCP cu_hybrid_act, N=1": (492.25, 5.52, 89.21),
    "Warm MCP cu_hybrid_act, N=4": (914.22, 16.46, 55.53),
    "Snapshot 13 tabs + Settings, MCP full": (873.83, 51.07, 17.11),
    "Snapshot 1 tab, MCP full": (401.15, 59.42, 6.75),
    "Snapshot 1 tab, MCP delta": (426.19, 56.45, 7.55),
    "Cold CLI cu act, N=1": (716.86, 85.26, 8.41),
    "Cold CLI cu act, N=4": (1224.07, 115.69, 10.58),
    "MCP cu_list_windows, N=1": (148.24, 8.32, 17.82),
}


def verify(d):
    errs = []
    for row in d["latency"]:
        exp = EXPECTED_LATENCY[row["label"]]
        got = (row["before"], row["after"], row["speedup"])
        if got != exp:
            errs.append(f"latency {row['label']}: {got} != {exp}")
    p = d["payload"]
    for k, v in {"mcp_full": 23457, "cli_full": 11102, "mcp_delta": 1703, "cli_delta": 203,
                 "mcp_reduction_pct": 92.74, "cli_reduction_pct": 98.17}.items():
        if p[k] != v:
            errs.append(f"payload {k}: {p[k]} != {v}")
    if d["notepad_tput"][2]["after"] != 222.35 or d["notepad_tput"][2]["before"] != 4.31:
        errs.append(f"notepad tput N=4 {d['notepad_tput'][2]}")
    if [r["after"] for r in d["s2"]] != [117.1, 242.4, 273.6, 160.3]:
        errs.append(f"s2 after {[r['after'] for r in d['s2']]}")
    if [r["s_n_after"] for r in d["s2"]][1:3] != [2.07, 2.34]:
        errs.append("s2 S(N)")
    if any(r["tids"] != r["n"] for r in d["s2"] + d["s5"]):
        errs.append("DistinctTIDs != N")
    s5 = {r["n"]: r for r in d["s5"]}
    if (s5[1]["before"], s5[1]["after"], s5[1]["cycle_speedup"]) != (0.64, 5.83, 10.83):
        errs.append(f"s5 n1 {s5[1]}")
    if (s5[4]["before"], s5[4]["after"], s5[4]["cycle_speedup"]) != (1.49, 10.65, 7.25):
        errs.append(f"s5 n4 {s5[4]}")
    h = d["hol"]
    for k, mx in (("mcp", 45.30), ("cli", 183.24), ("mixed", 216.56)):
        if (h[k]["passed"], h[k]["total"], h[k]["max_rtt"]) != (3, 3, mx):
            errs.append(f"hol {k} {h[k]}")
    if [(r["rtt_p50_us"], r["ipc_errors"], r["profile_ok"]) for r in d["s4"]] != [(34.1, 0, True), (40.9, 0, True)]:
        errs.append(f"s4 {d['s4']}")
    if errs:
        raise SystemExit("DATA MISMATCH:\n" + "\n".join(errs))


def get(repo=None):
    repo = repo or os.environ.get("CU_REPO") or REPO_ROOT
    d = extract(repo)
    verify(d)
    return d


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=os.environ.get("CU_REPO"))
    a = ap.parse_args()
    d = get(a.repo)
    (HERE / "build").mkdir(exist_ok=True)
    (HERE / "build" / "data-extract.json").write_text(json.dumps(d, indent=2), encoding="utf-8")
    print(json.dumps(d, indent=2))
    print("OK: all values match README.md")
