"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  Check,
  CheckCircle2,
  ChevronRight,
  Copy,
  Cpu,
  FileCheck2,
  FolderSearch,
  HardDrive,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
  Wrench,
} from "lucide-react";
import { api } from "../lib/api";

type ProposedAction = {
  action_id: string;
  kind: "system_status" | "list_files" | "read_file" | "search_workspace" | "write_file";
  target: string;
  reason: string;
  risk_level: "read_only" | "write_workspace";
};

type CompanionModel = {
  id: string;
  provider: string;
  name: string;
  tier: string;
  local: boolean;
  free_eligible: boolean;
  input_micro_usd_per_1k: number;
  output_micro_usd_per_1k: number;
};

type CompanionStatus = {
  workspace_root: string;
  models: {
    live_count: number;
    local_count: number;
    free_cloud_count: number;
    attested_free_pool: boolean;
    models: CompanionModel[];
  };
  local_llms: {
    runtimes: Array<{ kind: string; name: string; base_url: string; status: string; models: unknown[] }>;
  };
};

type PCReceipt = ProposedAction & {
  status: string;
  summary: string;
  preview: string;
};

type StepResult = {
  key: string;
  title: string;
  tier: string;
  model: string;
  state: string;
  verification: string;
  attempt: number;
  rescued_from: string | null;
  output: string;
};

type CompanionRun = {
  request_id: string | null;
  status: string;
  proposed_actions: ProposedAction[];
  models: CompanionStatus["models"];
  pc_receipts: PCReceipt[];
  steps: StepResult[];
  attempts: Array<{ step: string; attempt: number; model: string; state: string; verification: string; finish_reason?: string }>;
  failover_count: number;
  models_used: string[];
  answer: string | null;
  stop_reason: string | null;
  elapsed_ms?: number;
  budget: {
    model_calls: number;
    consumed_tokens: number | null;
    consumed_micro_usd: number | null;
    usage_status: string;
  } | null;
};

type StudioTurn = {
  id: string;
  prompt: string;
  attachedFiles: string[];
  run: CompanionRun;
};

type WorkspaceEntry = {
  name: string;
  path: string;
  kind: "dir" | "file";
  size: number | null;
};

type WorkspaceListing = {
  dir: string;
  parent: string | null;
  workspace_name: string;
  entries: WorkspaceEntry[];
  artifacts: WorkspaceEntry[];
};

const COMPANION_STARTERS = [
  {
    label: "Inspect PC & summarize project",
    prompt: "Check my local PC status and list workspace files, then summarize our project and save a summary to workspace-output/project-summary.md",
    failover: false,
  },
  {
    label: "Read README & draft task plan",
    prompt: "Read README.md and docs/TASKS.md, then write a step-by-step daily execution plan.",
    failover: false,
  },
  {
    label: "Demo multi-model failover",
    prompt: "Solve a 3-part pricing & discount task and demonstrate automatic model failover if the first model fails.",
    failover: true,
  },
  {
    label: "Recommend $0 local model setup",
    prompt: "Check my local PC status and running local LLMs, then recommend which models to use for coding, math, and daily chat.",
    failover: false,
  },
];

const KIND_LABELS: Record<ProposedAction["kind"], string> = {
  system_status: "System & Local LLM status",
  list_files: "List workspace files",
  read_file: "Read workspace file",
  search_workspace: "Search workspace text",
  write_file: "Save file to workspace-output/",
};

