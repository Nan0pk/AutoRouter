"""Local opt-in subscription observations. No prompts, check output, or raw account/session IDs."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time


def home():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state") / "autorouter"


def key(text):
    return hashlib.sha256(str(text).encode()).hexdigest()


def name(text):
    return text if isinstance(text, str) and re.fullmatch(r"[a-zA-Z0-9_./:#-]{1,180}", text) else None


def number(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def enabled():
    return (home()/"enabled").is_file()


def enable():
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    (home()/"enabled").touch(mode=0o600)


def append(row):
    if not enabled():
        return
    data = (json.dumps({"v": 1, "ts": time.time(), **row}, allow_nan=False, separators=(",", ":"))+"\n").encode()
    fd = os.open(home()/"value.jsonl", os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW, 0o600)
    try:
        if os.write(fd, data) != len(data):
            raise OSError("incomplete value event")
    finally:
        os.close(fd)


def hermes_event(kind, parent, data):
    if not enabled():
        return
    usage = data.get("usage") or {}
    sid = data.get("session_id") or ""
    event_id = data.get("api_request_id")
    duration = number(data.get("api_duration"))
    append({"event": kind, "harness": "hermes", "session": key(sid), "child": bool(parent),
            "id": key(event_id) if event_id else None,
            "provider": name(data.get("provider")), "model": name(data.get("response_model") or data.get("model")),
            "input": number(usage.get("input_tokens", usage.get("prompt_tokens"))),
            "output": number(usage.get("output_tokens", usage.get("completion_tokens"))),
            "ms": round(duration*1000) if duration is not None else None})


def events():
    try:
        f = (home()/"value.jsonl").open()
    except FileNotFoundError:
        return
    with f:
        for line in f:
            try:
                row = json.loads(line)
                if isinstance(row, dict) and row.get("v") == 1 and number(row.get("ts")) is not None:
                    yield row
            except ValueError:
                continue  # an interrupted final record is not evidence


def repeated_check(harness, session, text, now=None):
    """Explicit resume only; inspect the last two runs of the SAME check in this session."""
    match = re.fullmatch(r"@resume-check ([A-Za-z0-9_-]{1,64})", text.partition("\n")[0].strip())
    if not session or not match or not enabled():
        return False
    now = time.time() if now is None else now
    scope = (harness, key(session), key(match[1]))
    last = []
    for r in events():
        if r.get("event") == "check" and (r.get("harness"), r.get("session"), r.get("check")) == scope:
            last = (last + [r])[-2:]
    return (len(last) == 2 and [r.get("phase") for r in last] == ["initial", "correction"]
            and last[0].get("command") == last[1].get("command")
            and all(r.get("result") == "failed" and 0 <= now-r["ts"] < 86400 for r in last))


def summary(rows):
    groups, seen, meters, checks, latest_checks, windows = {}, set(), {}, {}, {}, {}
    for row in rows:
        kind = row.get("event")
        if kind == "meter":
            meters[(row["pool"], row.get("account"))] = row
            for window, obs in row.get("windows", {}).items():
                if not row.get("account") or not obs.get("reset_epoch"):
                    continue  # cannot safely attribute deltas across accounts or resets
                k = (row["pool"], row["account"], window, obs["reset_epoch"])
                pct = obs["used_pct"]
                w = windows.setdefault(k, {"samples":0,"first_pct":pct,"last_pct":pct,"comparable":True})
                w["comparable"] &= pct >= w["last_pct"]
                w.update(samples=w["samples"]+1,last_pct=pct)
        elif kind == "check":
            checks[row["result"]] = checks.get(row["result"], 0)+1
            latest_checks[(row["harness"],row["session"],row["check"],row["command"])] = row["result"]
        elif kind in ("call", "error", "retry"):
            identity = (row["harness"], kind, row.get("id"))
            if identity[-1] and identity in seen:
                continue
            if identity[-1]:
                seen.add(identity)
            group = (row["harness"], row.get("provider"), row.get("model"))
            g = groups.setdefault(group, dict(completed=0, errors=0, scheduled_retries=0,
                                              child_calls=0, input=0, output=0, missing_tokens=0,
                                              timed_calls=0, total_ms=0))
            if kind != "call":
                g["errors" if kind == "error" else "scheduled_retries"] += 1
                continue
            g["completed"] += 1
            g["child_calls"] += int(row.get("child") is True)
            if row.get("input") is None or row.get("output") is None:
                g["missing_tokens"] += 1
            for k in ("input","output"):
                g[k] += row.get(k) or 0
            if row.get("ms") is not None:
                g["timed_calls"] += 1
                g["total_ms"] += row["ms"]
    return {"models": [dict(harness=k[0],provider=k[1],model=k[2],**v) for k,v in groups.items()],
            "check_runs": checks, "latest_check_outcomes": {s:list(latest_checks.values()).count(s)
                for s in ("passed","failed","unknown")},
            "latest_meter_observations": list(meters.values()),
            "observed_window_deltas": [dict(pool=k[0],account=k[1],window=k[2],reset_epoch=k[3],
                samples=w["samples"], used_percentage_points=(w["last_pct"]-w["first_pct"]
                    if w["samples"]>=2 and w["comparable"] else None)) for k,w in windows.items()]}
