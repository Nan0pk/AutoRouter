#!/usr/bin/env python3
"""Subscription observations and verified-check receipts; never starts model inference."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autorouter import value


async def plus_limits():
    # Stdio RPC; no threads/turns are created. Never serialize the raw account object.
    p = await asyncio.create_subprocess_exec("codex","app-server","--stdio",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=subprocess.DEVNULL)
    async def send(msg):
        p.stdin.write((json.dumps(msg)+"\n").encode())
        await p.stdin.drain()
    async def rpc(i, method, params):
        await send(dict(id=i,method=method,params=params))
        while line := await p.stdout.readline():
            r = json.loads(line)
            if r.get("id") == i:
                if "error" in r:
                    raise ValueError("usage RPC unavailable")
                return r["result"]
        raise ValueError("usage RPC closed")
    try:
        await rpc(1, "initialize", {"clientInfo":{"name":"autorouter","version":"1"}})
        await send({"method":"initialized"})
        account = (await rpc(2,"account/read",{"refreshToken":False})).get("account") or {}
        # account/read can be null during a healthy CLI session; an unusable
        # rate-limit read below is then reported as unknown, not a Plus claim.
        result = (await rpc(3,"account/rateLimits/read",{}))["rateLimits"]
        windows = {}
        for slot in ("primary","secondary"):
            w = result.get(slot) or {}
            pct = value.number(w.get("usedPercent"))
            mins = value.number(w.get("windowDurationMins"))
            if pct is not None and pct <= 100 and mins:
                windows[f"{mins}min"] = {"used_pct":pct,"reset_epoch":value.number(w.get("resetsAt"))}
        return value.key(account["email"]) if account.get("email") else None, windows
    finally:
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
        await p.wait()


def meter(pool):
    windows = {}; account = None
    try:
        if pool == "go":
            r = subprocess.run(["opencode","api","get","/api/experimental/usage/limits"],
                               capture_output=True,timeout=30,check=True)
            d = json.loads(r.stdout)["data"]
            account = value.key(d["workspace"]["id"])
            for label in ("rolling","weekly","monthly"):
                w = (d.get("go") or {}).get(label) or {}
                pct, reset = value.number(w.get("percent")), value.number(w.get("resetsAt"))
                if pct is not None and pct <= 100:
                    windows[label] = {"used_pct":pct,"reset_epoch":reset/1000 if reset else None}
        else:
            account,windows = asyncio.run(asyncio.wait_for(plus_limits(),30))
    except (OSError, ValueError, KeyError, TypeError, TimeoutError, subprocess.SubprocessError):
        windows = {}
    return {"event":"meter","pool":pool,"account":account,"windows":windows,
            "status":"observed" if windows else "unknown"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("enable"); sub.add_parser("disable")
    rep = sub.add_parser("report"); rep.add_argument("--days",type=int,default=30)
    met = sub.add_parser("meter"); met.add_argument("pool",choices=("go","plus"))
    sub.add_parser("sample", help="record both provider meters; no inference, silently skip if disabled")
    chk = sub.add_parser("check")
    chk.add_argument("--harness",required=True,choices=("opencode","hermes"))
    chk.add_argument("--session",required=True)
    chk.add_argument("--name",required=True)
    chk.add_argument("--phase",required=True,choices=("initial","correction"))
    chk.add_argument("cmd",nargs=argparse.REMAINDER)
    a = p.parse_args()
    if a.action == "enable":
        value.enable(); print(value.home()); return 0
    if a.action == "disable":
        (value.home()/"enabled").unlink(missing_ok=True); return 0
    if a.action == "report":
        if a.days < 1: p.error("--days must be positive")
        since = time.time()-a.days*86400
        print(json.dumps(value.summary(r for r in value.events() if r["ts"]>=since),indent=2)); return 0
    if a.action == "meter":
        row = meter(a.pool); value.append(row); print(json.dumps(row)); return 0 if row["windows"] else 1
    if a.action == "sample":
        if value.enabled():
            for pool in ("go","plus"):
                row = meter(pool); value.append(row); print(f"{pool}: {row['status']}")
        return 0
    if not value.enabled(): p.error("enable local observations before recording checks")
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not a.session or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",a.name) or not cmd:
        p.error("supply a session, short check name and -- COMMAND [ARG ...]")
    # Run only the command explicitly supplied by the local caller; never execute
    # a command from a prompt, log or receipt. No output is captured or retained.
    try:
        code = subprocess.run(cmd, check=False).returncode
    except OSError:
        code = 127
    # Conventional assertion/test failure = 1. Signals, missing runner,
    # pytest collection failures etc. are NOT positive evidence to escalate.
    result = "passed" if code == 0 else "failed" if code == 1 else "unknown"
    value.append({"event":"check","harness":a.harness,"session":value.key(a.session),
        "check":value.key(a.name),"command":value.key(json.dumps([os.getcwd(),cmd])),
        "phase":a.phase,"result":result})
    print(f"check={result}; resume marker: @resume-check {a.name}", file=sys.stderr)
    return code if code >= 0 else 128-code


if __name__=="__main__":
    sys.exit(main())
