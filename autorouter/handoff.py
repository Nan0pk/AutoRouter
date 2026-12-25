#!/usr/bin/env python3
"""Checkpointed Continuation Card: cache-safe mid-task model handoff.

Switching models mid-conversation invalidates the receiving model's KV cache
(prefix caching is model-specific and byte-for-byte prefix matched). This module
packages the *decision-relevant* state into a small, deterministic, model-independent
card so a stronger or cheaper model can resume without replaying a stale transcript.

Layout discipline (from prompt-caching best practice):
  - STABLE_PREFIX: goal, constraints, acceptance criteria, workspace manifest,
    tool contract. Byte-identical across handoffs for the same task -> cacheable.
  - DYNAMIC_TAIL: exact last verifier output, failed hypotheses, next action.
    Volatile state lives LAST so it never busts the cached prefix.

Compression rule: bulky stale tool output becomes an explicit stub; exact
failure strings, user constraints, and acceptance criteria are preserved verbatim.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .decide import ModelOption, cascade_expected_cost, switch_penalty

MAX_CHECK_CHARS = 2000
MAX_HYPOTHESES = 8
MAX_MANIFEST_FILES = 40
DEFAULT_BUDGET_TOKENS = 2000
CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class ContinuationCard:
    task_id: str
    goal: str
    acceptance: List[str] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    workspace: Dict[str, str] = field(default_factory=dict)   # path -> sha256
    checkpoint: Optional[str] = None
    check_command: Optional[str] = None
    check_exit: Optional[int] = None
    check_output: str = ""
    failed_hypotheses: List[str] = field(default_factory=list)
    next_action: str = ""
    budget_tokens: int = DEFAULT_BUDGET_TOKENS
    elisions: List[str] = field(default_factory=list)

    def __post_init__(self):
        if not self.task_id.strip() or not self.goal.strip():
            raise ValueError("task_id and goal are required")
        if self.budget_tokens < 200:
            raise ValueError("budget_tokens must be at least 200")

    @property
    def token_estimate(self) -> int:
        return max(1, len(self.render()) // CHARS_PER_TOKEN)

    @property
    def digest(self) -> str:
        canonical = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def render(self, recipient: Optional[str] = None) -> str:
        lines = [
            "# AutoRouter Continuation Card",
            f"card_sha256: {self.digest}",
            f"task_id: {self.task_id}",
            "" if not recipient else f"recipient: {recipient}",
            "",
            "=== STABLE_PREFIX (cache-safe; keep byte-identical) ===",
            "GOAL (verbatim):",
            self.goal.strip(),
        ]
        if self.acceptance:
            lines.append("")
            lines.append("ACCEPTANCE CRITERIA (verbatim):")
            lines.extend(f"- {x}" for x in self.acceptance)
        if self.constraints:
            lines.append("")
            lines.append("CONSTRAINTS / RISK (verbatim):")
            lines.extend(f"- {x}" for x in self.constraints)
        lines.append("")
        lines.append("WORKSPACE MANIFEST (path sha256):")
        if self.workspace:
            lines.extend(f"- {p} {h[:16]}" for p, h in sorted(self.workspace.items()))
        else:
            lines.append("- (no files hashed)")
        lines.extend(["", "TOOL CONTRACT: edit only listed workspace files; "
                      "run the exact check command before returning."])

        lines.extend(["", "=== DYNAMIC_TAIL (volatile handoff state) ==="])
        if self.checkpoint:
            lines.append(f"checkpoint: {self.checkpoint}")
        if self.check_command is not None:
            lines.append(f"check_command: {self.check_command}")
        if self.check_exit is not None:
            lines.append(f"check_exit: {self.check_exit}")
        if self.check_output.strip():
            lines.extend(["EXACT CHECK OUTPUT (do not paraphrase):",
                          self.check_output.rstrip()])
        if self.failed_hypotheses:
            lines.append("FAILED HYPOTHESES (do not repeat):")
            lines.extend(f"- {x}" for x in self.failed_hypotheses)
        if self.next_action:
            lines.extend(["", "NEXT ACTION:", self.next_action.strip()])
        if self.elisions:
            lines.extend(["", "ELISIONS (re-read if needed):"])
            lines.extend(f"- {x}" for x in self.elisions)
        return "\n".join(lines) + "\n"


def workspace_manifest(root: Path, paths: Optional[Sequence[str]] = None) -> Dict[str, str]:
    """Hash files under `root` without reading their contents into the card."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"not a directory: {root}")
    if paths is None:
        files = sorted(p for p in root.rglob("*") if p.is_file() or p.is_symlink())
    else:
        files = [root / p for p in paths]
    out = {}
    for f in files:
        if not f.is_file() or f.is_symlink():
            raise ValueError(f"missing or symlinked workspace file: {f}")
        rel = f.relative_to(root).as_posix()
        out[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def compress(card: ContinuationCard, budget_tokens: Optional[int] = None) -> ContinuationCard:
    """Bound the card while preserving authoritative constraints and exact evidence."""
    budget = budget_tokens or card.budget_tokens
    target_chars = budget * CHARS_PER_TOKEN
    elisions = list(card.elisions)
    check_output = card.check_output
    hypotheses = list(card.failed_hypotheses)
    workspace = dict(card.workspace)

    # 1. Elide stale tool output, keeping the exact tail (line-aligned).
    if len(check_output) > MAX_CHECK_CHARS:
        tail = check_output[-MAX_CHECK_CHARS:]
        nl = tail.find("\n")
        if nl != -1:
            tail = tail[nl + 1:]
        elisions.append(f"elided {len(check_output) - len(tail)} chars of check output")
        check_output = tail

    def updated(**kw):
        base = dict(asdict(card))
        base.update(kw)
        return ContinuationCard(**base)

    out = updated(check_output=check_output, failed_hypotheses=hypotheses,
                  workspace=workspace, elisions=elisions, budget_tokens=budget)
    if out.token_estimate <= budget:
        return out

    # 2. Drop oldest failed hypotheses first.
    while hypotheses and out.token_estimate > budget:
        hypotheses.pop(0)
        out = updated(check_output=check_output, failed_hypotheses=hypotheses,
                      workspace=workspace, elisions=elisions, budget_tokens=budget)
    if out.token_estimate <= budget:
        return out

    # 3. Stub the workspace manifest, keeping the most recent files by sorted name.
    while len(workspace) > 1 and out.token_estimate > budget:
        dropped = len(workspace) - max(1, min(MAX_MANIFEST_FILES, len(workspace) - 5))
        for k in list(workspace)[:dropped]:
            del workspace[k]
        elisions.append(f"omitted {dropped} workspace hashes; re-hash from checkpoint")
        out = updated(check_output=check_output, failed_hypotheses=hypotheses,
                      workspace=workspace, elisions=elisions, budget_tokens=budget)
    # Never drop goal, constraints, acceptance, or the exact check tail.
    return out


def handoff_gain(target: ModelOption, strong: ModelOption, p_target: float,
                 prefix_tokens: int, card_tokens: int, verify_cost: float = 0.0,
                 reuse_credit: float = 0.25, allow_delegation: bool = True,
                 delegate_overhead: float = 0.0001) -> Dict[str, object]:
    """Compare staying, switching mid-session, and delegating with a Continuation Card.

    `stay` keeps `strong` on the root conversation; `switch` moves the root to
    `target` and pays a cold-cache penalty; `delegate` keeps the root's cache
    intact and gives the card to a pinned subagent on `target`, paying a small
    integration overhead. `reuse_credit` is the fraction of the cheap attempt's
    work preserved by the card when strong takes over (0 without a checkpoint).
    """
    penalty = switch_penalty(target, prefix_tokens, card_tokens, verify_cost)
    strong_cost = strong.cost * (1.0 - reuse_credit)
    cascade = cascade_expected_cost(p_target, target.cost, strong_cost, verify_cost)
    stay_cost = strong.cost
    switch_cost = cascade + penalty
    delegate_cost = cascade + delegate_overhead
    options = {"switch": switch_cost}
    if allow_delegation:
        options["delegate"] = delegate_cost
    rec = min(options, key=options.get)
    if options[rec] >= stay_cost:
        rec = "stay"
    gain = stay_cost - options.get(rec, stay_cost)
    return {
        "recommendation": rec,
        "switch_penalty": round(penalty, 6),
        "stay_expected_cost": round(stay_cost, 6),
        "switch_expected_cost": round(switch_cost, 6),
        "delegate_expected_cost": round(delegate_cost, 6),
        "expected_gain": round(gain, 6),
        "card_tokens": card_tokens,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build or verify a Continuation Card.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build and compress a card from JSON inputs")
    b.add_argument("--input", required=True, help="JSON file or literal ContinuationCard object")
    b.add_argument("--out", help="write rendered card here (default stdout)")
    b.add_argument("--budget-tokens", type=int, default=DEFAULT_BUDGET_TOKENS)
    b.add_argument("--recipient")
    v = sub.add_parser("verify", help="check a rendered card's digest and ordering")
    v.add_argument("file")
    args = ap.parse_args(argv)

    if args.cmd == "build":
        text = args.input
        if not text.lstrip().startswith("{"):
            text = Path(text).read_text(encoding="utf-8")
        card = ContinuationCard(**json.loads(text))
        card = compress(card, args.budget_tokens)
        rendered = card.render(args.recipient)
        if args.out:
            Path(args.out).write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)
        print(f"card_sha256={card.digest} tokens~{card.token_estimate} "
              f"budget={card.budget_tokens}", file=sys.stderr)
        return 0

    rendered = Path(args.file).read_text(encoding="utf-8")
    head = "\n".join(rendered.splitlines()[:3])
    prefix_at = rendered.find("=== STABLE_PREFIX")
    tail_at = rendered.find("=== DYNAMIC_TAIL")
    ok = ("card_sha256: " in head and 0 <= prefix_at < tail_at)
    print("OK: card digest present and stable prefix precedes dynamic tail" if ok
          else "ERROR: invalid card or prefix ordering")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
