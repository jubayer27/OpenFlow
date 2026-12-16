"use client";

import { ArrowDown, ArrowRight, Boxes, Check, CheckCircle2, Circle, Cpu, FileText,
  GitBranch, Loader2, LockKeyhole, MessageSquare, RotateCcw, XCircle } from "lucide-react";

export type WorkflowNode = { key: string; title: string; task: string; depends_on: string[]; tier: string };
export type WorkflowAttempt = { node: string; version: number; model_id: string; provider_model: string;
  state: string; finish_reason?: string; verification?: string; latency_ms?: number };
export type WorkflowRun = { request_id: string; status: string; prompt: string; nodes: WorkflowNode[];
  attempts: WorkflowAttempt[]; outputs: Record<string, { text: string; title: string; model_id: string; artifact_id: string }>;
  answer: string | null; stop_reason?: string;
  budget?: { model_calls: number; consumed_tokens: number | null; usage_status: string } };

type State = "waiting" | "running" | "repairing" | "checking" | "completed" | "halted" | "blocked";
const labels: Record<State, string> = { waiting: "Waiting", running: "Running", repairing: "Repairing",
  checking: "Checking", completed: "Completed", halted: "Halted", blocked: "Not run" };
const activeRun = (run: WorkflowRun | null) => !!run && ["planning", "executing"].includes(run.status);

function StateMark({ state }: { state: State }) {
  const Icon = state === "completed" ? CheckCircle2 : state === "halted" ? XCircle :
    state === "repairing" ? RotateCcw : ["running", "checking"].includes(state) ? Loader2 : Circle;
  return <span className={`wm-state wm-state-${state}`}><Icon size={13} aria-hidden="true" />{labels[state]}</span>;
}

function Arrow({ down = false, active = false }: { down?: boolean; active?: boolean }) {
  const Icon = down ? ArrowDown : ArrowRight;
  return <span className={`wm-arrow ${down ? "wm-arrow-down" : ""} ${active ? "wm-arrow-active" : ""}`} aria-hidden="true"><Icon size={20} /></span>;
}

export function stepState(run: WorkflowRun, node: WorkflowNode): State {
  if (run.outputs[node.key]) return "completed";
  const latest = run.attempts.filter(a => a.node === node.key).at(-1);
  if (latest?.state === "usage_unknown") return "halted";
  if (!activeRun(run)) return latest ? "halted" : "blocked";
  if (latest?.state === "needs_repair") return "repairing";
  if (latest?.state === "received" || latest?.state === "accepted") return "checking";
  if (latest?.state === "running") return latest.version > 1 ? "repairing" : "running";
  return "waiting";
}

