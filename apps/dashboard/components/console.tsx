"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowRight, ArrowUpRight, Beaker, Box, Check, ChevronRight, CircleDot, Clapperboard, Copy,
  FileCheck2, FlaskConical, GitBranch, LayoutDashboard, List,
  FolderOpen, Menu, MessageSquare, Moon, Network, Play, RefreshCw, Settings2, ShieldCheck, SlidersHorizontal,
  Sparkles, Square, Sun, Terminal, Workflow, Zap,
} from "lucide-react";
import { api, type Provider, costLabel, isTerminal, Model, Plan, Policy, PolicyConfig, RequestRecord, Result, shortId, TraceEvent, usd } from "../lib/api";
import ProviderConnections from "./providers";
import ProviderGraph from "./provider-graph";
import PairedGain from "./paired-gain";
import Chat from "./chat";
import CompoundWorkflow from "./compound-workflow";
import Videos from "./videos";
import LocalCompanion from "./local-companion";
import Setup, { SETUP_KEY } from "./setup";
import { LimitSettings } from "./allowance-meter";
import TaskWorkspace, { type TaskSummary } from "./task-workspace";

const navigation = [
  { path: "", label: "Home", icon: LayoutDashboard },
  { path: "chat", label: "Chat", icon: MessageSquare },
  { path: "playground", label: "Tasks", icon: Play },
  { path: "videos", label: "Videos", icon: Clapperboard },
  { path: "agent", label: "Agent", icon: Terminal },
  { path: "requests", label: "Results", icon: List },
  { path: "providers", label: "Connections", icon: Network },
];
const advancedNavigation = [
  { path: "workflow", label: "Compound workflow", icon: Workflow },
  { path: "models", label: "Models", icon: Box },
  { path: "provider-graph", label: "Connection map", icon: Network },
  { path: "policies", label: "Routing rules", icon: GitBranch },
  { path: "budget-lab", label: "Budget Lab", icon: SlidersHorizontal },
  { path: "paired-gain", label: "Rescue & Harm", icon: GitBranch },
  { path: "experiments", label: "Experiments", icon: FlaskConical },
  { path: "evidence", label: "Paper evidence", icon: FileCheck2 },
];
const titles: Record<string, [string, string]> = {
  "": ["Home", "A simple place to work with your models."],
  setup: ["Quick setup", "Connect a model and set a limit. It takes about two minutes."],
  agent: ["Agent", "Explore a local project and review every change before it is made."],
  workflow: ["Compound workflow", "Split one complex task into parallel steps within a shared budget."],
  chat: ["Chat", ""],
  playground: ["Tasks", "Pick up previous work, use workspace files, or review an edit."],
  videos: ["Videos", "Turn a topic into a finished video with your own files."],
  requests: ["Results", "Your saved answers, model choices, and usage."],
  "provider-graph": ["API Connection Graph", "Visualize connected providers, their models, and routing configuration."],
  providers: ["Connections", "The models OpenFlow can use."],
  models: ["Model Catalog", "Capabilities and frozen prices in the active model pool."],
  policies: ["Routing Policies", "Version the rules that decide when to spend more compute."],
  "budget-lab": ["Budget Lab", "Run the same task under three explicit resource envelopes."],
  "paired-gain": ["Rescue & Harm", "Test when another model helps, harms, or should be skipped."],
  experiments: ["Experiments", "Compare policies through the same accounting harness."],
  evidence: ["Paper Evidence", "Connect research claims to reproducible observations."],
  traces: ["Trace Viewer", "The persisted event sequence is the authoritative execution timeline."],
  settings: ["Settings", "Setup, spending limit, and how your data is handled."],
};

function useRemote<T>(path: string, interval = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const refresh = useCallback(async () => {
    try { setData(await api<T>(path)); setError(""); }
    catch (error) { setError((error as Error).message); }
    finally { setLoading(false); }
  }, [path]);
  useEffect(() => { setLoading(true); void refresh();
    if (interval) { const timer = setInterval(() => void refresh(), interval); return () => clearInterval(timer); }
  }, [refresh, interval]);
  return { data, error, loading, refresh };
}

function Notice({ error }: { error: string }) { return error ? <div className="notice error" role="alert">{error}</div> : null; }
function Badge({ children, tone = "" }: { children: React.ReactNode; tone?: string }) { return <span className={`badge ${tone}`}>{children}</span>; }
function Status({ status }: { status: string }) {
  return <Badge tone={status === "completed" ? "success" : ["failed", "provider_failed"].includes(status) ? "danger" : ["queued", "executing", "planning"].includes(status) ? "purple" : "warning"}><CircleDot size={10} />{status.replaceAll("_", " ")}</Badge>;
}
function Empty({ title, description, action }: { title: string; description: string; action?: React.ReactNode }) {
  return <div className="empty"><div className="empty-icon"><Beaker size={27} /></div><h3>{title}</h3><p>{description}</p>{action}</div>;
}
function Json({ value }: { value: unknown }) { return <pre className="json">{JSON.stringify(value, null, 2)}</pre>; }
function Export({ value, name }: { value: unknown; name: string }) {
  return <button className="button secondary small" onClick={() => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = name; link.click(); URL.revokeObjectURL(url);
  }}><ArrowUpRight size={14} /> Export JSON</button>;
}

