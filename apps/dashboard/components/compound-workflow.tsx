"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Check, CheckCircle2, Circle, Copy, GitBranch, Layers, Loader2, Play, RotateCcw, Sparkles, Square, XCircle } from "lucide-react";
import { api, Model } from "../lib/api";
import WorkflowMap, { WorkflowRun, stepState } from "./workflow-map";
import PacketCanvas from "./packet-canvas";

type Run = WorkflowRun;
type Unresolved = { request_id: string; created_at: string; unknown_calls: number; held_tokens: number };

const DEFAULT_PROMPT = "Calculate the total for 12 notebooks at $3 each and 5 pens at $2 each. Then apply a 10% discount to that total. Finally write a short explanation showing the original total, discount and amount due.";

const TEMPLATES = [
  { label: "Calculate & explain", prompt: DEFAULT_PROMPT },
  { label: "Plan a trip", prompt: "Plan a 3-day budget trip to Kyoto. First list the must-see places for each day, then estimate a daily cost, and finally write a short packing checklist." },
  { label: "Code + tests", prompt: "Write a Python function that checks whether a string is a valid email address. Then write three unit tests for it. Finally explain in two sentences how to run the tests." },
  { label: "Weekly update", prompt: "Turn these notes into a weekly update: finished the login page, fixed 4 bugs, next week start payments. First group the items into done and next, then draft a short friendly email to the team." },
  { label: "Pros, cons & advice", prompt: "List three benefits and three risks of remote work for a small team. Then combine them into a balanced one-paragraph recommendation." },
];

const STEP_LABEL: Record<string, string> = { waiting: "Waiting", running: "Working", repairing: "Fixing", checking: "Checking",
  completed: "Done", halted: "Stopped", blocked: "Not run" };

function StepIcon({ state }: { state: string }) {
  if (state === "completed") return <CheckCircle2 size={16} aria-hidden="true" />;
  if (state === "halted") return <XCircle size={16} aria-hidden="true" />;
  if (state === "repairing") return <RotateCcw size={16} aria-hidden="true" />;
  if (state === "running" || state === "checking") return <Loader2 size={16} aria-hidden="true" className="cw-spin" />;
  return <Circle size={16} aria-hidden="true" />;
}

function stopMessage(reason: string) {
  const messages: Record<string, string> = {
    model_took_too_long: "Stopped because a model took too long to answer. Choose a smaller or faster model, or split the task.",
    deadline_or_cancelled: "Stopped because the run was cancelled or reached its time limit.",
  };
  return messages[reason] ?? `Stop: ${reason}`;
}

