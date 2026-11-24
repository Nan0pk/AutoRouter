// Opt-in V2 lifecycle telemetry. Never pass whole event/usage/error objects to disk.
import { createHash } from "node:crypto"
import { constants } from "node:fs"
import { access, open } from "node:fs/promises"
import { homedir } from "node:os"
import { join } from "node:path"

const hash = x => createHash("sha256").update(String(x)).digest("hex")
const count = x => Number.isFinite(x) && x >= 0 ? x : null
const name = x => typeof x === "string" && /^[\w./:#-]{1,180}$/.test(x) ? x : null

export function observeValue(ctx) {
  if (!ctx.event?.subscribe) return
  const dir = join(process.env.XDG_STATE_HOME || join(homedir(), ".local", "state"), "autorouter")
  const stop = new AbortController(), steps = new Map()
  const types = ["session.step.started","session.step.ended","session.retry.scheduled"]
  void (async () => {
    for await (const e of ctx.event.subscribe({types,signal:stop.signal})) {
      const d = e.data || {}, k = `${d.sessionID}:${d.assistantMessageID}`
      if (!d.sessionID || !d.assistantMessageID) continue
      if (e.type === types[0]) {
        if (steps.size >= 1024) steps.delete(steps.keys().next().value)
        steps.set(k,{model:name(d.model?.id),provider:name(d.model?.providerID),start:count(d.started)})
        continue
      }
      const s = steps.get(k), retry = e.type === types[2]
      if (!retry) steps.delete(k)
      try {
        await access(join(dir,"enabled"))
        const session = await ctx.session.get({sessionID:d.sessionID})
        const row = {v:1,ts:Date.now()/1000,event:retry?"retry":d.finish==="error"?"error":"call",
          harness:"opencode",id:e.id?hash(e.id):null,session:hash(d.sessionID),
          child:session?Boolean(session.parentID):null,model:s?.model??null,provider:s?.provider??null,
          input:count(d.tokens?.input),output:count(d.tokens?.output),
          ms:!retry && s?.start!=null && count(e.created)!=null?count(e.created-s.start):null}
        const f = await open(join(dir,"value.jsonl"), constants.O_CREAT|constants.O_APPEND|constants.O_WRONLY|constants.O_NOFOLLOW, 0o600)
        try { await f.writeFile(JSON.stringify(row)+"\n") } finally { await f.close() }
      } catch { /* opt-out, no disk, or a missing session must not affect routing */ }
    }
  })().catch(() => {})
  return () => stop.abort()
}