export default function Console({ route }: { route: string[] }) {
  const page = route[0] || "";
  const taskId = /^task-[a-f0-9]{31}$/.test(route[1] ?? "") ? route[1] : undefined;
  const [mobileOpen, setMobileOpen] = useState(false);
  const [light, setLight] = useState(false);
  useEffect(() => {
    try { setLight(localStorage.getItem("openflow-theme") === "light"); } catch { /* Use dark coding theme by default. */ }
  }, []);
  function toggleTheme() {
    const next = !light; setLight(next);
    try { localStorage.setItem("openflow-theme", next ? "light" : "dark"); } catch { /* Theme still works for this visit. */ }
  }
  const advancedPage = advancedNavigation.some(item => item.path === page);
  function navigationLink(item: typeof navigation[number]) {
    return <Link key={item.path} href={`/${item.path}`} aria-current={page === item.path ? "page" : undefined} onClick={() => setMobileOpen(false)} className={`nav-item ${page === item.path ? "active" : ""}`}><item.icon size={18} /><span>{item.label}</span>{page === item.path && <span className="active-dot" />}</Link>;
  }
  const health = useRemote<{ status: string }>("/health/ready", 10000);
  const [title, subtitle] = titles[page] || ["Page not found", "Choose a workspace page from the sidebar."];
  return <div className={`console page-${page || "home"} ${light ? "light" : ""}`}><a className="skip-link" href="#main-content">Skip to content</a>
    <aside className={`sidebar ${mobileOpen ? "open" : ""}`}>
      <Link href="/" className="brand"><span className="brand-mark"><Workflow size={23} /></span><span>OpenFlow</span></Link>
      <nav aria-label="Main navigation">
        <div className="nav-group">{navigation.map(navigationLink)}</div>
        <details className="research-navigation" open={advancedPage || undefined}><summary><FlaskConical size={17} />Advanced<ChevronRight size={14} /></summary><div className="nav-group">{advancedNavigation.map(navigationLink)}</div></details>
        <div className="nav-group">{navigationLink({ path: "settings", label: "Settings", icon: Settings2 })}</div>
      </nav>
      <div className="sidebar-bottom"><div className="local-status"><span className={`dot ${health.error ? "offline" : ""}`} /><span>{health.error ? "OpenFlow is not responding" : health.loading ? "Connecting…" : "Running on this computer"}</span></div></div>
    </aside>
    {mobileOpen && <button className="scrim" aria-label="Close navigation" onClick={() => setMobileOpen(false)} />}
    <div className="main-shell">
      <header className="topbar"><div className="breadcrumb"><button className="icon-button mobile-only" aria-label="Open navigation" onClick={() => setMobileOpen(true)}><Menu size={20} /></button><span>Workspace</span><ChevronRight size={13} /><strong>{title}</strong></div><div className="topbar-right"><button className="icon-button" aria-label={light ? "Use dark theme" : "Use light theme"} onClick={toggleTheme}>{light ? <Moon size={17} /> : <Sun size={17} />}</button></div></header>
      <main id="main-content">{page !== "" && <div className="page-heading"><div><h1>{route.length > 1 && page === "requests" ? "Request Inspector" : title}</h1>{subtitle && <p>{subtitle}</p>}</div></div>}
        <Notice error={health.error} />
        {page === "" ? <Overview /> : page === "setup" ? <Setup /> : page === "agent" ? <LocalCompanion /> : page === "videos" ? <Videos id={route[1]} /> : page === "workflow" ? <CompoundWorkflow /> : page === "playground" ? route[1] === "advanced" ? <Playground /> : <TaskWorkspace key={route[1] ?? "new"} initialTaskId={taskId} demo={route[1] === "demo"} /> : page === "requests" ? route[1] ? <Inspector id={route[1]} /> : <Requests /> : page === "traces" && route[1] ? <Inspector id={route[1]} traceOnly /> : page === "provider-graph" ? <ProviderGraph /> : page === "models" ? <Models /> : page === "providers" ? <Providers /> : page === "policies" ? <Policies /> : page === "budget-lab" ? <BudgetLab /> : page === "chat" ? <Chat /> : page === "paired-gain" ? <PairedGain /> : page === "experiments" ? route[1] ? <ExperimentResults id={route[1]} /> : <Experiments /> : page === "evidence" ? <Evidence /> : page === "settings" ? <Settings /> : <Empty title="Page not found" description="Use the sidebar to return to your workspace." />}
        <footer><span>AI answers can be wrong. Check important results.</span></footer>
      </main>
    </div>
  </div>;
}

type CostBucket = "provider_reported" | "price_estimated";
type OverviewData = { live_usage: {
  request_count: Record<CostBucket | "unresolved", number>;
  cost_micro_usd: Record<CostBucket, number>;
} };

type AllowanceSummary = { month: { cap_micro_usd: number; spent_micro_usd: number; remaining_micro_usd: number } | null };

function Overview() {
  const router = useRouter();
  const overview = useRemote<OverviewData>("/v1/overview");
  const saved = useRemote<{ conversations: TaskSummary[] }>("/v1/conversations?kind=task");
  const connections = useRemote<{ providers: Provider[] }>("/v1/providers");
  const allowance = useRemote<AllowanceSummary>("/v1/allowance");
  const usage = overview.data?.live_usage;
  const tasks = saved.data?.conversations.filter(task => task.turn_count > 0).slice(0, 5) ?? [];
  const live = connections.data?.providers.filter(p => !p.synthetic && p.enabled) ?? [];
  const localModels = live.filter(p => p.local).reduce((n, p) => n + p.models.length, 0);
  const cloudNames = live.filter(p => !p.local).map(p => p.name);
  const month = allowance.data?.month;
  // First run only: no saved connection of any kind, and setup was never finished or skipped.
  const neverConnected = connections.data?.providers.every(p => p.synthetic) ?? false;
  useEffect(() => {
    if (!neverConnected) return;
    try { if (!localStorage.getItem(SETUP_KEY)) router.replace("/setup"); } catch { /* The setup card below still links there. */ }
  }, [neverConnected, router]);
  return <>
    <section className="home-hero">
      <h1>What do you want to do?</h1>
      <div className="workspace-shortcuts">
        <Link href="/chat"><MessageSquare size={19} aria-hidden="true" /><div><strong>Chat</strong><p>Ask a question or keep a conversation going.</p></div><ArrowRight size={17} aria-hidden="true" /></Link>
        <Link href="/playground" aria-label="Run a task"><Play size={19} aria-hidden="true" /><div><strong>Run a task</strong><p>Work with your files and review each edit.</p></div><ArrowRight size={17} aria-hidden="true" /></Link>
        <Link href="/videos"><Clapperboard size={19} aria-hidden="true" /><div><strong>Make a video</strong><p>From a topic, a script and your files.</p></div><ArrowRight size={17} aria-hidden="true" /></Link>
        <Link href="/agent"><Terminal size={19} aria-hidden="true" /><div><strong>Use the agent</strong><p>Explore a project on this computer.</p></div><ArrowRight size={17} aria-hidden="true" /></Link>
      </div>
      <Link className="text-link" href="/playground/demo">Try a demo</Link>
    </section>
    <Notice error={connections.error} />
    {connections.data && (live.length ? <section className="setup-status" aria-label="Setup status">
      <div><span>Local models</span><strong>{localModels || "None"}</strong></div>
      <div><span>Cloud</span><strong>{cloudNames.join(", ") || "None"}</strong></div>
      <div><span>Monthly limit</span><strong>{month ? `${usd(month.remaining_micro_usd, 2)} left of ${usd(month.cap_micro_usd, 2)}` : "Not set"}</strong></div>
      <Link href="/setup" className="text-link">Change setup <ArrowRight size={14} /></Link>
    </section> : <section className="setup-status setup-needed" aria-label="Setup status">
      <div><strong>Connect a model to get started</strong><span>Quick setup finds local models or adds a cloud provider.</span></div>
      <Link href="/setup" className="button primary">Start quick setup <ArrowRight size={15} /></Link>
    </section>)}
    <div className="workspace-panels">
      <section className="card" aria-labelledby="saved-task-heading">
        <div className="card-heading"><h2 id="saved-task-heading">Saved tasks</h2></div>
        <Notice error={saved.error} />
        {saved.loading ? <p className="loading">Loading saved tasks…</p> : !saved.error && (
          tasks.length ? <ul className="workspace-task-list">{tasks.map(task => <li key={task.id}>
            <Link href={`/playground/${task.id}`}><FolderOpen size={17} aria-hidden="true" />
              <span>{task.title || "Untitled task"}</span><ArrowRight size={15} aria-hidden="true" />
            </Link>
          </li>)}</ul> : <p className="loading">Tasks appear here after your first run.</p>
        )}
      </section>
      <section className="card" aria-labelledby="live-usage-heading">
        <div className="card-heading"><div><h2 id="live-usage-heading">Spending</h2>
          <p>Latest 1,000 requests, without demos.</p></div>
          <Link href="/requests" className="text-link">Results <ArrowRight size={14} /></Link></div>
        <Notice error={overview.error} />
        {overview.loading ? <p className="loading">Loading usage…</p> : !overview.error && (usage ?
          <dl className="workspace-usage">
            <div><dt>Reported by providers</dt><dd>{usage.request_count.provider_reported ? usd(usage.cost_micro_usd.provider_reported) : "No records"}</dd></div>
            <div><dt>Estimated from your prices</dt><dd>{usage.request_count.price_estimated ? usd(usage.cost_micro_usd.price_estimated) : "No records"}</dd></div>
            <div><dt>Results with unknown cost</dt><dd>{usage.request_count.unresolved}</dd></div>
          </dl> : <p className="loading">Usage breakdown is unavailable.</p>)}
      </section>
    </div>
  </>;
}