export default function LocalCompanion({ onBusyChange }: { onBusyChange?: (busy: boolean) => void } = {}) {
  const [statusData, setStatusData] = useState<CompanionStatus | null>(null);
  const [listing, setListing] = useState<WorkspaceListing | null>(null);
  const [previewFile, setPreviewFile] = useState<{ path: string; size: number; content: string } | null>(null);
  const [attachedFiles, setAttachedFiles] = useState<string[]>([]);
  const [prompt, setPrompt] = useState(COMPANION_STARTERS[0].prompt);
  const [mode, setMode] = useState<"mock" | "live">("mock");
  const [permissionMode, setPermissionMode] = useState<"ask" | "auto_read">("ask");
  const [simulateFailover, setSimulateFailover] = useState(false);
  const [historyTurns, setHistoryTurns] = useState<StudioTurn[]>([]);
  const [pendingProposal, setPendingProposal] = useState<CompanionRun | null>(null);
  const [pendingPromptSnapshot, setPendingPromptSnapshot] = useState("");
  const [pendingAttachedSnapshot, setPendingAttachedSnapshot] = useState<string[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [result, setResult] = useState<CompanionRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [connectingLocal, setConnectingLocal] = useState(false);
  const [copiedKey, setCopiedKey] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    onBusyChange?.(busy);
  }, [busy, onBusyChange]);

  async function loadStatus() {
    try {
      setStatusData(await api<CompanionStatus>("/v1/companion/status"));
    } catch {
      /* optional on initial mount */
    }
  }

  async function loadFiles(dir = ".") {
    try {
      const data = await api<WorkspaceListing>(`/v1/companion/files?dir=${encodeURIComponent(dir)}`);
      setListing(data);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function openPreview(path: string) {
    setError("");
    try {
      setPreviewFile(await api<{ path: string; size: number; content: string }>(`/v1/companion/file?path=${encodeURIComponent(path)}`));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  useEffect(() => {
    void loadStatus();
    void loadFiles(".");
  }, []);

  async function connectLocalOllama() {
    setConnectingLocal(true);
    setError("");
    try {
      const disc = await api<{ runtimes: Array<{ kind: string; name: string; base_url: string; status: string; models: unknown[] }> }>("/v1/local-llms/discover");
      const active = disc.runtimes.find(r => r.status === "running" && r.models.length > 0);
      if (!active) {
        setError("No running Ollama (127.0.0.1:11434) or LM Studio (127.0.0.1:1234) server found locally.");
        return;
      }
      await api("/v1/providers", { name: active.name, kind: active.kind, base_url: active.base_url, api_key: "local-llm-no-key", models: active.models });
      await loadStatus();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setConnectingLocal(false);
    }
  }

  function buildHistoryPayload() {
    const items: Array<{ role: "user" | "assistant"; content: string }> = [];
    for (const turn of historyTurns.slice(-3)) {
      items.push({ role: "user", content: turn.prompt.slice(0, 3900) });
      if (turn.run.answer) {
        items.push({ role: "assistant", content: turn.run.answer.slice(0, 3900) });
      }
    }
    return items;
  }

  function recordCompletedRun(turnPrompt: string, turnFiles: string[], res: CompanionRun) {
    setResult(res);
    setPendingProposal(null);
    if (res.status === "completed") {
      setHistoryTurns(prev => [...prev, { id: res.request_id || `${Date.now()}`, prompt: turnPrompt, attachedFiles: turnFiles, run: res }]);
      setPrompt("");
    }
    void loadStatus();
    void loadFiles(listing?.dir || ".");
  }

  async function askForPermission() {
    const trimmed = prompt.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError("");
    setCopiedKey("");
    const currentFiles = [...attachedFiles];
    try {
      const res = await api<CompanionRun>("/v1/companion/run", {
        prompt: trimmed,
        execution_mode: mode,
        decision_submitted: false,
        attached_files: currentFiles,
        history: buildHistoryPayload(),
        auto_approve_read_only: permissionMode === "auto_read",
        simulate_first_model_failover: mode === "mock" ? simulateFailover : false,
        max_cost_usd: "0",
      });
      if (res.status === "awaiting_pc_approval") {
        setPendingProposal(res);
        setPendingPromptSnapshot(trimmed);
        setPendingAttachedSnapshot(currentFiles);
        setSelectedIds(res.proposed_actions.map(a => a.action_id));
      } else {
        recordCompletedRun(trimmed, currentFiles, res);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function executeWithApproval(idsToApprove: string[]) {
    if (!pendingProposal || busy) return;
    setBusy(true);
    setError("");
    const activePrompt = pendingPromptSnapshot || prompt.trim();
    try {
      const res = await api<CompanionRun>("/v1/companion/run", {
        prompt: activePrompt,
        execution_mode: mode,
        decision_submitted: true,
        approved_action_ids: idsToApprove,
        proposed_actions: pendingProposal.proposed_actions,
        attached_files: pendingAttachedSnapshot,
        history: buildHistoryPayload(),
        simulate_first_model_failover: mode === "mock" ? simulateFailover : false,
        max_cost_usd: "0",
      });
      recordCompletedRun(activePrompt, pendingAttachedSnapshot, res);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function copyText(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(prev => (prev === key ? "" : prev)), 1500);
    } catch {
      /* clipboard optional */
    }
  }

  function attachPath(path: string) {
    setAttachedFiles(prev => (prev.includes(path) || prev.length >= 6 ? prev : [...prev, path]));
  }

  function resetSession() {
    setHistoryTurns([]);
    setResult(null);
    setPendingProposal(null);
    setAttachedFiles([]);
    setPrompt("");
    setError("");
  }

  const detectedLocalRunning = statusData?.local_llms.runtimes.some(r => r.status === "running" && r.models.length > 0);
  const connectedModels = statusData?.models.models || [];
  const hasLocalConnected = (statusData?.models.local_count || 0) > 0;
  const totalTokens = historyTurns.reduce((sum, t) => sum + (t.run.budget?.consumed_tokens || 0), 0);

  return (
    <div className="cw lc-wrap">
      {error && <div className="notice error" role="alert">{error}</div>}

      <section className="card padded lc-models-card">
        <div className="cw-composer-head">
          <div>
            <h2>Your Active Models — Local $0 &amp; Cloud</h2>
            <p className="small-copy">
              Antigravity-style workspace agent: runs $0 local LLMs first, fails over across cloud backups on errors, and tracks {historyTurns.length} turn(s) · {totalTokens} tokens · $0.00 paid.
            </p>
          </div>
          <div className="button-row" style={{ margin: 0, flexWrap: "wrap" }}>
            {!hasLocalConnected && (
              <button type="button" className="button secondary small" disabled={connectingLocal} onClick={() => void connectLocalOllama()}>
                {connectingLocal ? "Connecting…" : detectedLocalRunning ? "Connect Local Ollama ($0)" : "Detect Local Ollama ($0)"}
              </button>
            )}
            {historyTurns.length > 0 && (
              <button type="button" className="button secondary small" disabled={busy} onClick={resetSession}>
                <RotateCcw size={12} /> New session
              </button>
            )}
            <Link href="/providers" className="text-link small-copy">Connections</Link>
          </div>
        </div>
        <div className="lc-model-chips">
          {connectedModels.length > 0 ? connectedModels.slice(0, 8).map(m => (
            <span key={m.id} className={`badge ${m.local ? "success" : ""}`}>
              <Cpu size={12} aria-hidden="true" />
              {m.name} · {m.tier} · {m.local ? "Local $0" : m.free_eligible ? "Free quota" : "Cloud"}
            </span>
          )) : (
            <span className="small-copy">No live models connected yet — try Demo mode below or click Connect Local Ollama ($0).</span>
          )}
        </div>
      </section>

      <div className="ag-studio spaced">
        <div className="ag-main">
          {historyTurns.length > 1 && (
            <section className="card padded" aria-label="Earlier agent turns">
              <div className="cw-composer-head">
                <h3>Session History</h3>
                <span className="badge">{historyTurns.length} turns</span>
              </div>
              <div className="ag-thread">
                {historyTurns.slice(0, -1).map(turn => (
                  <article key={turn.id} className="ag-turn-card">
                    <div className="small-copy"><strong>You:</strong> {turn.prompt}</div>
                    {turn.attachedFiles.length > 0 && (
                      <div className="ag-attached-pills">
                        {turn.attachedFiles.map(f => <span key={f} className="badge mono">@{f}</span>)}
                      </div>
                    )}
                    {turn.run.answer && <pre className="workflow-output" style={{ marginTop: 8 }}>{turn.run.answer}</pre>}
                    <div className="small-copy" style={{ marginTop: 6 }}>
                      {turn.run.models_used.join(" + ")} · {turn.run.failover_count} failover(s) · {turn.run.budget?.consumed_tokens ?? 0} tokens
                    </div>
                  </article>
                ))}
              </div>
            </section>
          )}

          {pendingProposal && (
            <section className="card padded lc-permission-card" aria-label="Local PC Access Request">
              <div className="cw-composer-head">
                <div>
                  <h2><ShieldAlert size={17} aria-hidden="true" style={{ verticalAlign: "text-bottom", marginRight: 6 }} />Local PC Access Request</h2>
                  <p className="small-copy">Choose which local PC checks or file actions the Companion is allowed to run for this task. Unchecked items will be skipped.</p>
                </div>
                <span className="badge">Permission gate</span>
              </div>

              <div className="lc-action-list">
                {pendingProposal.proposed_actions.map(act => {
                  const checked = selectedIds.includes(act.action_id);
                  return (
                    <label key={act.action_id} className={`lc-action-row ${checked ? "selected" : ""}`}>
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={busy}
                        onChange={e => setSelectedIds(prev => e.target.checked ? [...prev, act.action_id] : prev.filter(id => id !== act.action_id))}
                      />
                      <div className="lc-action-info">
                        <div className="lc-action-title">
                          <strong>{KIND_LABELS[act.kind]}</strong>
                          <span className="mono badge">{act.target}</span>
                          <span className={`badge ${act.risk_level === "write_workspace" ? "" : "success"}`}>
                            {act.risk_level === "write_workspace" ? "Write output" : "Read-only"}
                          </span>
                        </div>
                        <p className="small-copy">{act.reason}</p>
                      </div>
                    </label>
                  );
                })}
              </div>

              <div className="button-row" style={{ marginTop: 14, flexWrap: "wrap" }}>
                <button type="button" className="button primary" disabled={busy} onClick={() => void executeWithApproval(selectedIds)}>
                  <ShieldCheck size={15} /> Approve Selected &amp; Run Companion
                </button>
                <button
                  type="button"
                  className="button secondary"
                  disabled={busy}
                  onClick={() => void executeWithApproval(pendingProposal.proposed_actions.filter(a => a.risk_level === "read_only").map(a => a.action_id))}
                >
                  <FolderSearch size={14} /> Approve Read-Only Only
                </button>
                <button type="button" className="button secondary" disabled={busy} onClick={() => void executeWithApproval([])}>
                  Skip PC Access &amp; Run Models Only
                </button>
              </div>
            </section>
          )}

          {result && (
            <section className="card padded cw-result" aria-label="Companion execution result">
              <div className="cw-result-head">
                <div>
                  <h2>{result.status === "completed" ? "Task Completed & Verified" : "Companion Stopped Safely"}</h2>
                  <p className="small-copy">
                    {result.steps.length} verified step(s) · {result.models_used.join(" + ") || "no models"} ·{" "}
                    {result.failover_count > 0 ? `${result.failover_count} automatic failover rescue` : "0 failovers"} ·{" "}
                    {result.budget?.consumed_tokens ?? "unknown"} tokens
                  </p>
                </div>
                <div className="button-row">
                  <span className={`badge ${result.status === "completed" ? "success" : ""}`}>{result.status}</span>
                  <button type="button" className="button secondary small" onClick={() => { setResult(null); setPendingProposal(null); }}>
                    <RotateCcw size={13} /> Clear
                  </button>
                </div>
              </div>

              {result.answer && (
                <div className="cw-answer" style={{ marginTop: 14 }}>
                  <div className="chat-answer-head">
                    <h3>Final Verified Answer</h3>
                    <button type="button" className="copy-btn" onClick={() => void copyText("latest", result.answer || "")}>
                      {copiedKey === "latest" ? <><Check size={12} />Copied</> : <><Copy size={12} />Copy answer</>}
                    </button>
                  </div>
                  <pre className="workflow-output">{result.answer}</pre>
                </div>
              )}

              {result.stop_reason && result.status !== "completed" && (
                <p className="notice error" role="alert">Stopped safely: {result.stop_reason}</p>
              )}

              {result.steps.length > 0 && (
                <>
                  <h3 className="subheading">Multi-Model Subtask &amp; Output Tracker</h3>
                  <ol className="cw-steps">
                    {result.steps.map(s => (
                      <li key={s.key} className={`cw-step cw-step-${s.state === "accepted" ? "completed" : "halted"}`}>
                        <span className="cw-step-icon"><CheckCircle2 size={16} aria-hidden="true" /></span>
                        <div className="cw-step-body">
                          <div className="cw-step-title">
                            <strong>{s.title}</strong>
                            <div className="button-row" style={{ gap: 6, margin: 0 }}>
                              {s.rescued_from && (
                                <span className="badge"><Wrench size={11} aria-hidden="true" />Failover Rescue (from {s.rescued_from})</span>
                              )}
                              <span className="cw-chip cw-chip-completed">{s.model} · {s.verification}</span>
                            </div>
                          </div>
                          <details>
                            <summary>Preserved step output (attempt {s.attempt})</summary>
                            <pre className="workflow-output">{s.output}</pre>
                          </details>
                        </div>
                      </li>
                    ))}
                  </ol>
                </>
              )}

              {result.pc_receipts.length > 0 && (
                <>
                  <h3 className="subheading" style={{ marginTop: 18 }}>
                    <HardDrive size={14} aria-hidden="true" style={{ verticalAlign: "text-bottom", marginRight: 6 }} />
                    Local PC Action Receipts
                  </h3>
                  <div className="lc-receipts">
                    {result.pc_receipts.map(rc => (
                      <div key={rc.action_id} className="lc-receipt-item">
                        <div className="lc-action-title">
                          <strong>{KIND_LABELS[rc.kind]}</strong>
                          <span className="mono badge">{rc.target}</span>
                          <span className={`badge ${rc.status === "executed" ? "success" : ""}`}>{rc.status}</span>
                        </div>
                        <p className="small-copy">{rc.summary}</p>
                        {rc.preview && (
                          <details>
                            <summary>View output preview</summary>
                            <pre className="workflow-output">{rc.preview}</pre>
                          </details>
                        )}
                      </div>
                    ))}
                  </div>
                </>
              )}
            </section>
          )}

          <section className="card padded cw-composer">
            <div className="cw-composer-head">
              <div>
                <h2>Local PC Companion</h2>
                <p className="small-copy">
                  Ask in plain language, attach workspace files from the right panel, and collaborate across turns. Reads safe workspace files only and writes inside <code>workspace-output/</code>.
                </p>
              </div>
              <span className="badge">$0 paid cap</span>
            </div>

            <div className="quick-starters cw-templates" role="group" aria-label="Companion task starters">
              {COMPANION_STARTERS.map(s => (
                <button
                  type="button"
                  key={s.label}
                  className={`starter-chip ${prompt === s.prompt ? "active" : ""}`}
                  disabled={busy}
                  onClick={() => {
                    setPrompt(s.prompt);
                    setSimulateFailover(s.failover);
                    if (s.failover) setMode("mock");
                    setPendingProposal(null);
                  }}
                >
                  <Sparkles size={13} />{s.label}
                </button>
              ))}
            </div>

            {attachedFiles.length > 0 && (
              <div className="ag-attached-pills" aria-label="Attached workspace files">
                <span className="small-copy">Attached context:</span>
                {attachedFiles.map(path => (
                  <button
                    type="button"
                    key={path}
                    className="badge mono"
                    title="Remove file attachment"
                    onClick={() => setAttachedFiles(prev => prev.filter(p => p !== path))}
                  >
                    @{path} ×
                  </button>
                ))}
              </div>
            )}

            <label className="cw-prompt">
              Companion task
              <textarea
                rows={4}
                maxLength={8000}
                value={prompt}
                disabled={busy}
                placeholder="Ask your agent to inspect code, summarize docs, run multi-step reasoning, or draft artifacts… (Enter or ⌘/Ctrl+Enter to run, Shift+Enter for newline)"
                onChange={e => { setPrompt(e.target.value); setPendingProposal(null); }}
                onKeyDown={e => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && prompt.trim() && !busy) {
                    e.preventDefault();
                    void askForPermission();
                  }
                }}
              />
            </label>

            <div className="form-grid" style={{ marginTop: 10 }}>
              <label>
                Execution mode
                <select value={mode} disabled={busy} onChange={e => { setMode(e.target.value as "mock" | "live"); setPendingProposal(null); }}>
                  <option value="mock">Demo · simulated models ($0)</option>
                  <option value="live">Connected Local &amp; Free Cloud ($0 cap)</option>
                </select>
              </label>
              <label>
                Permission mode
                <select value={permissionMode} disabled={busy} onChange={e => setPermissionMode(e.target.value as "ask" | "auto_read")}>
                  <option value="ask">Ask before PC access (recommended)</option>
                  <option value="auto_read">Auto-approve read-only (ask before file writes)</option>
                </select>
              </label>
            </div>

            <div className="cw-run-row">
              {mode === "mock" ? (
                <label className="check-label">
                  <input type="checkbox" checked={simulateFailover} disabled={busy} onChange={e => setSimulateFailover(e.target.checked)} />
                  Simulate 1st model failure to test automatic multi-model rescue
                </label>
              ) : (
                <span className="small-copy">
                  Runs on {statusData?.models.local_count || 0} local Ollama model(s) + {statusData?.models.free_cloud_count || 0} free-quota cloud model(s).
                </span>
              )}
              <button type="button" className="button primary" disabled={busy || !prompt.trim()} onClick={() => void askForPermission()}>
                {busy ? <Loader2 size={15} className="cw-spin" /> : <Play size={15} />}
                {busy ? "Preparing…" : "Review PC Access & Start"}
              </button>
            </div>
          </section>
        </div>

        <aside className="ag-sidebar" aria-label="Workspace File Explorer">
          <section className="card padded">
            <div className="cw-composer-head">
              <div>
                <h3><Terminal size={14} aria-hidden="true" style={{ verticalAlign: "text-bottom", marginRight: 6 }} />Workspace Explorer</h3>
                <p className="small-copy mono">{listing?.workspace_name || "OpenFlow"} / {listing?.dir || "."}</p>
              </div>
              <div className="button-row" style={{ margin: 0, gap: 6 }}>
                {listing?.parent && (
                  <button type="button" className="button secondary small" onClick={() => void loadFiles(listing.parent || ".")}>Up</button>
                )}
                <button type="button" className="button secondary small" aria-label="Refresh files" onClick={() => void loadFiles(listing?.dir || ".")}>
                  <RefreshCw size={12} />
                </button>
              </div>
            </div>

            <div className="ag-file-list">
              {listing?.entries.map(entry => (
                <div key={entry.path} className="ag-file-row">
                  {entry.kind === "dir" ? (
                    <button type="button" className="ag-file-link" onClick={() => void loadFiles(entry.path)}>
                      <ChevronRight size={13} /> <span className="mono">{entry.name}/</span>
                    </button>
                  ) : (
                    <>
                      <button type="button" className="ag-file-link mono" onClick={() => void openPreview(entry.path)}>
                        {entry.name}
                      </button>
                      <button
                        type="button"
                        className="button secondary small"
                        onClick={() => attachPath(entry.path)}
                        disabled={attachedFiles.includes(entry.path)}
                      >
                        <Plus size={11} /> {attachedFiles.includes(entry.path) ? "Attached" : "Attach"}
                      </button>
                    </>
                  )}
                </div>
              ))}
            </div>

            {listing && listing.artifacts.length > 0 && (
              <div style={{ marginTop: 16 }}>
                <h4 className="subheading"><FileCheck2 size={13} aria-hidden="true" style={{ verticalAlign: "text-bottom", marginRight: 5 }} />Generated Outputs</h4>
                <div className="ag-file-list">
                  {listing.artifacts.map(art => (
                    <div key={art.path} className="ag-file-row">
                      <button type="button" className="ag-file-link mono" onClick={() => void openPreview(art.path)}>
                        {art.name}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {previewFile && (
              <div className="ag-preview">
                <div className="chat-answer-head">
                  <strong className="mono small-copy">{previewFile.path}</strong>
                  <div className="button-row" style={{ margin: 0, gap: 6 }}>
                    <button type="button" className="copy-btn" onClick={() => attachPath(previewFile.path)}>+ Attach</button>
                    <button type="button" className="copy-btn" onClick={() => setPreviewFile(null)}>Close</button>
                  </div>
                </div>
                <pre className="workflow-output" style={{ maxHeight: 260, overflow: "auto", marginTop: 8 }}>{previewFile.content}</pre>
              </div>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
