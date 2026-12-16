"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, Circle, Cpu, GitBranch, Maximize2, Minimize2, MessageSquare, Minus, Plus, RotateCcw, Scan, X } from "lucide-react";
import type { TraceEvent } from "../lib/api";
import { deriveFlow } from "./flow-visualizer";
import { stepState, type WorkflowRun } from "./workflow-map";

type State = "waiting" | "active" | "repair" | "done" | "failed";
type Packet = {id:string;label:string;detail:string;state:State;kind:"prompt"|"split"|"task"|"model"|"result"|"merge"|"output";text?:string;artifact?:string;x:number;y:number};
type Edge = {id:string;from:string;to:string;active:boolean;done:boolean};
type Lane = {id:string;title:string;task?:string;model?:string;state:State;output?:string;artifact?:string;dependencies:string[];attempts:number};
const activeStatus = (s:string) => ["planning","executing","queued"].includes(s);
const W=188,H=76,Y0=44,ROW=116;

export function hostedPacketLanes(run:WorkflowRun):Lane[] {
  return run.nodes.map(n=>{
    const latest=run.attempts.filter(a=>a.node===n.key).at(-1);
    const state=stepState(run,n);
    return {id:n.key,title:n.title,task:n.task,model:latest?.provider_model,
      state:state==="completed"?"done":state==="halted"?"failed":state==="repairing"?"repair":["running","checking"].includes(state)?"active":"waiting",
      output:run.outputs[n.key]?.text,artifact:run.outputs[n.key]?.artifact_id,dependencies:n.depends_on,
      attempts:run.attempts.filter(a=>a.node===n.key).length};
  });
}