function RequestTable({ records }: { records: RequestRecord[] }) {
  return <div className="table-wrap"><table><thead><tr><th>Request</th><th>Status</th><th>Family</th><th>Final model</th><th>Cost</th><th>Plans</th><th /></tr></thead><tbody>{records.map(record => <tr key={record.request_id}><td><Link href={`/requests/${record.request_id}`} className="mono request-id">{shortId(record.request_id)}</Link><small className="table-sub">{new Date(record.created_at).toLocaleTimeString()}</small></td><td><Status status={record.status} /></td><td>{record.result?.profile.family || "—"}</td><td><span className="mono">{record.result?.final_plan?.model_id || "—"}</span></td><td className="mono">{record.result ? costLabel(record.result) : isTerminal(record.status) ? "Result unavailable" : "Pending"}</td><td>{record.result?.plans?.length ?? (record.result?.initial_plan ? 1 : 0)}</td><td><Link aria-label={`Inspect request ${shortId(record.request_id)}`} href={`/requests/${record.request_id}`} className="icon-button"><ArrowUpRight size={15} /></Link></td></tr>)}</tbody></table></div>;
}

function Requests() {
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const remote = useRemote<{ requests: RequestRecord[] }>(`/v1/requests?limit=200${status ? `&status=${status}` : ""}`, 3000);
  const records = remote.data?.requests.filter(r => `${r.request_id} ${r.result?.profile.family || ""} ${r.result?.final_plan?.model_id || ""}`.includes(search)) || [];
  return <><div className="toolbar"><input aria-label="Search requests" placeholder="Search by ID, model, or task family…" value={search} onChange={e => setSearch(e.target.value)} /><select aria-label="Filter status" value={status} onChange={e => setStatus(e.target.value)}><option value="">All statuses</option>{["completed", "budget_exhausted", "deadline_exceeded", "cancelled", "provider_failed", "executing"].map(value => <option key={value}>{value}</option>)}</select><button className="button secondary" onClick={() => void remote.refresh()}><RefreshCw size={14} /> Refresh</button></div><Notice error={remote.error} /><section className="card"><div className="card-heading"><h2>Request history <span className="count">{records.length}</span></h2><Export value={records} name="computeflow-requests.json" /></div>{remote.loading ? <p className="loading">Loading saved executions…</p> : records.length ? <RequestTable records={records} /> : <Empty title="No matching requests" description="Run a task in Live Router or adjust your filters." />}</section></>;
}

function PlanCard({ plan, label }: { plan: Plan | null; label: string }) {
  return <div className="plan-card"><div className="plan-label">{label}</div>{plan ? <><div className="plan-model"><Box size={17} />{plan.model_id}<Badge>{plan.tier}</Badge></div><div className="plan-stats"><span>Output allowance<strong>{plan.max_output_tokens} tokens</strong></span><span>Reservation<strong>{usd(plan.reserved_micro_usd)}</strong></span></div><p className="mono small-copy">{plan.reason}</p><p className="small-copy">Priority: {plan.routing_priority.replaceAll("_", " ")} · basis: {plan.selection_basis.replaceAll("_", " ")}</p>{plan.observed_latency_ms != null && <p className="small-copy">Observed median: {plan.observed_latency_ms.toFixed(1)} ms across {plan.latency_observation_count} successful calls; historical, not a latency guarantee.</p>}</> : <p className="small-copy">No feasible model action.</p>}</div>;
}

function Timeline({ events }: { events: TraceEvent[] }) {
  const [selected, setSelected] = useState<number | null>(null);
  return <div className="timeline">{events.map(event => <div className="timeline-item" key={event.sequence}><div className={`timeline-node ${event.event_type === "replanned" ? "teal" : ""}`}>{event.event_type === "finished" ? <Check size={10} /> : event.sequence}</div><button className="timeline-content" onClick={() => setSelected(selected === event.sequence ? null : event.sequence)} aria-expanded={selected === event.sequence}><div><strong>{event.event_type.replaceAll("_", " ")}</strong><time>{new Date(event.created_at).toLocaleTimeString()}</time></div><p>{String(event.payload.reason || event.payload.stop_reason || event.payload.model_id || event.payload.signal || (event.event_type === "accepted" ? "Prompt hashed · policy and constraints saved" : "Decision recorded"))}</p>{selected === event.sequence && <Json value={event.payload} />}</button></div>)}{events.length === 0 && <p className="small-copy">Events will appear as the request executes.</p>}</div>;
}

