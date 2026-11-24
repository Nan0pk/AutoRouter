import test from "node:test"
import assert from "node:assert/strict"
import { mkdtemp, mkdir, writeFile, readFile, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { observeValue } from "./value.js"

test("public events: attribute retry, child, duration and usage; never copy prompt, IDs or raw errors", async () => {
  const tmp=await mkdtemp(join(tmpdir(),"ar-value-")), old=process.env.XDG_STATE_HOME
  process.env.XDG_STATE_HOME=tmp
  try {
    const dir=join(tmp,"autorouter")
    await mkdir(dir); await writeFile(join(dir,"enabled"),"")
    const data={sessionID:"private-session",assistantMessageID:"private-message"}
    let done
    const finished=new Promise(r=>{done=r})
    const cleanup=observeValue({event:{async *subscribe(){
      try {
        yield {type:"session.step.started",data:{...data,started:100,model:{id:"m",providerID:"p"}}}
        yield {type:"session.retry.scheduled",id:"e0",data:{...data,error:"private-error"}}
        yield {type:"session.step.ended",id:"e1",created:125,data:{...data,finish:"stop",tokens:{input:5,output:2},files:["private-file"]}}
      } finally {done()}
    }},session:{async get(){return {parentID:"parent"}}}})
    await finished;cleanup()
    const raw=await readFile(join(dir,"value.jsonl"),"utf8")
    assert.ok(!raw.includes("private-"))
    const [retry,end]=raw.trimEnd().split("\n").map(JSON.parse)
    assert.equal(retry.event,"retry")
    assert.deepEqual([end.harness,end.model,end.provider,end.child,end.ms,end.input,end.output],["opencode","m","p",true,25,5,2])
  } finally {
    if(old===undefined) delete process.env.XDG_STATE_HOME;else process.env.XDG_STATE_HOME=old
    await rm(tmp,{recursive:true,force:true})
  }
})