export default function PacketCanvas({prompt,answer,workflow,events=[],pending=false,disconnected=false,replay=false,synthetic=false,onReplay}:
  {prompt:string;answer:string|null;workflow?:WorkflowRun|null;events?:TraceEvent[];pending?:boolean;disconnected?:boolean;replay?:boolean;synthetic?:boolean;onReplay?:()=>void}) {
  const uid=useId().replace(/:/g,"");
  const [zoom,setZoom]=useState(1),[selected,setSelected]=useState<string|null>(null),[pause,setPause]=useState(false),[expanded,setExpanded]=useState(false);
  const container=useRef<HTMLDivElement>(null);
  const flow=useMemo(()=>deriveFlow(events),[events]);
  const active=workflow?activeStatus(workflow.status):pending || (!!events.length&&!flow.finished);
  const finished=workflow?!active:!!flow.finished;
  const failed=workflow?finished&&workflow.status!=="completed":!!flow.finished&&flow.finished.status!=="completed";
  const lanes:Lane[]=workflow?hostedPacketLanes(workflow):flow.nodes.map(n=>({id:n.id,title:n.title,model:n.attempts.at(-1)?.model || n.model,
    task:flow.mode==="bard_sr"?`${n.family} subtask; text is not included in the trace.`:"Complete chat request; no decomposition was performed.",
    state:n.state==="done"?"done":n.state==="failed"?"failed":n.state==="repairing"?"repair":["running","verifying"].includes(n.state)?"active":"waiting",
    dependencies:[],attempts:n.attempts.length}));
  const count=lanes.length,center=Y0+Math.max(0,count-1)*ROW/2;
  const splitDone=workflow?count>0:!!events.length;
  const packets:Packet[]=[
    {id:"prompt",label:"Prompt packet",detail:prompt?"Original request retained":"Waiting for your message",state:prompt?"done":"waiting",kind:"prompt",text:prompt,x:20,y:center},
    {id:"split",label:workflow?"Subtask packets":flow.mode==="bard_sr"?"Subtask packets":"Request packet",detail:workflow?(count?`${count} subtasks · dependency graph`:active?"Planning the subtasks…":"Waiting for a plan"):
      flow.mode==="bard_sr"?`${count} recorded subtasks`:"Single request · no split",state:failed&&!count?"failed":splitDone?"done":active?"active":"waiting",kind:"split",x:248,y:center},
  ];
  const edges:Edge[]=[{id:"input",from:"prompt",to:"split",active:active&&!splitDone,done:splitDone}];
  for(let i=0;i<count;i++){
    const n=lanes[i],y=Y0+i*ROW;
    packets.push({id:`task-${n.id}`,label:n.title,detail:`${n.dependencies.length?"Uses "+n.dependencies.join(", "):"Uses original prompt"}`,state:n.state,kind:"task",text:n.task,x:476,y});
    packets.push({id:`model-${n.id}`,label:n.model||"Awaiting model",detail:n.attempts?`Attempt ${n.attempts}${n.state==="repair"?" · repair":""}`:"Not dispatched",state:n.state,kind:"model",x:704,y});
    packets.push({id:`result-${n.id}`,label:`Result packet ${i+1}`,detail:n.output?"Full output saved":n.state==="done"?"Call settled · see answer":n.state==="failed"?"Failed or usage unknown":n.state==="repair"?"Repair in progress":n.state==="active"?"Generating / checking…":"Waiting for result",state:n.state,kind:"result",text:n.output,artifact:n.artifact,x:932,y});
    edges.push({id:`split-${n.id}`,from:"split",to:`task-${n.id}`,active:active&&["active","repair"].includes(n.state),done:n.attempts>0});
    edges.push({id:`dispatch-${n.id}`,from:`task-${n.id}`,to:`model-${n.id}`,active:active&&["active","repair"].includes(n.state),done:n.attempts>0});
    edges.push({id:`response-${n.id}`,from:`model-${n.id}`,to:`result-${n.id}`,active:active&&["active","repair"].includes(n.state),done:n.state==="done"});
  }
  const done=workflow?workflow.status==="completed"&&workflow.answer!==null:flow.finished?.status==="completed";
  packets.push({id:"merge",label:"Arrange & combine",detail:workflow?"Preserve all saved outputs":flow.mode==="bard_sr"?"Recorded combination":"Single answer · no merge call",state:done?"done":"waiting",kind:"merge",x:1160,y:center});
  packets.push({id:"output",label:"Answer packet",detail:done?"Answer ready":failed?"No complete answer":"Waiting for final output",state:done?"done":failed?"failed":"waiting",kind:"output",text:answer||undefined,x:1388,y:center});
  lanes.forEach(n=>edges.push({id:`gather-${n.id}`,from:`result-${n.id}`,to:"merge",active:false,done:done&&n.state==="done"}));
  edges.push({id:"deliver",from:"merge",to:"output",active:false,done});
  const lookup=new Map(packets.map(p=>[p.id,p]));
  const selectedPacket=packets.find(p=>p.id===selected);
  const height=Math.max(236,Y0+Math.max(0,count-1)*ROW+H+44),width=1596;
  useEffect(()=>{if(!expanded)return;const handler=(e:KeyboardEvent)=>{if(e.key==="Escape")setExpanded(false);};window.addEventListener("keydown",handler);return()=>window.removeEventListener("keydown",handler);},[expanded]);
  const status=synthetic?replay?"Replay · synthetic events":"Demo · synthetic events":disconnected?"Connection interrupted":replay?"Replay · no model calls":active?"Live routing":finished?"Saved execution":"Ready";
  function curve(edge:Edge){const a=lookup.get(edge.from)!,b=lookup.get(edge.to)!;const x1=a.x+W,y1=a.y+H/2,x2=b.x,y2=b.y+H/2;
    return `M ${x1} ${y1} C ${x1+28} ${y1}, ${x2-28} ${y2}, ${x2} ${y2}`;}
  return <section className={`packet-panel ${expanded?"packet-expanded":""}`} aria-label="Packet execution canvas" data-status={status}>
    <div className="packet-toolbar"><div><span className="packet-eyebrow">OPENFLOW · PACKET VIEW</span><h3>Your request in motion</h3></div>
      <span className={`packet-live ${active&&!disconnected?"on":""}`}><i aria-hidden="true" />{status}</span></div>
    <div className="packet-scroll" ref={container}>
      <div className={`packet-board ${pause||disconnected?"packet-paused":""}`} style={{width:width*zoom,height:height*zoom}}>
        <div className="packet-layer" style={{width,height,transform:`scale(${zoom})`}}>
          <svg className="packet-wires" width={width} height={height} aria-hidden="true">
            <defs><marker id={`${uid}-arrow`} markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 L7 3.5 L0 7" fill="currentColor" /></marker></defs>
            {edges.map(e=><g key={e.id} className={`packet-edge ${e.active&&!disconnected?"active":""} ${e.done?"done":""}`} data-edge={e.id}>
              <path id={`${uid}-${e.id}`} d={curve(e)} markerEnd={`url(#${uid}-arrow)`} />
              {e.active&&!disconnected&&<circle r="4" className="packet-traveler"><animateMotion dur="1.7s" repeatCount="indefinite" path={curve(e)} /></circle>}
            </g>)}
          </svg>
          {packets.map(p=>{const Icon=p.kind==="model"?Cpu:p.kind==="prompt"?MessageSquare:p.kind==="split"?GitBranch:p.state==="failed"?X:p.state==="done"?Check:Circle;
            return <button type="button" key={p.id} data-packet={p.id} data-state={p.state} className={`packet-node packet-${p.kind} packet-${p.state} ${selected===p.id?"selected":""}`} style={{left:p.x,top:p.y,width:W,height:H}}
              onClick={()=>setSelected(selected===p.id?null:p.id)} aria-label={`${p.label}: ${p.detail}`} aria-pressed={selected===p.id}>
              <span className="packet-icon"><Icon size={17} aria-hidden="true" /></span><span className="packet-node-copy"><strong>{p.label}</strong><small>{p.detail}</small></span>
              <span className="packet-dot" aria-label={p.state} />
            </button>;
          })}
        </div>
      </div>
    </div>
    <div className="packet-controls"><div role="group" aria-label="Canvas zoom"><button type="button" aria-label="Zoom out" disabled={zoom<=.45} onClick={()=>setZoom(z=>Math.max(.45,z-.15))}><Minus size={15} /></button>
      <span>{Math.round(zoom*100)}%</span><button type="button" aria-label="Zoom in" disabled={zoom>=1.6} onClick={()=>setZoom(z=>Math.min(1.6,z+.15))}><Plus size={15} /></button>
      <button type="button" aria-label="Fit packet view" onClick={()=>setZoom(Math.max(.3,Math.min(1,(container.current?.clientWidth||width)/width)))}><Scan size={15} /></button></div>
      <button type="button" aria-label={expanded?"Collapse canvas":"Expand canvas"} onClick={()=>setExpanded(p=>!p)}>{expanded?<Minimize2 size={15}/>:<Maximize2 size={15}/>}</button><button type="button" onClick={()=>setPause(p=>!p)}>{pause?"Resume motion":"Pause motion"}</button>{onReplay&&finished&&<button type="button" onClick={onReplay}><RotateCcw size={13} />Replay saved trace</button>}
    </div>
    {selectedPacket&&<div className="packet-inspector" role="region" aria-label="Selected packet"><strong>{selectedPacket.label}</strong><p>{selectedPacket.detail}</p>
      {selectedPacket.text&&<pre>{selectedPacket.text}</pre>}{selectedPacket.artifact&&<small>Artifact {selectedPacket.artifact}</small>}
      {!selectedPacket.text&&selectedPacket.kind==="result"&&!workflow&&<p>Per-subtask answer text is not stored in this trace. The combined answer is retained below.</p>}
    </div>}
    <p className="packet-caption">{workflow?"Actual workflow assignments · all full outputs stay saved":synthetic?"Synthetic demo events; no hosted model ran":"Recorded chat events · a single-call chat is not shown as multiple model calls"}. Moving markers show an active connection, not token streaming. Checks are structural.</p>
  </section>;
}