function Inspector({ id, traceOnly = false }: { id: string; traceOnly?: boolean }) {
  const record = useRemote<RequestRecord>(`/v1/requests/${id}`, 2000);
  const trace = useRemote<{ events: TraceEvent[] }>(`/v1/traces/${id}`, 2000);
  const result = record.data?.result;
  return <><div className="toolbar"><Link href="/requests" className="text-link">← All requests</Link><span className="mono muted grow">{id}</span>{record.data && <Status status={record.data.status} />}<Export value={{ request: record.data, events: trace.data?.events }} name={`trace-${shortId(id)}.json`} /></div><Notice error={record.error || trace.error} />{result && !traceOnly && <><div className="metric-grid">{[{ label: "Cost", value: costLabel(result) }, { label: "Observed tokens", value: result.usage ? result.usage.input_tokens + result.usage.output_tokens : "Unknown" }, { label: "Model / verification calls", value: `${result.budget.model_calls} / ${result.budget.verification_calls || 0}` }, { label: "Wall time", value: result.elapsed_ms == null ? "Not recorded" : `${result.elapsed_ms.toFixed(0)} ms` }].map(m => <div className="card metric" key={m.label}><span className="muted">{m.label}</span><div className="metric-value">{m.value}</div></div>)}</div><div className="split"><section className="card padded"><h2>Final available answer</h2><Badge tone="warning">Correctness unmeasured</Badge><p className="small-copy">{result.synthetic === false ? "Live API" : "Synthetic mock"} · Cost basis: {result.cost_basis || "synthetic_prices"}</p><pre className="answer">{result.answer || "No answer returned."}</pre><p className="small-copy">Stop reason: <span className="mono">{result.stop_reason}</span></p></section><section className="card padded"><h2>Task profile</h2><div className="integrity-row"><span>Family</span><Badge>{result.profile.family}</Badge></div><div className="integrity-row"><span>Rule-based difficulty</span><strong>{result.profile.difficulty.toFixed(2)}</strong></div><div className="integrity-row"><span>Input estimate</span><strong>{result.profile.context_tokens} tokens</strong></div><p className="small-copy">Heuristic profile; no calibrated task-quality predictor.</p></section></div><div className="split"><PlanCard plan={result.initial_plan} label="Initial plan" /><PlanCard plan={result.final_plan} label="Final plan" /></div></>}
    <div className="inspector-grid"><section className="card"><div className="card-heading"><div><h2>Execution timeline</h2><p>Click an event to inspect its saved payload.</p></div><Badge>{trace.data?.events.length || 0} events</Badge></div><Timeline events={trace.data?.events || []} /></section><section className="card padded"><h2>Budget & reconciliation</h2>{result ? <><Badge tone={result.budget.usage_status === "known" ? "success" : "warning"}>{result.budget.usage_status}</Badge><Json value={result.budget} /><h3>Online signals</h3><Json value={result.evaluations || []} /></> : <p className="small-copy">Final accounting becomes available when execution stops. Inspect reservations in the live timeline.</p>}</section></div>
  </>;
}

