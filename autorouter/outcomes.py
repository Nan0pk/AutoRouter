#!/usr/bin/env python3
"""Privacy-preserving outcome ledger: closes the decision -> result feedback loop.

`gate-router.jsonl` records *decisions*; this ledger records *outcomes* keyed by a
hashed decision id, so `autorouter/decide.py` can learn per-(model, class) success
lower bounds instead of guessing from keywords. Only whitelisted numeric/enum fields
are written: no prompts, check output, file paths, credentials, or raw session IDs.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from . import value
from .decide import OutcomeStats

FIELDS = frozenset({
    "decision_id", "session", "harness", "tier", "model", "class", "route",
    "risk", "check_name", "check_exit", "outcome", "retries", "escalated",
    "tokens_in", "tokens_out", "duration_ms", "window_pct", "cost",
})
ENUMS = ("harness", "tier", "model", "class", "route", "check_name", "outcome")
NUMBERS = ("retries", "escalated", "tokens_in", "tokens_out", "duration_ms", "window_pct", "cost")
SAFE_ENUM = __import__("re").compile(r"^[A-Za-z0-9_./:#@-]{1,180}$")


def clean(row: Dict) -> Dict:
    """Whitelist and hash identifiers; reject unstructured text by design."""
    out: Dict = {"v": 1, "ts": time.time()}
    for k, v in row.items():
        if k not in FIELDS or v is None:
            continue
        if k in ("session", "decision_id"):
            out[k] = value.key(v)
        elif k in ENUMS:
            if isinstance(v, str) and SAFE_ENUM.fullmatch(v):
                out[k] = v
        elif k == "risk":
            if isinstance(v, (list, tuple)) and all(isinstance(x, str) and SAFE_ENUM.fullmatch(x) for x in v):
                out[k] = list(v)
        elif k == "check_exit":
            if isinstance(v, int) and not isinstance(v, bool):
                out[k] = v
        elif k in NUMBERS:
            f = value.number(v)
            if f is not None:
                out[k] = f
    return out


def append(row: Dict, path: Optional[Path] = None) -> bool:
    """Opt-in append; returns False when telemetry is disabled."""
    if not value.enabled():
        return False
    target = Path(path) if path else value.home() / "outcomes.jsonl"
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = (json.dumps(clean(row), allow_nan=False, separators=(",", ":")) + "\n").encode()
    fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return True


def read(path: Path) -> List[Dict]:
    if not Path(path).exists():
        return []
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue  # blank, or an interrupted write: not evidence
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def summarize(rows: Iterable[Dict], group_by: str = "model") -> Dict[str, dict]:
    """Turn outcome rows into outcome stats and operational SLOs."""
    stats: Dict[str, [int, int]] = defaultdict(lambda: [0, 0])
    total = escalations = retries = successes = 0
    for r in rows:
        key = str(r.get(group_by) or "unknown")
        total += 1
        ok = r.get("outcome") == "passed"
        stats[key][1] += 1
        if ok:
            stats[key][0] += 1
            successes += 1
        escalations += 1 if r.get("escalated") else 0
        retries += int(r.get("retries") or 0)
    return {
        "n": total,
        "success_rate": round(successes / total, 4) if total else None,
        "escalation_rate": round(escalations / total, 4) if total else None,
        "retries_per_call": round(retries / total, 4) if total else None,
        "stats": {k: OutcomeStats(successes=s, trials=n) for k, (s, n) in sorted(stats.items())},
    }


def bootstrap_ci(values: Sequence[float], samples: int = 400, seed: int = 0) -> Optional[List[float]]:
    """ percentile bootstrap CI for a mean; None for an empty sample. """
    vals = [float(x) for x in values if math.isfinite(x)]
    if not vals:
        return None
    rng = random.Random(seed)
    means = []
    for _ in range(samples):
        draw = [rng.choice(vals) for _ in vals]
        means.append(sum(draw) / len(draw))
    means.sort()
    lo = means[int(0.025 * (samples - 1))]
    hi = means[int(0.975 * (samples - 1))]
    return [round(lo, 6), round(hi, 6)]


def counterfactual(rows: Sequence[Dict], cost_by_model: Dict[str, float],
                   workhorse: str, strong: str) -> Dict:
    """Cost of observed mixed routing vs pinning one model on the same tasks.

    This is NOT a causal estimate: it assumes each model would have solved the
    same tasks at the observed success rate. It is a fast sanity check on real
    ledgers, not a substitute for `eval/run_eval.py`.
    """
    actual, cf_work, cf_strong = [], [], []
    for r in rows:
        c = cost_by_model.get(r.get("model"))
        w = cost_by_model.get(workhorse)
        s = cost_by_model.get(strong)
        if c is not None:
            actual.append(c * (1 + int(r.get("retries") or 0)))
        if w is not None:
            cf_work.append(w * (1 + int(r.get("retries") or 0)))
        if s is not None:
            cf_strong.append(s * (1 + int(r.get("retries") or 0)))
    return {
        "status": "non-causal ledger replay; not a controlled experiment",
        "n_priced": len(actual),
        "actual_mean_cost": round(sum(actual) / len(actual), 6) if actual else None,
        "actual_ci95": bootstrap_ci(actual),
        "fixed_workhorse_mean_cost": round(sum(cf_work) / len(cf_work), 6) if cf_work else None,
        "fixed_strong_mean_cost": round(sum(cf_strong) / len(cf_strong), 6) if cf_strong else None,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Summarize the AutoRouter outcome ledger.")
    ap.add_argument("--ledger", default=str(value.home() / "outcomes.jsonl"))
    ap.add_argument("--group-by", default="model")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    summary = summarize(read(Path(args.ledger)), args.group_by)
    summary["stats"] = {k: {"successes": s.successes, "trials": s.trials,
                            "wilson80_lower": round(s.lower_bound() or 0.0, 4)}
                        for k, s in summary["stats"].items()}
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"n={summary['n']} success={summary['success_rate']} "
              f"escalation={summary['escalation_rate']} retries/call={summary['retries_per_call']}")
        for k, s in summary["stats"].items():
            print(f"  {k:48} {s['successes']}/{s['trials']} lower={s['wilson80_lower']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
