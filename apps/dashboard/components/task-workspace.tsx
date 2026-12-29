"use client";

import Link from "next/link";
import { ArrowUpRight, FileText, FolderOpen, History, Plus, Send, ShieldCheck, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, costLabel, Model, Result, startingRoute, StartingRoute } from "../lib/api";
import MarkdownView from "./markdown";

type Route = "local" | "zero_price" | "cloud_and_local" | "plan_local" | "demo";
type Files = { paths: string[]; edit_target: string | null; edit_targets?: string[] };
type Turn = {
  id: string;
  request_id?: string | null;
  status?: string;
  content: string;
  result: Result | null;
  task?: {
    phase: "planning" | "work";
    paths: string[];
    partial_paths?: string[];
    edit?: { path: string; paths?: string[] };
    applied_at?: string;
    applied_path?: string;
    applied_paths?: string[];
    resume_files?: Files;
    plan_turn_id?: string;
  };
};
type Thread = { id: string; revision: number; turns: Turn[] };
export type TaskSummary = { id: string; title?: string | null; turn_count: number };
type Folder = {
  dir: string;
  parent: string | null;
  workspace_name: string;
  entries: { path: string; name: string; kind: "file" | "dir" }[];
};
type RequestBody = Files & {
  turn_id: string;
  revision: number;
  content: string;
  route: Route;
  usd_cap: string;
  adaptive: boolean;
  allow_cloud_files?: boolean;
  resume_plan_id?: string;
};
type EditPreview = {
  path: string;
  paths?: string[];
  files?: { path: string; diff: string }[];
  diff: string;
  approval: string;
};

const COMPATIBLE_FILE = /(?:\.(?:md|txt|docx|csv|json|yaml|yml|xml|toml|ini|cfg|py|js|jsx|ts|tsx|css|html|svg|c|cpp|h|hpp|go|rs|java|kt|cs|rb|php|sh|sql|tex|png|jpe?g|webp|gif)|(?:^|\/)(?:Makefile|Dockerfile))$/i;
const DOCUMENT_OR_IMAGE = /\.(?:docx|png|jpe?g|webp|gif)$/i;
const LIST_PATH = "/v1/conversations?kind=task";

const ROUTES: Record<Route, { label: string; data: string }> = {
  local: { label: "On this device", data: "Only local models receive this task and its files." },
  zero_price: { label: "Local and zero-price APIs", data: "Eligible cloud models can receive this prompt and prior cloud text. OpenFlow uses your configured zero prices." },
  cloud_and_local: { label: "Local and paid APIs", data: "Eligible cloud models can receive this prompt and prior cloud text. The USD cap applies to this run." },
  plan_local: { label: "Cloud plan, local work", data: "The cloud planner receives your task description. A local model receives the plan and selected files." },
  demo: { label: "Demo", data: "Demo uses a simulated answer without sending a model request." },
};