const examples = [
  { label: "Simple request", prompt: "Explain budget-aware model routing in two sentences.", format: "text", scenario: "success" },
  { label: "Format & escalation", prompt: "Return the product name and category as JSON.", format: "json", scenario: "format_failure" },
  { label: "Token adaptation", prompt: "Write a detailed overview of inference orchestration.", format: "text", scenario: "truncation" },
];
function Playground() {
  const [prompt, setPrompt] = useState(examples[0].prompt);
  const [format, setFormat] = useState("text");
  const [scenario, setScenario] = useState("success");
  const [mode, setMode] = useState("mock");
  const [selectedModel, setSelectedModel] = useState("");
  const [authorizeLive, setAuthorizeLive] = useState(false);
  const modelCatalog = useRemote<{ models: Model[] }>("/v1/models");
  const [policy, setPolicy] = useState("computeflow-v0");
  const [routingPriority, setRoutingPriority] = useState("balanced");
  const [cost, setCost] = useState("0.01");
  const [tokens, setTokens] = useState(8192);
  const [outputTokens, setOutputTokens] = useState(2048);
  const [calls, setCalls] = useState(3);
  const [verification, setVerification] = useState(2);
  const [deadline, setDeadline] = useState(120000);
  const [busy, setBusy] = useState(false);
  const [connectingLocal, setConnectingLocal] = useState(false);
  const [copiedResult, setCopiedResult] = useState(false);
  const [error, setError] = useState("");
  const [id, setId] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [events, setEvents] = useState<TraceEvent[]>([]);
  const [preview, setPreview] = useState<{ plan: Plan | null } | null>(null);
  const stream = useRef<EventSource | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const policies = useRemote<{ policies: Policy[] }>("/v1/policies");
  useEffect(() => () => { stream.current?.close(); if (timer.current) clearInterval(timer.current); }, []);
  async function connectLocalQuick() {
    setConnectingLocal(true); setError("");
    try {
      const res = await api<{ runtimes: Array<{ kind: string; name: string; base_url: string; status: string; models: unknown[] }> }>("/v1/local-llms/discover");
      const active = res.runtimes.find(r => r.status === "running" && r.models.length > 0);
      if (!active) {
        setError("No running Ollama or LM Studio server found locally. Start one or add an API key in Connections.");
        return;
      }
      await api("/v1/providers", { name: active.name, kind: active.kind, base_url: active.base_url, api_key: "local-llm-no-key", models: active.models });
      await modelCatalog.refresh();
    } catch (e) { setError((e as Error).message); }
    finally { setConnectingLocal(false); }
  }
  function body() { return { prompt, policy, routing_priority: routingPriority, expected_format: format, mock_scenario: mode === "mock" ? scenario : "success",
    max_output_tokens: mode === "live" ? outputTokens : undefined,
    execution_mode: mode, model_pool: selectedModel ? [selectedModel] : undefined,
    constraints: { max_cost_usd: cost, max_total_tokens: tokens, max_model_calls: calls,
      max_verification_calls: verification, max_tool_calls: 0, max_latency_ms: deadline, accounting_mode: mode === "mock" ? "strict" : "best_effort" } }; }
  async function start() {
    setBusy(true); setError(""); setResult(null); setEvents([]); setPreview(null);
    try {
      const created = await api<{ request_id: string }>("/v1/requests", body());
      setId(created.request_id);
      let finished = false;
      const check = async () => {
        if (finished) return;
        try {
          const record = await api<RequestRecord>(`/v1/requests/${created.request_id}`);
          if (isTerminal(record.status)) {
            finished = true; setResult(record.result); setBusy(false); stream.current?.close();
            if (timer.current) clearInterval(timer.current);
            setEvents((await api<{ events: TraceEvent[] }>(`/v1/traces/${created.request_id}`)).events);
          }
        } catch (error) { setError((error as Error).message); }
      };
      stream.current = new EventSource(`/api/v1/requests/${created.request_id}/events`);
      stream.current.addEventListener("trace", event => {
        const trace = JSON.parse((event as MessageEvent).data) as TraceEvent;
        setEvents(previous => previous.some(e => e.sequence === trace.sequence) ? previous : [...previous, trace].sort((a, b) => a.sequence - b.sequence));
      });
      stream.current.addEventListener("complete", () => void check());
      timer.current = setInterval(() => void check(), 700);
    } catch (error) { setError((error as Error).message); setBusy(false); }
  }
  return <><div className="card padded"><div className="form-grid"><label>Execution mode<select disabled={busy} value={mode} onChange={e => { setMode(e.target.value); setCost(e.target.value === "live" ? "0" : "0.01"); setSelectedModel(""); setAuthorizeLive(false); setPreview(null); }}><option value="mock">Demo · no provider calls</option><option value="live">Connected models · may use credit</option></select></label><label>Model pool<select disabled={busy} value={selectedModel} onChange={e => setSelectedModel(e.target.value)}><option value="">Automatic routing within this mode</option>{modelCatalog.data?.models.filter(m => m.enabled && m.synthetic === (mode === "mock")).map(m => <option key={m.id} value={m.id}>{m.provider_model_id || m.id}</option>)}</select></label></div>{mode === "live" && <>{!modelCatalog.data?.models.some(m => m.enabled && !m.synthetic) && <div className="inline-connect-row spaced"><span>No cloud API or local LLM connected yet.</span><button type="button" className="button secondary small" disabled={connectingLocal} onClick={() => void connectLocalQuick()}>{connectingLocal ? "Connecting…" : "Connect Local Ollama ($0)"}</button><Link className="text-link" href="/providers">Open Connections</Link></div>}<p className="small-copy">Live mode sends your prompt to a connected provider. Local Ollama/LM Studio models cost $0; cloud costs use your unverified prices and a token heuristic.</p><label className="check-label"><input type="checkbox" disabled={busy} checked={authorizeLive} onChange={e => setAuthorizeLive(e.target.checked)} />I authorize live calls within the displayed estimated cost and call caps</label></>}</div><div className="example-bar"><span>Try a scenario</span>{examples.map(example => <button className="example-button" key={example.label} disabled={busy || mode === "live"} onClick={() => { setPrompt(example.prompt); setFormat(example.format); setScenario(example.scenario); setPreview(null); }}><Sparkles size={12} />{example.label}</button>)}</div><Notice error={error} /><div className="router-grid"><section className="card padded"><div className="section-heading"><h2>What would you like to do?</h2><Badge tone="warning">{mode === "mock" ? "Mock provider" : "Live API · best effort"}</Badge></div><div className="mode-pills" role="group" aria-label="Task optimization goal"><button type="button" disabled={busy} className={`mode-pill ${policy === "compound-v2-gbdt" && routingPriority === "cost" ? "active" : ""}`} onClick={() => { setPolicy("compound-v2-gbdt"); setRoutingPriority("cost"); setPreview(null); }}>Save Cost · Local First</button><button type="button" disabled={busy} className={`mode-pill ${policy === "computeflow-v0" && routingPriority === "balanced" ? "active" : ""}`} onClick={() => { setPolicy("computeflow-v0"); setRoutingPriority("balanced"); setPreview(null); }}>Balanced</button><button type="button" disabled={busy} className={`mode-pill ${policy === "compound-v2-gbdt" && routingPriority === "quality" ? "active" : ""}`} onClick={() => { setPolicy("compound-v2-gbdt"); setRoutingPriority("quality"); setPreview(null); }}>Verified Quality</button></div><label>Your task<textarea rows={6} value={prompt} onChange={e => setPrompt(e.target.value)} disabled={busy} placeholder="Describe your task…" /></label><h3 className="subheading">Your limits</h3><div className="form-grid"><label>Maximum cost · USD<input type="number" min="0" step="0.001" value={cost} disabled={busy} onChange={e => setCost(e.target.value)} /></label><label>Model call cap<input type="number" min="0" max="20" value={calls} disabled={busy} onChange={e => setCalls(Number(e.target.value))} /></label></div><p className="small-copy">Demo costs are simulated. Connected models use the cost and call limits you set.</p><details className="task-options"><summary>Advanced options</summary><div className="form-grid"><label>Routing policy<select value={policy} onChange={e => setPolicy(e.target.value)} disabled={busy}>{policies.data?.policies.map(p => <option value={p.id} key={p.id}>{p.config.name}</option>) || <option value="computeflow-v0">ComputeFlow adaptive</option>}</select></label><label>Routing priority<select value={routingPriority} onChange={e => { setRoutingPriority(e.target.value); setPreview(null); }} disabled={busy}><option value="balanced">Balanced · task difficulty</option><option value="cost">Lowest estimated cost</option><option value="speed">Fastest · observed latency, cost fallback</option><option value="quality">Higher assigned tier · unverified quality proxy</option></select></label><label>Expected format<select value={format} disabled={busy} onChange={e => setFormat(e.target.value)}><option value="text">Text · unverified</option><option value="json">JSON · parse check</option></select></label></div><p className="small-copy">Speed uses this installation’s observed median model latency when available; with no history it falls back to estimated cost. “Higher tier” is your configured label, not a measured quality score.</p><div className="divider" /><div className="section-heading"><h3>Resource envelope</h3><Badge>{mode === "mock" ? "Strict mock admission" : "Estimated live admission"}</Badge></div><div className="form-grid">{mode === "live" && <label>Maximum output tokens per call<input type="number" min="1" max="32768" value={outputTokens} disabled={busy} onChange={e => setOutputTokens(Number(e.target.value))} /></label>}<label>Total charged tokens<input type="number" min="0" value={tokens} disabled={busy} onChange={e => setTokens(Number(e.target.value))} /></label><label>Verification cap<input type="number" min="0" value={verification} disabled={busy} onChange={e => setVerification(Number(e.target.value))} /></label><label>Deadline · milliseconds<input type="number" min="0" value={deadline} disabled={busy} onChange={e => setDeadline(Number(e.target.value))} /></label><label>Fault injection<select value={scenario} disabled={busy || mode === "live"} onChange={e => setScenario(e.target.value)}>{["success", "format_failure", "truncation", "recoverable_failure", "delay", "unknown_usage", "failure"].map(s => <option key={s}>{s}</option>)}</select></label></div><p className="small-copy">Tools are disabled. Mock outcomes are synthetic; live prices are user supplied. Preview creates no reservation or provider call.</p></details><div className="button-row"><button className="button secondary" disabled={busy || !prompt} onClick={async () => { try { setPreview(await api("/v1/plan", body())); setError(""); } catch (e) { setError((e as Error).message); } }}><GitBranch size={14} /> Preview plan</button>{busy ? <button className="button danger" onClick={async () => { try { await api(`/v1/requests/${id}/cancel`, {}); } catch (e) { setError((e as Error).message); } }}><Square size={13} /> Cancel request</button> : <button className="button primary" disabled={!prompt.trim() || (mode === "live" && !authorizeLive)} onClick={() => void start()}><Play size={14} /> Execute request</button>}</div>{preview && <PlanCard plan={preview.plan} label="Estimate only · no dispatch" />}</section>
    <div className="stack"><section className="card padded outcome"><div className="section-heading"><h2>Your result</h2>{result && result.answer && <button type="button" className="copy-btn" onClick={() => { void navigator.clipboard.writeText(result.answer || "").then(() => { setCopiedResult(true); setTimeout(() => setCopiedResult(false), 1500); }).catch(() => {}); }}>{copiedResult ? <><Check size={12} />Copied</> : <><Copy size={12} />Copy result</>}</button>}{result ? <Status status={result.status} /> : busy ? <Badge tone="purple"><span className="pulse" /> Running</Badge> : <Badge>Ready</Badge>}</div>{result ? <><pre className="answer">{result.answer || "No answer returned."}</pre><div className="result-strip"><span>Cost<strong>{usd(result.cost_micro_usd)}</strong></span><span>Model calls<strong>{result.budget.model_calls}</strong></span><span>Plans<strong>{result.plans?.length || 0}</strong></span></div><p className="small-copy mono">{result.stop_reason}</p><Link href={`/requests/${id}`} className="text-link">Inspect full request <ArrowUpRight size={14} /></Link></> : <Empty title={busy ? "Following the execution" : "Your result will appear here"} description={busy ? "Events stream below as reservations, calls, and observations are saved." : "Start with a demo task. You can review the answer, model choice, and usage here."} />}</section><section className="card"><div className="card-heading"><h2>Live decision timeline</h2><Badge>{events.length} events</Badge></div><Timeline events={events} /></section></div></div></>;
}