export default function CompoundWorkflow({chatView=false,onBusyChange}:{chatView?:boolean;onBusyChange?:(busy:boolean)=>void}={}) {
  const [models, setModels] = useState<Model[]>([]);
  const [modelsLoaded, setModelsLoaded] = useState(false);
  const [planner, setPlanner] = useState("");
  const [pool, setPool] = useState<string[]>([]);
  const [prompt, setPrompt] = useState(DEFAULT_PROMPT);
  const [consent, setConsent] = useState(false);
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [connectingLocal, setConnectingLocal] = useState(false);
  const [copied, setCopied] = useState(false);
  const [unresolved, setUnresolved] = useState<Unresolved[]>([]);
  const [settling, setSettling] = useState(false);
  useEffect(()=>{onBusyChange?.(busy);},[busy,onBusyChange]);
  const generation = useRef(0);
  const mapRef = useRef<HTMLDivElement>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  function loadWorkflowModels(activeCheck = () => true) {
    return api<{models: Model[]}>("/v1/workflows/models").then(data => { if (!activeCheck()) return;
      setModels(data.models);
      const first = data.models.find(m => m.provider_model_id === "nvidia/nemotron-3.5-lightning-30b-a3b") || data.models[0];
      setPlanner(first?.id || "");
      const unique = data.models.filter((m, i, all) => all.findIndex(n => n.provider === m.provider && n.provider_model_id === m.provider_model_id) === i);
      setPool(unique.map(m => m.id));
    });
  }
  async function loadUnresolved() {
    setUnresolved((await api<{ runs: Unresolved[] }>("/v1/workflows/unresolved")).runs);
  }
  async function settleRun(id: string) {
    setSettling(true); setError("");
    try { setUnresolved((await api<{ runs: Unresolved[] }>(`/v1/workflows/${id}/reconcile`, {})).runs); }
    catch (e) { setError((e as Error).message); }
    finally { setSettling(false); }
  }
  // Refresh when a run stops: its own unknown calls may be what holds back the next one.
  useEffect(() => { if (!busy) void loadUnresolved().catch(() => { /* Starting a run reports the same problem. */ }); }, [busy]);
  async function connectLocalQuick() {
    setConnectingLocal(true); setError("");
    try {
      const res = await api<{ runtimes: Array<{ kind: string; name: string; base_url: string; status: string; models: unknown[] }> }>("/v1/local-llms/discover");
      const active = res.runtimes.find(r => r.status === "running" && r.models.length > 0);
      if (!active) {
        setError("No running Ollama (127.0.0.1:11434) or LM Studio (127.0.0.1:1234) server found locally.");
        return;
      }
      const { providers } = await api<{ providers: Array<{ local: boolean; enabled: boolean; base_url: string }> }>("/v1/providers");
      if (!providers.some(provider => provider.local && provider.enabled && provider.base_url === active.base_url)) {
        await api("/v1/providers", { name: active.name, kind: active.kind, base_url: active.base_url, models: active.models });
      }
      await loadWorkflowModels();
    } catch (e) { setError((e as Error).message); }
    finally { setConnectingLocal(false); }
  }
  useEffect(() => { let active = true;
    const loadGeneration = generation.current;
    const saved = new URLSearchParams(window.location.search).get("run");
    if (saved) api<Run>(`/v1/workflows/${encodeURIComponent(saved)}`).then(result => { if (active && loadGeneration === generation.current) { setRun(result); setBusy(["planning", "executing"].includes(result.status)); } }).catch(e => active && setError(e.message));
    loadWorkflowModels(() => active).catch(e => active && setError(String(e.message))).finally(() => active && setModelsLoaded(true));
    return () => { active = false; generation.current++; };
  }, []);
  useEffect(() => {
    if (!run || !["planning", "executing"].includes(run.status)) return;
    const id = run.request_id;
    let active = true;
    let pending = false;
    const token = generation.current;
    const timer = setInterval(() => { if (pending) return; pending = true; api<Run>(`/v1/workflows/${id}`).then(next => {
      if (!active || token !== generation.current) return;
      setError(""); setRun(next); if (!["planning", "executing"].includes(next.status)) setBusy(false);
    }).catch(e => { if (active && token === generation.current) setError(e.message); }).finally(() => { pending = false; }); }, 1000);
    return () => { active = false; clearInterval(timer); };
  }, [run?.request_id, run?.status]);

  const canRun = !busy && consent && !!planner && pool.length > 0 && !!prompt.trim();
  async function start() {
    if (!canRun) return;
    generation.current++;
    setBusy(true); setError(""); setRun(null); setCopied(false);
    try { const next = await api<Run>("/v1/workflows", { prompt, planner_model: planner,
      worker_models: pool, authorize_live: true, max_cost_usd: "0", max_model_calls: 8,
      max_total_tokens: 24000,
      // Models on this computer can need minutes for each step.
      max_latency_ms: models.some(m => m.local && (m.id === planner || pool.includes(m.id))) ? 900000 : 240000 });
      setRun(next);
      if(chatView) window.history.replaceState(null,"",`/chat?view=compound&run=${next.request_id}`);
      requestAnimationFrame(() => resultRef.current?.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" })); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  }
  function startOver() {
    generation.current++;
    setRun(null); setError(""); setCopied(false); setBusy(false);
    if (window.location.search.includes("run=")) window.history.replaceState(null, "", chatView ? "/chat?view=compound" : "/workflow");
  }
  async function copyAnswer() {
    if (!run?.answer) return;
    try { await navigator.clipboard.writeText(run.answer); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* optional */ }
  }

  const plannerName = models.find(m => m.id === planner)?.provider_model_id || "";
  const doneSteps = run ? run.nodes.filter(n => run.outputs[n.key]).length : 0;
  const totalSteps = run?.nodes.length || 0;
  const active = !!run && ["planning", "executing"].includes(run.status);
  const progress = !run ? 0 : run.answer ? 100 : run.status === "planning" ? 8 : totalSteps ? Math.max(12, Math.round((doneSteps / totalSteps) * 92)) : 10;
  const headline = !run ? "" : run.status === "planning" ? "Breaking your task into steps…" : active ? `Working on step ${Math.min(doneSteps + 1, totalSteps)} of ${totalSteps}` :
    run.answer ? "Your result is ready" : "The workflow stopped before finishing";

  return <div className="cw">
    {error && <div className="notice error" role="alert">{error}</div>}

    <section className="card padded cw-composer">
      <div className="cw-composer-head">
        <div>
          <h2>{chatView ? "Compound chat" : "What big task can I break down for you?"}</h2>
          <p className="small-copy">Describe a task with several parts. OpenFlow splits it into steps, gives each step to a suitable model, and joins everything into one answer.</p>
        </div>
        <span className="badge">$0 paid cap · 8 calls maximum</span>
      </div>

      <ol className="cw-how" aria-label="How compound tasks work">
        <li><span className="cw-how-num">1</span><div><strong>Break down</strong><small>A planner model writes the steps</small></div></li>
        <li><span className="cw-how-num">2</span><div><strong>Route each step</strong><small>Each step goes to a fitting model</small></div></li>
        <li><span className="cw-how-num">3</span><div><strong>Combine</strong><small>Every step’s output is kept in full</small></div></li>
      </ol>

      <div className="quick-starters cw-templates" role="group" aria-label="Task templates">
        {TEMPLATES.map(t => <button type="button" key={t.label} className={`starter-chip ${prompt === t.prompt ? "active" : ""}`} disabled={busy} onClick={() => setPrompt(t.prompt)}><Sparkles size={13} />{t.label}</button>)}
      </div>

      <label className="cw-prompt">Workflow prompt<textarea rows={5} value={prompt} maxLength={8000} onChange={e => setPrompt(e.target.value)} disabled={busy}
        placeholder="e.g. Research three laptops under $1000, compare them in a table, then recommend one for a student."
        onKeyDown={e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void start(); } }} /></label>
      <div className="cw-meta-row"><span className="small-copy">Tip: say what to do <em>first</em>, <em>then</em>, and <em>finally</em>. Press ⌘/Ctrl + Enter to run.</span><span className="small-copy mono">{prompt.length}/8000</span></div>

      {modelsLoaded && !models.length && <div className="inline-connect-row spaced"><span>No attested free-quota models are available.</span><button type="button" className="button secondary small" disabled={connectingLocal} onClick={() => void connectLocalQuick()}>{connectingLocal ? "Connecting…" : "Connect Local Ollama ($0)"}</button><Link className="text-link" href="/providers">Open Connections</Link><span className="small-copy">to check your saved providers.</span></div>}

      {models.length > 0 && <details className="task-options cw-models">
        <summary><GitBranch size={14} aria-hidden="true" /> Models · planner <strong>{plannerName || "none"}</strong> · {pool.length} worker{pool.length === 1 ? "" : "s"}</summary>
        <div className="inline-connect-row" style={{ marginBottom: 10 }}>
          <button type="button" className="button secondary small" disabled={connectingLocal || busy} onClick={() => void connectLocalQuick()}>{connectingLocal ? "Connecting…" : "Connect Local Ollama ($0)"}</button>
          <span className="small-copy">Add $0 local Ollama/LM Studio models into the workflow planner &amp; worker pool.</span>
        </div>
        <label>Planning model<select value={planner} onChange={e => setPlanner(e.target.value)} disabled={busy}>
          {models.map(m => <option key={m.id} value={m.id}>{m.provider_model_id} · {m.provider.slice(0, 8)}</option>)}
        </select></label>
        <fieldset className="cw-pool"><legend>Worker pool</legend>{models.map(m => <label className="check-label" key={m.id}>
          <input type="checkbox" checked={pool.includes(m.id)} disabled={busy} onChange={e => setPool(p => e.target.checked ? [...p, m.id] : p.filter(id => id !== m.id))} />
          {m.provider_model_id} · configured {m.tier} tier · {m.provider.slice(0, 8)}
        </label>)}</fieldset>
        <p className="small-copy">Both provider accounts are owner-attested as free quota with no paid fallback. Published/configured token prices are retained separately. Account billing is not independently verified.</p>
      </details>}

      {!busy && unresolved.length > 0 && <div className="notice" role="status">
        <p>{unresolved.length === 1 ? "An earlier run" : `${unresolved.length} earlier runs`} ended without a usage report, so a new run cannot start yet. Counting it as used keeps its full reservation on record.</p>
        <ul>{unresolved.map(r => <li key={r.request_id}>{new Date(r.created_at).toLocaleString()} · {r.unknown_calls} call(s) · {r.held_tokens} tokens held{" "}
          <button type="button" className="button secondary small" disabled={settling} onClick={() => void settleRun(r.request_id)}>Count as used and continue</button></li>)}</ul>
      </div>}

      <div className="cw-run-row">
        <label className="check-label cw-consent"><input type="checkbox" checked={consent} disabled={busy} onChange={e => setConsent(e.target.checked)} />Run on my confirmed free quotas within these limits</label>
        <div className="button-row">
          {busy && run && <button className="button secondary" onClick={() => void api(`/v1/workflows/${run.request_id}/cancel`, {}).catch(e => setError(e.message))}><Square size={13} /> Stop after current call</button>}
          <button className="button primary" disabled={!canRun} onClick={() => void start()}>{busy ? <Loader2 size={15} className="cw-spin" /> : <Play size={15} />}{busy ? "Running workflow…" : "Run connected workflow"}</button>
        </div>
      </div>
      <p className="small-copy cw-fineprint">Experimental real-model workflow. An LLM proposes the graph; worker choice uses its estimated tiers. The trained tier router is not active. Checks inspect answer structure, not semantic correctness. Do not include credentials or hidden evaluation answers.{chatView && " Each message runs an independent workflow; earlier chat messages are not added automatically."}</p>
    </section>

    <div ref={resultRef}>
      {run && <section className="card padded spaced cw-result" aria-label="Workflow progress">
        <div className="cw-result-head">
          <div><h2>{headline}</h2><p className="small-copy">{totalSteps ? `${doneSteps} of ${totalSteps} steps done` : "Planning steps"} · {run.budget?.model_calls || 0} reserved calls · {run.budget?.consumed_tokens ?? "unknown"} tokens · usage {run.budget?.usage_status || "pending"}</p></div>
          <div className="button-row">
            <span className={`badge ${run.answer ? "success" : ""}`}>{run.status}</span>
            {!active && <button type="button" className="button secondary small" onClick={startOver}><RotateCcw size={13} /> New task</button>}
          </div>
        </div>
        <div className="cw-progress" role="progressbar" aria-label="Workflow completion" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}><span style={{ width: `${progress}%` }} /></div>

        {run.answer && <div className="cw-answer">
          <div className="chat-answer-head"><h2 id="workflow-combined-answer">Combined full results</h2>
            <button type="button" className="copy-btn" onClick={() => void copyAnswer()}>{copied ? <><Check size={12} />Copied</> : <><Copy size={12} />Copy result</>}</button></div>
          <pre className="workflow-output">{run.answer}</pre>
        </div>}
        {run.stop_reason && !run.answer && <p className="notice" role="status">{stopMessage(run.stop_reason)}</p>}

        {run.nodes.length > 0 && <><h3 className="subheading"><Layers size={15} aria-hidden="true" /> Steps</h3>
        <ol className="cw-steps">{run.nodes.map((n, index) => { const state = stepState(run, n);
          const attempts = run.attempts.filter(a => a.node === n.key);
          const model = run.outputs[n.key] ? attempts.find(a => a.state === "accepted")?.provider_model || attempts.at(-1)?.provider_model : attempts.at(-1)?.provider_model;
          return <li key={n.key} className={`cw-step cw-step-${state}`}>
            <span className="cw-step-icon"><StepIcon state={state} /></span>
            <div className="cw-step-body">
              <div className="cw-step-title"><strong>{index + 1}. {n.title}</strong><span className={`cw-chip cw-chip-${state}`}>{STEP_LABEL[state] || state}</span></div>
              <p>{n.task}</p>
              <p className="small-copy">Depends on: {n.depends_on.join(", ") || "none"} · estimated tier: {n.tier}{model ? ` · ${model}` : ""}</p>
              {attempts.length > 1 && <p className="small-copy">{attempts.length} attempts · {attempts.map(a => `v${a.version} ${a.state}`).join(" → ")}</p>}
              {run.outputs[n.key] && <details><summary>Preserved step output</summary><pre className="workflow-output">{run.outputs[n.key].text}</pre><p className="small-copy mono">Artifact {run.outputs[n.key].artifact_id}</p></details>}
            </div>
          </li>; })}</ol></>}
        {run.stop_reason && run.answer && <p className="small-copy">{stopMessage(run.stop_reason)}</p>}
        <details className="chat-receipt"><summary>Call receipts and raw status</summary><pre className="json">{JSON.stringify(run, null, 2)}</pre></details>
      </section>}
    </div>

    <details className="cw-visual" open>
      <summary>Visual flow map</summary>
      <div ref={mapRef}>{chatView?<PacketCanvas workflow={run} prompt={run?.prompt||prompt} answer={run?.answer||null} disconnected={!!error} />:
        <WorkflowMap run={run} draftPrompt={prompt} plannerName={plannerName} connectionError={error} />}</div>
    </details>
  </div>;
}