export default function TaskWorkspace({ initialTaskId, demo = false }: { initialTaskId?: string; demo?: boolean }) {
  const [list, setList] = useState<TaskSummary[]>([]);
  const [task, setTask] = useState<Thread | null>(null);
  const [folder, setFolder] = useState<Folder | null>(null);
  const [fileOpen, setFileOpen] = useState(false);
  const [files, setFiles] = useState<string[]>([]);
  const [editTargets, setEditTargets] = useState<string[]>([]);
  const [content, setContent] = useState("");
  const [route, setRoute] = useState<Route>(demo ? "demo" : "local");
  const [cap, setCap] = useState("0");
  const start = useRef<StartingRoute>({ scope: "local", cap: "0" });
  const routeTouched = useRef(demo);
  // Until the model list arrives, a task could run on a different route than the one shown next.
  const [routeReady, setRouteReady] = useState(demo);
  const [allowCloudFiles, setAllowCloudFiles] = useState(false);
  const [adaptive, setAdaptive] = useState(false);
  const [busy, setBusy] = useState(!!initialTaskId);
  const [error, setError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [notice, setNotice] = useState("");
  const [retry, setRetry] = useState<{ id: string; request: RequestBody } | null>(null);
  const [preview, setPreview] = useState<(EditPreview & { turnId: string }) | null>(null);
  const usesPaid = route === "cloud_and_local" || route === "plan_local";
  const cloudFiles = (route === "zero_price" || route === "cloud_and_local") && files.length > 0;
  const paidCapValid = Number.isFinite(Number(cap)) && Number(cap) > 0;
  const latestPlan = task?.turns.filter(turn => turn.task?.phase === "planning" &&
    turn.result?.status === "completed" && turn.result.budget.usage_status === "known" &&
    turn.result.answer && !turn.result.violations?.length).at(-1);
  const canResumePlan = latestPlan && !task?.turns.some(turn =>
    turn.task?.plan_turn_id === latestPlan.id && turn.result?.status === "completed" && turn.result.answer);
  const pending = task?.turns.some(turn => !turn.result && turn.status !== "failed");
  const canSubmit = routeReady && !busy && !pending && !retry && !!content.trim() &&
    (!usesPaid || paidCapValid) && (!cloudFiles || allowCloudFiles) && (route !== "demo" || !files.length);

  async function refreshList() {
    try {
      const data = await api<{ conversations: TaskSummary[] }>(LIST_PATH);
      setList(data.conversations);
      setHistoryError("");
    } catch (e) {
      setHistoryError((e as Error).message);
    }
  }

  async function browse(dir: string) {
    try {
      setFolder(await api<Folder>(`/v1/companion/files?dir=${encodeURIComponent(dir)}`));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  useEffect(() => {
    void refreshList();
    void api<{ models: Model[] }>("/v1/models").then(data => startingRoute(data.models)).then(found => {
      if (!found) return;
      start.current = found;
      if (!routeTouched.current) { setRoute(found.scope); setCap(found.cap); }
    }).catch(() => { /* The local route stays selected, and running a task reports the problem. */ }).finally(() => setRouteReady(true));
    if (!initialTaskId) return;
    let active = true;
    api<Thread>(`/v1/conversations/${initialTaskId}`)
      .then(opened => { if (active) setTask(opened); })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [initialTaskId]);

  function resetDraft() {
    setContent("");
    setFiles([]);
    setEditTargets([]);
    setAllowCloudFiles(false);
    setFileOpen(false);
    setRetry(null);
    setPreview(null);
    setNotice("");
  }

  async function openThread(id: string, refresh = false) {
    setBusy(true);
    setError("");
    try {
      const opened = id ? await api<Thread>(`/v1/conversations/${id}`) : null;
      setTask(opened);
      if (refresh) {
        if (!opened?.turns.some(turn => !turn.result && turn.status !== "failed")) setRetry(null);
      } else {
        resetDraft();
        setRoute(start.current.scope);
        setCap(start.current.cap);
        setAdaptive(false);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function run(resend = false, resume = false) {
    const plan = resume ? latestPlan : undefined;
    const prompt = (plan?.content || content).trim();
    if (busy || (resend && !retry) || (resume && !plan) || (!resend && !resume && !canSubmit)) return;
    setBusy(true);
    setError("");
    setNotice("");
    setPreview(null);
    let active = task;
    let attempt = resend ? retry : null;
    try {
      if (!active) {
        active = await api<Thread>(LIST_PATH, {});
        setTask(active);
      }
      const chosenEdits = plan
        ? [
            ...(plan.task?.resume_files?.edit_target ? [plan.task.resume_files.edit_target] : []),
            ...(plan.task?.resume_files?.edit_targets ?? []),
          ]
        : editTargets;
      attempt ??= {
        id: active.id,
        request: {
          turn_id: crypto.randomUUID(),
          revision: active.revision,
          content: prompt,
          route: plan ? "local" : route,
          usd_cap: plan || !usesPaid ? "0" : cap,
          adaptive,
          paths: plan ? plan.task?.resume_files?.paths ?? [] : files,
          edit_target: chosenEdits.length === 1 ? chosenEdits[0] : null,
          ...(chosenEdits.length > 1 ? { edit_targets: chosenEdits } : {}),
          ...(cloudFiles && allowCloudFiles && !plan ? { allow_cloud_files: true } : {}),
          ...(plan ? { resume_plan_id: plan.id } : {}),
        },
      };
      setTask(await api<Thread>(`/v1/tasks/${attempt.id}/run`, attempt.request));
      resetDraft();
      await refreshList();
    } catch (e) {
      setError((e as Error).message);
      if (attempt && active) {
        try {
          const saved = await api<Thread>(`/v1/conversations/${active.id}`);
          setTask(saved);
          const work = saved.turns.find(t => t.id === attempt?.request.turn_id);
          const plan = saved.turns.find(t => t.id === `${attempt?.request.turn_id}-plan`);
          setRetry((work && !work.result && work.status !== "failed") ||
            (plan && !plan.result && plan.status !== "failed") ? attempt : null);
          if (work?.result) {
            setError("");
            resetDraft();
            void refreshList();
          }
        } catch {
          setRetry(attempt);
        }
      }
    } finally {
      setBusy(false);
    }
  }

  async function review(turn: Turn) {
    if (!task) return;
    setBusy(true);
    setError("");
    setPreview(null);
    try {
      const result = await api<EditPreview>(`/v1/tasks/${task.id}/turns/${turn.id}/edit`);
      setPreview({ ...result, turnId: turn.id });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!task || !preview) return;
    setBusy(true);
    setError("");
    try {
      const applied = await api<{ path: string; paths?: string[] }>(
        `/v1/tasks/${task.id}/turns/${preview.turnId}/edit`,
        { approval: preview.approval },
      );
      setNotice(`Saved changes to ${applied.path || preview.path}.`);
      setPreview(null);
      setTask(await api<Thread>(`/v1/conversations/${task.id}`));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const editableFiles = files.filter(file => !DOCUMENT_OR_IMAGE.test(file));
  const editSelectValue = editTargets.length === 0
    ? ""
    : editTargets.length === 1
      ? editTargets[0]
      : editTargets.length === editableFiles.length && editableFiles.length > 1
        ? "__all__"
        : "__custom__";

  function toggleFile(path: string) {
    setAllowCloudFiles(false);
    if (files.includes(path)) {
      setFiles(files.filter(file => file !== path));
      setEditTargets(editTargets.filter(file => file !== path));
    } else if (files.length < 4) {
      setFiles([...files, path]);
    }
  }

  function toggleEditTarget(path: string) {
    setAllowCloudFiles(false);
    if (editTargets.includes(path)) {
      setEditTargets(editTargets.filter(file => file !== path));
    } else {
      setEditTargets(editableFiles.filter(file => file === path || editTargets.includes(file)));
    }
  }

  return <div className="task-workspace">
    <aside className="card padded task-history-panel" aria-label="Saved tasks">
      <div className="task-history-heading"><History size={18} aria-hidden="true" /><h2>Task history</h2></div>
      <button type="button" className="button secondary" disabled={busy} onClick={() => void openThread("")}>
        <Plus size={16} /> New task
      </button>
      <label>Saved tasks<select aria-label="Saved tasks" value={task?.id ?? ""} disabled={busy} onChange={e => void openThread(e.target.value)}>
        <option value="">Choose a task</option>
        {list.map(item => <option key={item.id} value={item.id}>{item.title || "Untitled task"}</option>)}
      </select></label>
      {historyError && <p className="small-copy" role="status">Could not load saved tasks. <button type="button" className="button secondary small" onClick={() => void refreshList()}>Reload history</button></p>}
      <Link className="text-link" href="/providers">Model connections <ArrowUpRight size={13} /></Link>
      <Link className="text-link" href="/playground/advanced">Advanced runner <ArrowUpRight size={13} /></Link>
    </aside>

    <section className="card padded task-main" aria-label="Task conversation">
      {error && <p className="notice error" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
      <div aria-live="polite">
        {!task?.turns.length && <div className="task-welcome"><h2>What do you want to get done?</h2>
          <p>Describe a deliverable, ask a question about a file, or propose an edit you can review.</p>
        </div>}
        {task?.turns.map(turn => <article className="task-turn" key={turn.id}>
          <p className="task-user">{turn.content}</p>
          <p className="task-step">{turn.task?.phase === "planning" ? "Cloud plan" :
            turn.task?.plan_turn_id ? "Local implementation" : "Task result"}</p>
          {turn.task?.paths?.length ? <p className="small-copy">{turn.task.paths.join(" · ")}</p> : null}
          {turn.task?.partial_paths?.length ? <p className="small-copy">Too long to read in full, so only part was used: {turn.task.partial_paths.join(" · ")}</p> : null}
          {!turn.result ? <p>{turn.status === "failed" ? "Run interrupted. Usage is unresolved." : "Waiting for the saved result."}</p> : turn.result.synthetic ? (
            turn.result.status === "completed" ? <>
              <p className="task-step">Demo completed without a live model call.</p>
              {turn.result.answer && <MarkdownView text={turn.result.answer} />}
            </> : <p>Demo stopped. {turn.result.stop_reason.replaceAll("_", " ")}.</p>
          ) : turn.result.answer && turn.task?.edit ? (
            <p>{turn.task.applied_at ? "File edit saved." : "The model returned a proposed edit."}</p>
          ) : turn.result.answer ? <MarkdownView text={turn.result.answer} /> : (
            <p>{turn.result.stop_reason === "no_feasible_action"
              ? "No eligible model fits this task and its limits."
              : `Task stopped: ${turn.result.stop_reason.replaceAll("_", " ")}.`}</p>
          )}
          {turn.result && !turn.result.synthetic && <div className="task-receipt">
            {turn.result.final_plan?.model_id && <span title={turn.result.final_plan.model_id}>
              {turn.result.final_plan.model_id.replace(/^[a-f0-9-]{36}:/i, "")}
            </span>}
            <span>{turn.result.budget.model_calls} {turn.result.budget.model_calls === 1 ? "call" : "calls"}</span>
            {turn.result.usage && <span>{turn.result.usage.input_tokens + turn.result.usage.output_tokens} tokens</span>}
            <strong>{costLabel(turn.result)}</strong>
            {turn.request_id && <Link href={`/requests/${turn.request_id}`} className="text-link">Receipt <ArrowUpRight size={13} /></Link>}
          </div>}
          {!turn.result && turn.request_id && <Link href={`/requests/${turn.request_id}`} className="text-link">Inspect request <ArrowUpRight size={13} /></Link>}
          {turn.task?.applied_at ? <p className="small-copy">Changes applied to {turn.task.applied_path || turn.task.edit?.path}.</p> :
            turn.task?.edit && turn.result?.status === "completed" && !turn.result.synthetic &&
            !!turn.result.answer && turn.result.budget.usage_status === "known" && !turn.result.violations?.length &&
            <button type="button" className="button secondary small" disabled={busy} onClick={() => void review(turn)}>
              Review edit to {turn.task.edit.path}
            </button>}
        </article>)}
      </div>
      {preview && <section className="task-edit" aria-label="Proposed file changes">
        <h2>Proposed change to {preview.path}</h2>
        {preview.files && preview.files.length > 1
          ? preview.files.map(item => <div key={item.path}>
            <p className="small-copy"><strong>{item.path}</strong></p>
            <pre>{item.diff}</pre>
          </div>)
          : <pre>{preview.diff}</pre>}
        <div className="button-row">
          <button type="button" className="button primary" disabled={busy} onClick={() => void apply()}>Apply this edit</button>
          <button type="button" className="button secondary" disabled={busy} onClick={() => setPreview(null)}>Keep file as is</button>
        </div>
      </section>}
      {retry && <div className="button-row"><button type="button" disabled={busy} className="button secondary"
        onClick={() => void run(true)}>Recover this request</button></div>}
      {pending && task && <div className="button-row"><button type="button" disabled={busy} className="button secondary"
        onClick={() => void openThread(task.id, true)}>Refresh saved task</button></div>}
      {canResumePlan && !pending && <div className="button-row"><button type="button" disabled={busy} className="button secondary"
        onClick={() => void run(false, true)}>Use saved plan locally</button></div>}

      <form className="task-composer" onSubmit={e => { e.preventDefault(); void run(); }}>
        <div className="task-draft">
          <label>Your task<textarea rows={5} value={content} maxLength={6000} disabled={busy || pending || !!retry}
            placeholder="Describe the result you want. Attach a file if the task needs it."
            onChange={e => setContent(e.target.value)} required /></label>
          <div className="task-attachments">
            <button type="button" className="button secondary" disabled={busy || pending}
              aria-expanded={fileOpen} onClick={() => {
                setFileOpen(!fileOpen);
                if (!fileOpen && !folder) void browse(".");
              }}><FolderOpen size={16} /> Workspace files</button>
            {files.length > 0 && <span>{files.length} of 4 files selected</span>}
          </div>
          {fileOpen && folder && <section className="task-file-panel" aria-label="Workspace file picker">
            <p className="small-copy"><strong>{folder.workspace_name}</strong> {folder.dir !== "." && `/ ${folder.dir}`}</p>
            {folder.parent !== null && <button type="button" className="button secondary small" disabled={busy}
              onClick={() => void browse(folder.parent!)}>Up a folder</button>}
            <ul>
              {folder.entries.filter(entry => entry.kind === "dir" || COMPATIBLE_FILE.test(entry.path)).map(entry =>
                <li key={entry.path}><button type="button" className="button secondary small" disabled={busy ||
                  (entry.kind === "file" && files.length >= 4 && !files.includes(entry.path))}
                  aria-pressed={entry.kind === "file" ? files.includes(entry.path) : undefined}
                  onClick={() => entry.kind === "dir" ? void browse(entry.path) : toggleFile(entry.path)}>
                  {entry.kind === "dir" ? <FolderOpen size={14} /> : <FileText size={14} />}{entry.name}
                </button></li>)}
            </ul>
            <p className="small-copy">Select up to four source, text, Word, or image files.</p>
            {!folder.entries.length && <p className="small-copy">Add files to this workspace or start OpenFlow with <code>--workspace-dir</code> pointing to an existing project folder.</p>}
          </section>}
          {files.length > 0 && <div className="chips" aria-label="Selected files">{files.map(file => <span className="badge" key={file}>
            {file}<button type="button" className="icon-button" disabled={busy} aria-label={`Remove ${file}`}
              onClick={() => toggleFile(file)}><X size={12} /></button></span>)}</div>}
          {editableFiles.length > 0 && <label>File to edit<select value={editSelectValue} disabled={busy}
            onChange={e => {
              const next = e.target.value;
              setAllowCloudFiles(false);
              if (!next) setEditTargets([]);
              else if (next === "__all__") setEditTargets(editableFiles);
              else if (next !== "__custom__") setEditTargets([next]);
            }}>
            <option value="">Return an answer only</option>
            {editableFiles.length > 1 && <option value="__all__">All selected editable files ({editableFiles.length})</option>}
            {editSelectValue === "__custom__" && <option value="__custom__">Selected subset ({editTargets.length} files)</option>}
            {editableFiles.map(file => <option key={file} value={file}>{file}</option>)}
          </select></label>}
          {editableFiles.length > 1 && <fieldset className="task-multifile-checks" aria-label="Files to edit">
            <legend className="small-copy">Choose one or more files to include in the reviewed patch:</legend>
            {editableFiles.map(file => <label className="task-check" key={file}>
              <input type="checkbox" checked={editTargets.includes(file)} disabled={busy}
                onChange={() => toggleEditTarget(file)} />
              Edit {file}
            </label>)}
          </fieldset>}
        </div>
        <section className="task-routing" aria-label="Task routing and budget">
          <label>Model routing<select value={route} disabled={busy || pending} onChange={e => {
            routeTouched.current = true;
            setRoute(e.target.value as Route);
            setAllowCloudFiles(false);
          }}>
            {Object.entries(ROUTES).map(([value, option]) => <option key={value} value={value}>{option.label}</option>)}
          </select></label>
          <p className="task-route-note"><ShieldCheck size={16} aria-hidden="true" />{ROUTES[route].data}</p>
          {route === "demo" && !!files.length && <p className="small-copy">Remove selected files or choose a model route.</p>}
          {usesPaid && <label>USD cap<input type="number" min="0.000001" step="0.000001" required value={cap}
            disabled={busy || pending} onChange={e => { routeTouched.current = true; setCap(e.target.value); }} /></label>}
          {cloudFiles && <label className="task-check">
            <input type="checkbox" checked={allowCloudFiles} disabled={busy || pending}
              onChange={e => setAllowCloudFiles(e.target.checked)} />
            Allow selected file content to be sent to a cloud model for this run
          </label>}
          {!files.length && route !== "demo" && <details className="task-attempt-options">
            <summary>Retry options</summary>
            <label className="task-check"><input type="checkbox" checked={adaptive} disabled={busy || pending}
              onChange={e => setAdaptive(e.target.checked)} />Allow a second attempt when checks flag an issue</label>
          </details>}
          <button type="submit" className="button primary" disabled={!canSubmit}>
            <Send size={15} aria-hidden="true" />{busy ? "Working…" : "Run task"}
          </button>
        </section>
      </form>
    </section>
  </div>;
}