function Models() {
  const remote = useRemote<{ models: Model[] }>("/v1/models");
  const [error, setError] = useState("");
  return <><div className="notice"><Box size={16} /><span>Mock prices are synthetic. Live model limits, tiers and prices are user supplied and unverified.</span></div><Notice error={error || remote.error} /><div className="model-grid">{remote.data?.models.map(model => <section className="card padded" key={model.id}><div className="section-heading"><span className={`model-icon ${model.tier}`}><Box size={22} /></span><Badge tone={model.enabled ? "success" : ""}>{model.enabled ? "Enabled" : "Disabled"}</Badge></div><h2>{model.id}</h2><p className="small-copy">{model.tier} tier · {model.synthetic ? "synthetic mock" : "user-configured live API"}</p><div className="divider" />{[["Context limit", `${model.context_limit.toLocaleString()} tokens`], ["Maximum output", `${model.output_limit.toLocaleString()} tokens`], ["Input / 1K tokens", usd(model.input_micro_usd_per_1k)], ["Output / 1K tokens", usd(model.output_micro_usd_per_1k)]].map(([label, value]) => <div className="integrity-row" key={label}><span>{label}</span><strong className="mono">{value}</strong></div>)}<p className="small-copy mono">Price snapshot: {model.price_snapshot_id}</p><button className="button secondary full" onClick={async () => { try { await api(`/v1/models/${model.id}`, { enabled: !model.enabled }, "PATCH"); await remote.refresh(); } catch (error) { setError((error as Error).message); } }}>{model.enabled ? "Disable for new plans" : "Enable for new plans"}</button></section>)}</div></>;
}

function Providers() { return <ProviderConnections />; }

function Policies() {
  const remote = useRemote<{ policies: Policy[] }>("/v1/policies");
  const [config, setConfig] = useState<PolicyConfig>({ name: "My adaptive policy", routing_mode: "adaptive", small_threshold: .3, large_threshold: .7, max_steps: 6, adaptive_tokens: true, verification_enabled: true, escalation_enabled: true });
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  return <><Notice error={error || remote.error} /><div className="split policy-layout"><section className="card"><div className="card-heading"><h2>Immutable revisions</h2><Badge>{remote.data?.policies.length || 0}</Badge></div><div className="policy-list">{remote.data?.policies.map(policy => <button key={policy.id} className="policy-row" onClick={() => setConfig({ ...policy.config, name: `${policy.config.name} revised` })}><span className="section-icon"><GitBranch size={17} /></span><div><strong>{policy.config.name}</strong><small className="mono">{policy.id}</small></div><Badge>{policy.config.routing_mode}</Badge><ChevronRight size={15} /></button>)}</div></section><section className="card padded"><h2>Create a new policy revision</h2><p className="small-copy">Existing revisions stay unchanged. Thresholds are heuristics pending validation calibration.</p><label>Policy name<input value={config.name} onChange={e => setConfig({ ...config, name: e.target.value })} /></label><label>Routing mode<select value={config.routing_mode} onChange={e => setConfig({ ...config, routing_mode: e.target.value })}>{["adaptive", "static", "always_small", "always_medium", "always_large", "cascade", "model_only"].map(mode => <option key={mode}>{mode}</option>)}</select></label><div className="form-grid"><label>Small tier threshold<input type="number" step="0.05" min="0" max="1" value={config.small_threshold} onChange={e => setConfig({ ...config, small_threshold: Number(e.target.value) })} /></label><label>Large tier threshold<input type="number" step="0.05" min="0" max="1" value={config.large_threshold} onChange={e => setConfig({ ...config, large_threshold: Number(e.target.value) })} /></label></div><label>Controller step cap<input type="number" min="1" max="20" value={config.max_steps} onChange={e => setConfig({ ...config, max_steps: Number(e.target.value) })} /></label>{(["adaptive_tokens", "verification_enabled", "escalation_enabled"] as const).map(key => <label className="check-label" key={key}><input type="checkbox" checked={config[key]} onChange={e => setConfig({ ...config, [key]: e.target.checked })} />{key.replaceAll("_", " ")}</label>)}<button className="button primary full" onClick={async () => { try { const saved = await api<Policy>("/v1/policies", config); setSaved(saved.id); setError(""); await remote.refresh(); } catch (e) { setError((e as Error).message); } }}><Check size={15} /> Save immutable revision</button>{saved && <p className="small-copy success-text">Saved <span className="mono">{saved}</span>. Select it in Live Router.</p>}</section></div></>;
}

function BudgetLab() {
  const [prompt, setPrompt] = useState("Return the product name and category as JSON.");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<Result[]>([]);
  const envelopes = [{ name: "Low", cost: "0.001", tokens: 256, calls: 1, checks: 1 }, { name: "Medium", cost: "0.005", tokens: 2048, calls: 2, checks: 2 }, { name: "High", cost: "0.01", tokens: 4096, calls: 3, checks: 3 }];
  return <><section className="card padded"><div className="section-heading"><h2>One task. Three budget envelopes.</h2><Badge tone="warning">Synthetic comparison</Badge></div><label>Shared prompt<textarea rows={3} value={prompt} disabled={busy} onChange={e => setPrompt(e.target.value)} /></label><p className="small-copy">Uses the format-failure fixture and JSON validity check to expose replanning behavior. Each envelope creates a separate saved request. A valid JSON result has no external correctness score.</p></section><div className="model-grid">{envelopes.map((envelope, index) => <section className={`card padded budget-envelope ${index === 1 ? "featured" : ""}`} key={envelope.name}><div className="section-heading"><h2>{envelope.name} budget</h2><Badge>{envelope.calls} model call{envelope.calls > 1 ? "s" : ""}</Badge></div><div className="budget-price">${envelope.cost}<small>maximum synthetic cost</small></div><div className="integrity-row"><span>Charged token cap</span><strong>{envelope.tokens}</strong></div><div className="integrity-row"><span>Verification cap</span><strong>{envelope.checks}</strong></div><div className="integrity-row"><span>Deadline</span><strong>10 seconds</strong></div>{results[index] && <div className="budget-outcome"><Status status={results[index].status} /><div className="integrity-row"><span>Known cost</span><strong>{usd(results[index].cost_micro_usd)}</strong></div><div className="integrity-row"><span>Plans</span><strong>{results[index].plans?.length}</strong></div><p className="small-copy">{results[index].stop_reason}</p><Link href={`/requests/${results[index].request_id}`} className="text-link">Inspect this run <ArrowRight size={13} /></Link></div>}</section>)}</div><div className="toolbar"><p className="small-copy grow">Maximum combined admission allowance: $0.016 synthetic USD. No real provider charges.</p><button className="button primary" disabled={busy || !prompt} onClick={async () => { setBusy(true); setResults([]); setError(""); try { for (const envelope of envelopes) { const result = await api<Result>("/v1/execute", { prompt, expected_format: "json", mock_scenario: "format_failure", constraints: { max_cost_usd: envelope.cost, max_total_tokens: envelope.tokens, max_model_calls: envelope.calls, max_verification_calls: envelope.checks, max_latency_ms: 10000 } }); setResults(previous => [...previous, result]); } } catch (e) { setError((e as Error).message); } finally { setBusy(false); } }}><Play size={15} />{busy ? "Comparing envelopes…" : "Run comparison"}</button></div><Notice error={error} /></>;
}