export default function WorkflowMap({ run, draftPrompt, plannerName, connectionError = "" }:
  { run: WorkflowRun | null; draftPrompt: string; plannerName: string; connectionError?: string }) {
  const active = activeRun(run);
  const stopped = !!run && !active && run.status !== "completed";
  const planning = run?.attempts.filter(a => a.node === "planner").at(-1);
  const plannerState: State = !run ? "waiting" : run.nodes.length ? "completed" : stopped ? "halted" : "running";
  const count = run ? run.nodes.filter(n => run.outputs[n.key]).length : 0;
  const combined: State = run?.status === "completed" && run.answer !== null ? "completed" : stopped ? "blocked" : "waiting";
  const prompt = run?.prompt || draftPrompt;
  const status = connectionError && active ? "Connection interrupted" : !run ? "Ready when you are" : active ?
    run.status === "planning" ? "Planning your steps" : `${count} of ${run.nodes.length} steps completed` :
    run.status === "completed" ? "All results preserved" : "Workflow stopped";
  return <section className="card padded spaced workflow-map" aria-label="Workflow map">
    <header className="wm-header"><div><span className="eyebrow">YOUR PROMPT, IN MOTION</span><h2>Follow the workflow</h2></div>
      <span className={`wm-mode ${active && !connectionError ? "wm-mode-live" : ""}`}>
        <span aria-hidden="true" />{!run ? "Preview" : active ? connectionError ? "Disconnected" : "Live · 1s updates" : "Saved run"}
      </span>
    </header>
    <p className="wm-announcement" role="status" aria-live="polite">{status}</p>
    {connectionError && active && <p className="wm-caution">Updates are interrupted. The last saved state is shown; the server may still be working.</p>}
    <div className="wm-entry">
      <div className={`wm-box wm-prompt wm-box-${run ? "completed" : "waiting"}`} data-stage="prompt" data-state={run ? "completed" : "waiting"}>
        <div className="wm-box-heading"><MessageSquare size={18} aria-hidden="true" /><h3>Your prompt</h3></div>
        <p className="wm-excerpt">{prompt || "Describe your task above to begin."}</p>
        <span className="wm-caption">{run ? "Original request retained" : "Nothing is sent until you run"}</span>
      </div>
      <Arrow active={plannerState === "running"} />
      <div className={`wm-box wm-box-${plannerState}`} data-stage="planner" data-state={plannerState}>
        <div className="wm-box-heading"><GitBranch size={18} aria-hidden="true" /><h3>Plan the subtasks</h3><StateMark state={plannerState} /></div>
        <p className="wm-model-name">{planning?.provider_model || plannerName || "Your selected planning model"}</p>
        <p className="wm-caption">{run?.nodes.length ? `${run.nodes.length} subtasks with their dependencies` :
          plannerState === "running" ? "Reading your request and proposing a task graph…" :
          plannerState === "halted" ? "A usable task graph was not produced." : "A model will propose up to three steps."}</p>
      </div>
    </div>
    <Arrow down active={!!run?.nodes.length && active} />
    <div className="wm-lane-headings" aria-hidden="true"><span>SUBTASKS & INPUTS</span><span>SELECTED MODEL</span><span>RESULTS & CHECKS</span></div>
    {!run?.nodes.length ? <div className="wm-placeholder"><Boxes size={24} aria-hidden="true" />
      <p>{plannerState === "running" ? "Subtasks will appear here as soon as the plan is validated." :
        plannerState === "halted" ? "No worker steps were dispatched from this plan." : "Your subtasks, selected models and results will appear here."}</p>
      <span className="wm-caption">Steps wait for their inputs. Completed outputs stay saved.</span>
    </div> : <ol className="wm-lanes" aria-label="Subtask routing lanes">
      {run.nodes.map((node, i) => {
        const state = stepState(run, node);
        const attempts = run.attempts.filter(a => a.node === node.key);
        const latest = attempts.at(-1);
        const output = run.outputs[node.key];
        const working = ["running", "repairing", "checking"].includes(state) && !connectionError;
        return <li className={`wm-lane wm-lane-${state}`} key={node.key} id={`workflow-step-${node.key}`} data-node={node.key} data-state={state}>
          <div className={`wm-box wm-task wm-box-${state}`}>
            <div className="wm-box-heading"><span className="wm-step-number">{i + 1}</span><h3>{node.title}</h3></div>
            <p className="wm-task-text">{node.task}</p>
            <div className="wm-dependencies"><span>Inputs</span>{node.depends_on.length ? node.depends_on.map(key =>
              <a key={key} href={`#workflow-step-${key}`}><ArrowRight size={11} aria-hidden="true" />{run.nodes.find(n => n.key === key)?.title || key}</a>) :
              <span className="wm-input-chip">Original prompt</span>}</div>
          </div>
          <Arrow active={working} />
          <div className={`wm-box wm-worker wm-box-${state}`}>
            <div className="wm-box-heading"><Cpu size={18} aria-hidden="true" /><h3>Model routing</h3></div>
            <p className="wm-model-name">{latest?.provider_model || (state === "blocked" ? "No model dispatched" : "Awaiting selection")}</p>
            <p className="wm-caption">Requested tier: {node.tier} · heuristic selection</p>
            {latest && <span className="wm-attempt">Attempt {latest.version}{latest.version > 1 ? " · bounded repair" : ""}</span>}
            {attempts.length > 1 && <details className="wm-history"><summary>Earlier attempts</summary>{attempts.slice(0, -1).map(a =>
              <p className="wm-caption" key={a.version}>{a.provider_model}: {a.finish_reason === "length" ? "token cap reached" : a.state.replaceAll("_", " ")}</p>)}</details>}
          </div>
          <Arrow active={working} />
          <div className={`wm-box wm-result wm-box-${state}`}>
            <div className="wm-box-heading"><FileText size={18} aria-hidden="true" /><h3>Step result</h3><StateMark state={state} /></div>
            {output ? <><p className="wm-result-preview">{output.text}</p><span className="wm-caption wm-saved"><LockKeyhole size={12} aria-hidden="true" />Full output saved · structure checked</span>
              <details className="wm-full-result"><summary>View step {i + 1} full result</summary><pre className="workflow-output">{output.text}</pre><p className="wm-artifact">Artifact {output.artifact_id}</p></details></> :
              <p className="wm-caption">{state === "halted" ? latest?.state === "usage_unknown" ? "Usage is unknown. Further dispatch is stopped." : "This step did not produce an accepted result." :
                state === "blocked" ? "No result. This step was not executed." : state === "repairing" ? "Rechecking this step within the repair limit." :
                state === "checking" ? "Response received; checking its structure." : state === "running" ? "The model is working on this step…" : "Waiting for required inputs and an available call."}</p>}
          </div>
        </li>;
      })}
    </ol>}
    <Arrow down active={false} />
    <div className="wm-exit">
      <div className={`wm-box wm-combine wm-box-${combined}`} data-stage="combine" data-state={combined}>
        <div className="wm-box-heading"><Boxes size={18} aria-hidden="true" /><h3>Arrange & combine</h3><StateMark state={combined} /></div>
        <p className="wm-caption">{combined === "completed" ? `${count} full step outputs bundled in dependency order.` : stopped ?
          "A complete bundle was not produced. Earlier accepted outputs remain saved." : "Waits for all required results. Preserves every accepted output."}</p>
        <span className="wm-preserve"><LockKeyhole size={12} aria-hidden="true" />No lossy rewriting</span>
      </div>
      <Arrow active={false} />
      <div className={`wm-box wm-final wm-box-${combined === "completed" ? "completed" : stopped ? "halted" : "waiting"}`} data-stage="output" data-state={combined === "completed" ? "completed" : stopped ? "halted" : "waiting"}>
        <div className="wm-box-heading">{combined === "completed" ? <Check size={19} aria-hidden="true" /> : <FileText size={18} aria-hidden="true" />}<h3>Final output</h3><StateMark state={combined === "completed" ? "completed" : stopped ? "halted" : "waiting"} /></div>
        <p className="wm-caption">{run?.answer ? "Your complete result is available below with all original step outputs." : stopped ? "No complete answer returned. Review the stop reason and saved results." : "The complete answer will appear when the workflow finishes."}</p>
        {run?.answer && <a className="text-link" href="#workflow-combined-answer">Read combined output <ArrowDown size={13} aria-hidden="true" /></a>}
      </div>
    </div>
    <p className="wm-footnote">{run ? `${count}/${run.nodes.length || "—"} step outputs saved · ${run.budget?.model_calls ?? 0} reserved calls · ` : ""}
      Combines saved outputs synchronously. Structure checks do not establish correctness.</p>
  </section>;
}
