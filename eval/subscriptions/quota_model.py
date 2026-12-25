#!/usr/bin/env python3
"""Offline, explicit-token-mix quota model for two ~$10/month coding subscriptions.

Reads only the published/documented prices in this repo and prints a reproducible
comparison of fixed-model vs tiered-routing quota consumption. This is an
ANALYTICAL ESTIMATE, not a measurement of any account's remaining allowance.

  python3 eval/subscriptions/quota_model.py
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GO_QUOTA = ROOT / "data/quota.example.csv"
GOAT_QUOTA = ROOT / "eval/subscriptions/quota.command-code-goat.csv"

# Mix A: Command Code's documented "typical agent request"
# (https://commandcode.ai/docs/plans/goat#usage-limits)
MIX_A = {"fresh_input": 800, "cache_read": 50_000, "output": 150}
# Mix B: score_models.py defaults (20k prompt, 2k output, 50% cache hit)
MIX_B = {"fresh_input": 10_000, "cache_write": 10_000, "output": 2_000}

# Hypothetical workload distribution by gate tier (NOT observed traffic).
WORKLOAD = {"T1": 0.60, "T2": 0.30, "T3": 0.08, "T4": 0.02}
N_REQUESTS = 1000  # per month, for easy scaling

# Curated quota-aware tier ladders (see README.md in this directory).
GO_LADDER = {
    "T1": "opencode-go/mimo-v2.6-flash",
    "T2": "opencode-go/deepseek-v4.1-flash",
    "T3": "opencode-go/minimax-m4",  # no allowance row in repo's example CSV
    "T4": "opencode-go/kimi-k3.1-pro",
}
GOAT_LADDER = {
    "T1": "command-code/deepseek-v4.1-flash-1214",
    "T2": "command-code/claude-haiku-5-5",
    "T3": "command-code/minimax-m4",
    "T4": "command-code/kimi-k3.1-pro",
}


def num(x):
    s = (x or "").strip()
    if not s or s.lower() in ("n/a", "na", "-", "none"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load(path):
    with open(path, newline="", encoding="utf-8") as f:
        return {(r["provider"], r["model"]): r for r in csv.DictReader(f)}


def cost_per_request(row, mix):
    ic, oc = num(row.get("input_cost")), num(row.get("output_cost"))
    cr = num(row.get("cache_read_cost"))
    cw = num(row.get("cache_write_cost"))
    if ic is None or oc is None:
        return None
    cr = ic if cr is None else cr
    cw = ic if cw is None else cw
    return (
        mix.get("fresh_input", 0) * ic
        + mix.get("cache_write", 0) * cw
        + mix.get("cache_read", 0) * cr
        + mix.get("output", 0) * oc
    ) / 1_000_000.0


def main():
    go = load(GO_QUOTA)
    goat = load(GOAT_QUOTA)
    tables = {}
    for name, rows in (("opencode-go", go), ("command-code", goat)):
        out = {}
        for (prov, model), row in rows.items():
            if prov != name:
                continue
            a = cost_per_request(row, MIX_A)
            b = cost_per_request(row, MIX_B)
            lim = num(row.get("monthly_limit_usd"))
            out[f"{prov}/{model}"] = {
                "monthly_limit_usd": lim,
                "req_per_month_published": num(row.get("req_per_month")),
                "usd_per_request_mix_a": None if a is None else round(a, 6),
                "usd_per_request_mix_b": None if b is None else round(b, 6),
                "implied_requests_mix_a": None if (a is None or lim is None or a == 0) else round(lim / a),
                "implied_requests_mix_b": None if (b is None or lim is None or b == 0) else round(lim / b),
            }
        tables[name] = out

    # Command Code DeepSeek peak pricing: $0.30/$1.20 for 7h/day Mon-Fri vs
    # $0.15/$0.60 off-peak for 17h/day; cache read stays $0.003.
    peak_row = dict(goat[("command-code", "deepseek-v4.1-flash-1214")])
    peak_row.update({"input_cost": "0.30", "output_cost": "1.20"})
    peak_a = cost_per_request(peak_row, MIX_A)
    blended_a = (17 / 24) * cost_per_request(goat[("command-code", "deepseek-v4.1-flash-1214")], MIX_A) + (7 / 24) * peak_a
    tables["command-code"]["command-code/deepseek-v4.1-flash-1214"]["usd_per_request_mix_a_peak"] = round(peak_a, 6)
    tables["command-code"]["command-code/deepseek-v4.1-flash-1214"]["usd_per_request_mix_a_blended"] = round(blended_a, 6)

    workloads = {}
    for name, ladder, rows in (
        ("opencode-go", GO_LADDER, tables["opencode-go"]),
        ("command-code", GOAT_LADDER, tables["command-code"]),
    ):
        tiered = 0.0
        per_tier = {}
        missing = []
        for tier, weight in WORKLOAD.items():
            ref = ladder[tier]
            c = rows.get(ref, {}).get("usd_per_request_mix_a")
            if c is None:
                missing.append(ref)
                continue
            spend = N_REQUESTS * weight * c
            per_tier[tier] = {"model": ref, "usd_per_request_mix_a": c, "requests": N_REQUESTS * weight, "usd": round(spend, 4)}
            tiered += spend
        strong = rows.get(ladder["T4"], {}).get("usd_per_request_mix_a")
        workhorse = rows.get(ladder["T2"], {}).get("usd_per_request_mix_a")
        workloads[name] = {
            "tiered_usd_per_1000_requests": round(tiered, 4),
            "fixed_T4_usd_per_1000_requests": None if strong is None else round(N_REQUESTS * strong, 4),
            "fixed_T2_usd_per_1000_requests": None if workhorse is None else round(N_REQUESTS * workhorse, 4),
            "savings_vs_fixed_T4_pct": None if not strong else round(100 * (1 - tiered / (N_REQUESTS * strong)), 1),
            "savings_vs_fixed_T2_pct": None if not workhorse else round(100 * (1 - tiered / (N_REQUESTS * workhorse)), 1),
            "per_tier": per_tier,
            "missing_quota_rows": missing,
        }

    result = {
        "status": "analytical estimate, not a measurement",
        "mix_a": MIX_A,
        "mix_b": MIX_B,
        "workload": WORKLOAD,
        "go_ladder": GO_LADDER,
        "goat_ladder": GOAT_LADDER,
        "tables": tables,
        "workloads": workloads,
    }
    out = ROOT / "eval/subscriptions/out/quota_model.json"
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out}")
    for name, w in workloads.items():
        print(f"\n{name}: 1000-request workload (mix A)")
        print(f"  tiered: {w['tiered_usd_per_1000_requests']:.3f} credits")
        print(f"  fixed T2: {w['fixed_T2_usd_per_1000_requests']} credits ({w['savings_vs_fixed_T2_pct']}% saved by tiering)")
        print(f"  fixed T4: {w['fixed_T4_usd_per_1000_requests']} credits ({w['savings_vs_fixed_T4_pct']}% saved by tiering)")
        if w["missing_quota_rows"]:
            print("  missing quota rows:", ", ".join(w["missing_quota_rows"]))


if __name__ == "__main__":
    main()