type Experiment = {
  id: string; status: string; config: { name: string; systems: string[]; repeats: number };
  manifest: { request_count: number; config_sha256: string; dataset_sha256: string; [key: string]: unknown };
  metrics: { denominator: number; expected_items: number; systems: { system: string; count: number;
    completed: number; fixture_success_rate: number | null; known_cost_micro_usd: number;
    unknown_usage_count: number; mean_latency_ms: number | null; model_calls: number }[] } | null;
  items: { key: string; task_id: string; system: string; repeat: number; request_id: string;
    result: Result | null; external_score: number }[];
};
const baselineNames = ["always-small-v0", "always-medium-v0", "always-large-v0", "static-router-v0", "cascade-v0", "model-only-v0", "computeflow-v0"];
function Experiments() {
  const router = useRouter();
  const remote = useRemote<{ experiments: Experiment[] }>("/v1/experiments", 3000);
  const [name, setName] = useState("Synthetic extraction comparison");
  const [systems, setSystems] = useState(["always-small-v0", "static-router-v0", "computeflow-v0"]);
  const [repeats, setRepeats] = useState(1);
  const [globalCap, setGlobalCap] = useState("0.50");
  const [preview, setPreview] = useState<{ request_count: number; maximum_model_attempts: number; worst_case_cost_usd: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const body = { name, systems, repeats, global_max_cost_usd: globalCap, seed: 42,
    constraints: { max_cost_usd: "0.01", max_model_calls: 3, max_verification_calls: 3, max_total_tokens: 4096, max_latency_ms: 10000 } };
  return <><div className="notice"><FlaskConical size={17} /><span>Synthetic engineering runs use three authored extraction fixtures. Real pilot datasets, model paths, quality calibration, and held-out research runs remain pending.</span></div><Notice error={error || remote.error} /><div className="split"><section className="card padded"><h2>Configure a synthetic comparison</h2><label>Experiment name<input value={name} onChange={e => { setName(e.target.value); setPreview(null); }} /></label><label>Dataset<input readOnly value="synthetic-extraction-v1 · 3 tasks · CC0 fixture" /></label><div className="form-grid"><label>Independent repeats<input type="number" min="1" max="5" value={repeats} onChange={e => { setRepeats(Number(e.target.value)); setPreview(null); }} /></label><label>Global admission cap · USD<input type="number" min="0" step="0.1" value={globalCap} onChange={e => { setGlobalCap(e.target.value); setPreview(null); }} /></label></div><h3>Baseline policies</h3>{baselineNames.map(system => <label key={system} className="check-label"><input type="checkbox" checked={systems.includes(system)} onChange={e => { setSystems(e.target.checked ? [...systems, system] : systems.filter(s => s !== system)); setPreview(null); }} /><span className="mono">{system}</span></label>)}<div className="button-row"><button className="button secondary" disabled={busy || !systems.length} onClick={async () => { try { setPreview(await api("/v1/benchmarks/validate", body)); setError(""); } catch (e) { setError((e as Error).message); } }}><ShieldCheck size={14} /> Validate configuration</button><button className="button primary" disabled={busy || !preview} onClick={async () => { setBusy(true); try { const created = await api<{ id: string }>("/v1/benchmarks/run", body); router.push(`/experiments/${created.id}`); } catch (e) { setError((e as Error).message); setBusy(false); } }}><Play size={14} /> Start synthetic run</button></div></section><section className="card padded"><div className="section-icon teal"><ShieldCheck size={20} /></div><h2>Admission preview</h2>{preview ? <><div className="integrity-row"><span>Request executions</span><strong>{preview.request_count}</strong></div><div className="integrity-row"><span>Maximum model attempts</span><strong>{preview.maximum_model_attempts}</strong></div><div className="integrity-row"><span>Worst-case admitted cost</span><strong>${preview.worst_case_cost_usd}</strong></div><Badge tone="success">Global cap validated</Badge></> : <p className="small-copy">Validate the configuration to see the total request count and worst-case admission cost. Validation dispatches no model calls.</p>}<div className="divider" /><h3>Frozen for this run</h3><p className="small-copy">Policy checksums, synthetic prices, model capabilities, dataset hash, evaluator revision, seed, and resolved configuration are stored in the manifest.</p><h3 className="subheading">Resume without silent re-execution</h3><p className="small-copy">Saved items and uncertain admitted calls are retained. Resume only admits items that have never started.</p></section></div><section className="card"><div className="card-heading"><h2>Saved experiments</h2><Badge>{remote.data?.experiments.length || 0} runs</Badge></div>{remote.data?.experiments.length ? <div className="table-wrap"><table><thead><tr><th>Experiment</th><th>Status</th><th>Systems</th><th>Items</th><th /></tr></thead><tbody>{remote.data.experiments.map(experiment => <tr key={experiment.id}><td><Link href={`/experiments/${experiment.id}`} className="text-link">{experiment.config.name}</Link><small className="table-sub mono">{shortId(experiment.id)}</small></td><td><Status status={experiment.status} /></td><td>{experiment.config.systems.length}</td><td>{experiment.metrics?.denominator || 0} / {experiment.manifest.request_count}</td><td><Link href={`/experiments/${experiment.id}`} aria-label="Inspect experiment"><ArrowUpRight size={15} /></Link></td></tr>)}</tbody></table></div> : <Empty title="No experiments yet" description="Validate and start a synthetic run to check the common baseline harness." />}</section></>;
}

function ExperimentResults({ id }: { id: string }) {
  const remote = useRemote<Experiment>(`/v1/experiments/${id}`, 1500);
  const [error, setError] = useState("");
  const experiment = remote.data;
  return <><div className="toolbar"><Link href="/experiments" className="text-link">← All experiments</Link><span className="grow mono muted">{id}</span>{experiment && <><Status status={experiment.status} /><button className="button secondary" onClick={async () => { try { const bundle = await api(`/v1/experiments/${id}/export`); const link = document.createElement("a"); const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" })); link.href = url; link.download = `experiment-${shortId(id)}.json`; link.click(); URL.revokeObjectURL(url); } catch (e) { setError((e as Error).message); } }}>Export evidence bundle <ArrowUpRight size={14} /></button>{["running", "queued"].includes(experiment.status) ? <button className="button danger" onClick={async () => { await api(`/v1/experiments/${id}/cancel`, {}); await remote.refresh(); }}><Square size={13} /> Stop admission</button> : experiment.status !== "completed" && <button className="button primary" onClick={async () => { try { await api(`/v1/experiments/${id}/resume`, {}); await remote.refresh(); } catch (e) { setError((e as Error).message); } }}><Play size={13} /> Resume unfinished items</button>}</>}</div><Notice error={error || remote.error} />{experiment && <><div className="notice"><FlaskConical size={17} /><span>Synthetic fixture scores test system behavior. They do not establish research accuracy, cost savings, or statistical significance.</span></div><section className="card padded"><div className="section-heading"><h2>{experiment.config.name}</h2><Badge tone="warning">Synthetic demo</Badge></div><div className="progress-row"><span>{experiment.items.length} / {experiment.manifest.request_count} items admitted</span><span>{experiment.config.repeats} repeat(s) · seed 42</span></div><progress value={experiment.items.length} max={experiment.manifest.request_count} aria-label="Experiment admission progress" /></section><section className="card spaced"><div className="card-heading"><div><h2>Common-harness comparison</h2><p>All finished items, including failures, remain in the denominator.</p></div><Badge>No confidence intervals</Badge></div><div className="table-wrap"><table><thead><tr><th>System</th><th>Finished</th><th>Completed</th><th>Fixture field match</th><th>Known cost</th><th>Mean wall time</th><th>Model calls</th></tr></thead><tbody>{experiment.metrics?.systems.map(system => <tr key={system.system}><td className="mono">{system.system}</td><td>{system.count}</td><td>{system.completed}</td><td>{system.fixture_success_rate == null ? "—" : `${(system.fixture_success_rate * 100).toFixed(0)}%`}</td><td>{usd(system.known_cost_micro_usd)}{system.unknown_usage_count > 0 && <small className="table-sub">{system.unknown_usage_count} unknown</small>}</td><td>{system.mean_latency_ms?.toFixed(0) || "—"} ms</td><td>{system.model_calls}</td></tr>)}</tbody></table></div>{!experiment.metrics && <p className="loading">Metrics appear after the first finished item.</p>}</section><section className="card spaced"><div className="card-heading"><h2>Raw experiment items</h2><Badge>Trace links included</Badge></div><div className="table-wrap"><table><thead><tr><th>Task / repeat</th><th>Policy</th><th>Status</th><th>Fixture score</th><th>Request trace</th></tr></thead><tbody>{experiment.items.map(item => <tr key={item.key}><td className="mono">{item.task_id} / {item.repeat}</td><td className="mono">{item.system}</td><td><Status status={item.result?.status || "queued"} /></td><td>{item.result ? item.external_score : "Pending"}</td><td><Link href={`/requests/${item.request_id}`} className="text-link mono">{shortId(item.request_id)} <ArrowUpRight size={13} /></Link></td></tr>)}</tbody></table></div></section><details className="card padded spaced"><summary>Frozen experiment manifest</summary><Json value={experiment.manifest} /></details></>}</>;
}

function Evidence() {
  return <><div className="notice"><ShieldCheck size={17} /><span>Claims remain proposed until independent held-out experiments and reproducible artifacts support them.</span></div>{[
    ["CL-001", "RQ1", "Runtime replanning lowers cost at comparable task quality.", "EXP-002 · EXP-003 · EXP-004", "Requires a preregistered quality equivalence margin and held-out results."],
    ["CL-002", "RQ2", "Selective token allocation and verification justify their overhead.", "EXP-003 · EXP-007 · EXP-008", "Requires component ablations, calibration, and externally measured quality."],
    ["CL-003", "RQ3", "Conservative admission improves robustness under tighter budgets and faults.", "EXP-004 · EXP-005 · EXP-006", "Requires independent failure, budget, and domain-shift evaluations."],
  ].map(([id, rq, text, experiments, limitation]) => <section className="card evidence-card" key={id}><div className="section-heading"><span className="mono muted">{id} / {rq}</span><Badge tone="warning">Proposed</Badge></div><h2>{text}</h2><p className="small-copy">{limitation}</p><div className="evidence-footer"><span>Required evidence: <span className="mono">{experiments}</span></span><span>0 supporting artifacts</span></div></section>)}</>;
}

function DeleteSavedData() {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  async function remove() {
    setBusy(true); setError("");
    try {
      const result = await api<{ conversations: number; compacted: boolean }>("/v1/saved-data/delete", { confirm: "delete all saved content" });
      setDone(`Deleted. ${result.conversations} saved ${result.conversations === 1 ? "conversation was" : "conversations were"} removed.${result.compacted ? "" : " Restart OpenFlow to clear the last traces from the database file."}`);
      setConfirming(false);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <div className="spaced"><Notice error={error} />{done && <p className="notice" role="status">{done}</p>}
    {!confirming ? <button className="button secondary" onClick={() => { setDone(""); setConfirming(true); }}>Delete all chats, tasks, videos and results</button>
      : <><p className="small-copy">This removes every chat, task, video and answer. Costs, connections and settings stay. Backups and files saved in your workspace are not changed. This cannot be undone.</p>
        <div className="button-row"><button className="button danger" disabled={busy} onClick={() => void remove()}>{busy ? "Deleting…" : "Delete everything"}</button>
          <button className="button secondary" disabled={busy} onClick={() => setConfirming(false)}>Keep my data</button></div></>}
  </div>;
}

function Settings() {
  return <div className="settings-page">
    <section className="card padded"><h2>Quick setup</h2><p className="small-copy">Find new local models, add a cloud provider or change your limit.</p><Link className="button secondary" href="/setup">Open quick setup</Link></section>
    <section className="card padded"><h2>Monthly limit</h2><LimitSettings /></section>
    <section className="card padded"><h2>Your data</h2>{[
      ["Conversations and results", "Stored in a database on this computer."],
      ["API keys", "Encrypted on this computer. They are never shown again after you save them."],
      ["Local models", "Messages go only to the model server on this computer."],
      ["Cloud models", "The provider you choose receives the message and any context sent with it."],
    ].map(([label, value]) => <div className="settings-row" key={label}><strong>{label}</strong><p>{value}</p></div>)}<DeleteSavedData /></section>
    <details className="card padded"><summary>Developer access</summary><p className="small-copy">The dashboard passes requests to a local API. These are the default addresses.</p>
      <label>Local API URL<input readOnly value="http://127.0.0.1:8000" /></label>
      <a className="text-link" href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">Open API documentation <ArrowUpRight size={14} /></a>
      <Json value={{ method: "POST", path: "/v1/requests", body: { prompt: "Your task", policy: "computeflow-v0", constraints: { max_cost_usd: "0.01", max_model_calls: 3 } } }} /></details>
  </div>;
}