export function ChatPacketCanvas({requestId,prompt,answer,pending=false,synthetic=false}:{requestId:string;prompt:string;answer:string|null;pending?:boolean;synthetic?:boolean}) {
  const [events,setEvents]=useState<TraceEvent[]>([]),[disconnected,setDisconnected]=useState(false),[replayCount,setReplayCount]=useState<number|null>(null);
  useEffect(()=>{let active=true;const seen=new Set<number>();setEvents([]);setReplayCount(null);
    const add=(rows:TraceEvent[])=>{if(!active)return;const fresh=rows.filter(e=>!seen.has(e.sequence));fresh.forEach(e=>seen.add(e.sequence));if(fresh.length)setEvents(old=>[...old,...fresh].sort((a,b)=>a.sequence-b.sequence));};
    const source=new EventSource(`/api/v1/requests/${requestId}/events`);
    source.addEventListener("trace",message=>{try{add([JSON.parse((message as MessageEvent).data)]);setDisconnected(false);}catch{/* malformed records ignored */}});
    source.addEventListener("complete",()=>source.close());
    source.onerror=()=>{source.close();fetch(`/api/v1/traces/${requestId}`).then(r=>{if(!r.ok)throw Error();return r.json();}).then(d=>{add(d.events||[]);if(active)setDisconnected(!(d.events||[]).some((e:TraceEvent)=>e.event_type==="finished"));}).catch(()=>active&&setDisconnected(true));};
    return()=>{active=false;source.close();};
  },[requestId]);
  useEffect(()=>{if(replayCount===null)return;if(replayCount>=events.length){setReplayCount(null);return;}const timer=setTimeout(()=>setReplayCount(n=>n===null?null:n+1),240);return()=>clearTimeout(timer);},[replayCount,events.length]);
  return <PacketCanvas prompt={prompt} answer={replayCount===null?answer:null} events={replayCount===null?events:events.slice(0,replayCount)} pending={pending}
    synthetic={synthetic} replay={replayCount!==null} disconnected={disconnected} onReplay={()=>setReplayCount(0)} />;
}
