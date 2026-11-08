"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity, ArrowRight, ArrowUpRight, Beaker, Box, Check, ChevronRight, CircleDot,
  Clock3, Coins, FileCheck2, FlaskConical, GitBranch, LayoutDashboard, List,
  Menu, Moon, Network, Play, RefreshCw, Settings2, ShieldCheck, SlidersHorizontal,
  Sparkles, Square, Sun, Terminal, Workflow, Zap,
} from "lucide-react";
import { api, isTerminal, Model, Plan, Policy, PolicyConfig, RequestRecord, Result, shortId, TraceEvent, usd } from "../lib/api";
import ProviderConnections from "./providers";
import ProviderGraph from "./provider-graph";
import PairedGain from "./paired-gain";
import Chat from "./chat";

const navigation = [
  { section: "WORKSPACE", items: [
    { path: "", label: "Overview", icon: LayoutDashboard },
    { path: "chat", label: "Chat", icon: Sparkles },
    { path: "playground", label: "Live Router", icon: Zap },
    { path: "requests", label: "Requests", icon: List },
  ] },
  { section: "ORCHESTRATION", items: [
    { path: "provider-graph", label: "API Connection Graph", icon: Network },
    { path: "providers", label: "Providers", icon: Network },
    { path: "models", label: "Models", icon: Box },
    { path: "policies", label: "Routing Policies", icon: GitBranch },
  ] },
  { section: "RESEARCH", items: [
    { path: "budget-lab", label: "Budget Lab", icon: SlidersHorizontal },
    { path: "paired-gain", label: "Rescue & Harm", icon: GitBranch },
    { path: "experiments", label: "Experiments", icon: FlaskConical },
    { path: "evidence", label: "Paper Evidence", icon: FileCheck2 },
    { path: "settings", label: "Settings", icon: Settings2 },
  ] },
];
const titles: Record<string, [string, string]> = {
  "": ["Overview", "Your inference workspace, at a glance."],
  chat: ["Chat", "Budgeted conversations with saved context and usage receipts."],
  playground: ["Live Router", "Watch a request become a budget-aware execution plan."],
  requests: ["Requests", "Inspect outcomes, resource usage, and every routing decision."],
  "provider-graph": ["API Connection Graph", "Visualize connected providers, their models, and routing configuration."],
  providers: ["Providers", "Manage the inference paths available to your controller."],
  models: ["Model Catalog", "Capabilities and frozen prices in the active model pool."],
  policies: ["Routing Policies", "Version the rules that decide when to spend more compute."],
  "budget-lab": ["Budget Lab", "Run the same task under three explicit resource envelopes."],
  "paired-gain": ["Rescue & Harm", "Test when another model helps, harms, or should be skipped."],
  experiments: ["Experiments", "Compare policies through the same accounting harness."],
  evidence: ["Paper Evidence", "Connect research claims to reproducible observations."],
  traces: ["Trace Viewer", "The persisted event sequence is the authoritative execution timeline."],
  settings: ["Workspace Settings", "Local API access, data handling, and research boundaries."],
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
  const [mobileOpen, setMobileOpen] = useState(false);
  const [light, setLight] = useState(false);
  const health = useRemote<{ status: string }>("/health/ready", 10000);
  const [title, subtitle] = titles[page] || ["Page not found", "Choose a workspace page from the sidebar."];
  return <div className={`console ${light ? "light" : ""}`}>
    <aside className={`sidebar ${mobileOpen ? "open" : ""}`}>
      <Link href="/" className="brand"><span className="brand-mark"><Workflow size={23} /></span><span>ComputeFlow<small>RESEARCH CONSOLE</small></span></Link>
      <div className="workspace"><span className="workspace-avatar">J</span><div>Research workspace<small>Local development</small></div><Badge>v0.2</Badge></div>
      <nav aria-label="Main navigation">{navigation.map(group => <div className="nav-group" key={group.section}><div className="nav-label">{group.section}</div>{group.items.map(item => <Link key={item.path} href={`/${item.path}`} onClick={() => setMobileOpen(false)} className={`nav-item ${page === item.path ? "active" : ""}`}><item.icon size={18} /><span>{item.label}</span>{page === item.path && <span className="active-dot" />}</Link>)}</div>)}</nav>
      <div className="sidebar-bottom"><div className="local-status"><span className={`dot ${health.error ? "offline" : ""}`} /><span>{health.error ? "API disconnected" : health.loading ? "Connecting…" : "Local API connected"}</span></div><a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">API documentation <ArrowUpRight size={14} /></a></div>
    </aside>
    {mobileOpen && <button className="scrim" aria-label="Close navigation" onClick={() => setMobileOpen(false)} />}
    <div className="main-shell">
      <header className="topbar"><div className="breadcrumb"><button className="icon-button mobile-only" aria-label="Open navigation" onClick={() => setMobileOpen(true)}><Menu size={20} /></button><span>Workspace</span><ChevronRight size={13} /><strong>{title}</strong></div><div className="topbar-right"><Badge tone="warning"><FlaskConical size={12} /> Local workspace</Badge><button className="icon-button" aria-label={light ? "Use dark theme" : "Use light theme"} onClick={() => setLight(!light)}>{light ? <Moon size={17} /> : <Sun size={17} />}</button><span className="avatar">JI</span></div></header>
      <main><div className="page-heading"><div><div className="eyebrow">COMPUTEFLOW / {page === "" ? "WORKSPACE" : "RESEARCH & ORCHESTRATION"}</div><h1>{route.length > 1 && page === "requests" ? "Request Inspector" : title}</h1><p>{subtitle}</p></div>{page === "" && <Link className="button primary" href="/playground"><Play size={15} /> Run a request</Link>}</div>
        <Notice error={health.error} />
        {page === "" ? <Overview /> : page === "playground" ? <Playground /> : page === "requests" ? route[1] ? <Inspector id={route[1]} /> : <Requests /> : page === "traces" && route[1] ? <Inspector id={route[1]} traceOnly /> : page === "provider-graph" ? <ProviderGraph /> : page === "models" ? <Models /> : page === "providers" ? <Providers /> : page === "policies" ? <Policies /> : page === "budget-lab" ? <BudgetLab /> : page === "chat" ? <Chat /> : page === "paired-gain" ? <PairedGain /> : page === "experiments" ? route[1] ? <ExperimentResults id={route[1]} /> : <Experiments /> : page === "evidence" ? <Evidence /> : page === "settings" ? <Settings /> : <Empty title="Page not found" description="Use the sidebar to return to your workspace." />}
        <footer><span>ComputeFlow · Budget-constrained runtime replanning</span><span>Execution mode shown per request · Quality not externally evaluated</span></footer>
      </main>
    </div>
  </div>;
}

type OverviewData = { request_count: number; completed: number; known_cost_micro_usd: number;
  synthetic: boolean; unknown_usage_count: number; p95_latency_ms: number | null; replanned_requests: number; violation_count: number };
function Overview() {
  const overview = useRemote<OverviewData>("/v1/overview", 5000);
  const requests = useRemote<{ requests: RequestRecord[] }>("/v1/requests?limit=8", 5000);
  const data = overview.data;
  return <>
    <div className="welcome-panel"><div className="welcome-icon"><Sparkles size={24} /></div><div><h2>Every request has a compute budget.</h2><p>Profile the task. Admit a feasible plan. Observe the outcome. Replan only within the remaining allowance.</p></div><Link href="/budget-lab">Explore Budget Lab <ArrowRight size={16} /></Link></div>
    <Notice error={overview.error} />
    <div className="metric-grid">{[
      { label: "Total requests", value: data?.request_count ?? "—", icon: Activity, hint: "Latest 1,000 saved requests" },
      { label: "Recorded inference cost", value: data ? usd(data.known_cost_micro_usd) : "—", icon: Coins, hint: `${data?.unknown_usage_count ?? 0} requests with unknown usage` },
      { label: "P95 wall time", value: data?.p95_latency_ms != null ? `${data.p95_latency_ms.toFixed(0)} ms` : "—", icon: Clock3, hint: "Completed records, including timeouts" },
      { label: "Runtime replans", value: data?.replanned_requests ?? "—", icon: GitBranch, hint: "Requests with more than one plan" },
    ].map(item => <div className="metric card" key={item.label}><div className="metric-top"><span>{item.label}</span><item.icon size={17} /></div><div className="metric-value">{item.value}</div><small>{item.hint}</small></div>)}</div>
    <div className="overview-grid"><section className="card"><div className="card-heading"><div><h2>Recent executions</h2><p>Actual saved results from your local controller.</p></div><Link href="/requests" className="text-link">View all <ArrowRight size={13} /></Link></div>{requests.data?.requests.length ? <RequestTable records={requests.data.requests} compact /> : <Empty title="Your first trace starts here" description="Run a request to see routing decisions, usage, and budget outcomes." action={<Link href="/playground" className="button primary"><Play size={14} /> Open Live Router</Link>} />}</section>
    <div className="stack"><section className="card padded"><div className="section-icon"><ShieldCheck size={20} /></div><h2>Research integrity</h2><div className="integrity-row"><span>Answer quality</span><Badge>Not measured</Badge></div><div className="integrity-row"><span>Recorded violations</span><strong>{data?.violation_count ?? "—"}</strong></div><div className="integrity-row"><span>Recorded provider paths</span><Badge tone="warning">{data?.synthetic === false ? "Includes live API" : "Synthetic mock"}</Badge></div><p className="small-copy">Format validity is an online signal. Independent task scoring and held-out comparisons are still pending.</p></section><section className="card padded"><div className="section-icon teal"><Workflow size={20} /></div><h2>Inspect the full decision path</h2><p className="small-copy">Every admitted call has a reservation and a persisted event sequence.</p><div className="mini-flow"><span>Profile</span><ChevronRight size={12} /><span>Plan</span><ChevronRight size={12} /><span>Reserve</span><ChevronRight size={12} /><span>Observe</span></div></section></div></div>
  </>;
}

function RequestTable({ records, compact = false }: { records: RequestRecord[]; compact?: boolean }) {
  return <div className="table-wrap"><table><thead><tr><th>Request</th><th>Status</th>{!compact && <th>Family</th>}<th>Final model</th><th>Cost</th><th>Plans</th><th /></tr></thead><tbody>{records.map(record => <tr key={record.request_id}><td><Link href={`/requests/${record.request_id}`} className="mono request-id">{shortId(record.request_id)}</Link><small className="table-sub">{new Date(record.created_at).toLocaleTimeString()}</small></td><td><Status status={record.status} /></td>{!compact && <td>{record.result?.profile.family || "—"}</td>}<td><span className="mono">{record.result?.final_plan?.model_id || "—"}</span></td><td className="mono">{record.result ? usd(record.result.cost_micro_usd) : "Pending"}</td><td>{record.result?.plans?.length ?? (record.result?.initial_plan ? 1 : 0)}</td><td><Link aria-label={`Inspect request ${shortId(record.request_id)}`} href={`/requests/${record.request_id}`} className="icon-button"><ArrowUpRight size={15} /></Link></td></tr>)}</tbody></table></div>;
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
  return <><div className="toolbar"><Link href="/requests" className="text-link">← All requests</Link><span className="mono muted grow">{id}</span>{record.data && <Status status={record.data.status} />}<Export value={{ request: record.data, events: trace.data?.events }} name={`trace-${shortId(id)}.json`} /></div><Notice error={record.error || trace.error} />{result && !traceOnly && <><div className="metric-grid">{[{ label: "Recorded cost", value: usd(result.cost_micro_usd) }, { label: "Charged tokens", value: result.usage ? result.usage.input_tokens + result.usage.output_tokens : "Unknown" }, { label: "Model / verification calls", value: `${result.budget.model_calls} / ${result.budget.verification_calls || 0}` }, { label: "Wall time", value: `${result.elapsed_ms || 0} ms` }].map(m => <div className="card metric" key={m.label}><span className="muted">{m.label}</span><div className="metric-value">{m.value}</div></div>)}</div><div className="split"><section className="card padded"><h2>Final available answer</h2><Badge tone="warning">Correctness unmeasured</Badge><p className="small-copy">{result.synthetic === false ? "Live API" : "Synthetic mock"} · Cost basis: {result.cost_basis || "synthetic_prices"}</p><pre className="answer">{result.answer || "No answer returned."}</pre><p className="small-copy">Stop reason: <span className="mono">{result.stop_reason}</span></p></section><section className="card padded"><h2>Task profile</h2><div className="integrity-row"><span>Family</span><Badge>{result.profile.family}</Badge></div><div className="integrity-row"><span>Rule-based difficulty</span><strong>{result.profile.difficulty.toFixed(2)}</strong></div><div className="integrity-row"><span>Input estimate</span><strong>{result.profile.context_tokens} tokens</strong></div><p className="small-copy">Heuristic profile; no calibrated task-quality predictor.</p></section></div><div className="split"><PlanCard plan={result.initial_plan} label="Initial plan" /><PlanCard plan={result.final_plan} label="Final plan" /></div></>}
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
  const [tokens, setTokens] = useState(4096);
  const [calls, setCalls] = useState(3);
  const [verification, setVerification] = useState(2);
  const [deadline, setDeadline] = useState(10000);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [id, setId] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [events, setEvents] = useState<TraceEvent[]>([]);
  const [preview, setPreview] = useState<{ plan: Plan | null } | null>(null);
  const stream = useRef<EventSource | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const policies = useRemote<{ policies: Policy[] }>("/v1/policies");
  useEffect(() => () => { stream.current?.close(); if (timer.current) clearInterval(timer.current); }, []);
  function body() { return { prompt, policy, routing_priority: routingPriority, expected_format: format, mock_scenario: mode === "mock" ? scenario : "success",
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
  return <><div className="card padded"><div className="form-grid"><label>Execution mode<select disabled={busy} value={mode} onChange={e => { setMode(e.target.value); setSelectedModel(""); setAuthorizeLive(false); setPreview(null); }}><option value="mock">Offline mock</option><option value="live">Live API</option></select></label><label>Model pool<select disabled={busy} value={selectedModel} onChange={e => setSelectedModel(e.target.value)}><option value="">Automatic routing within this mode</option>{modelCatalog.data?.models.filter(m => m.enabled && m.synthetic === (mode === "mock")).map(m => <option key={m.id} value={m.id}>{m.provider_model_id || m.id}</option>)}</select></label></div>{mode === "live" && <><p className="small-copy">Live mode sends your prompt to a connected provider. Cost admission uses your unverified prices and a token heuristic; final remote billing can differ. Unknown usage stops further live dispatch.</p><label className="check-label"><input type="checkbox" disabled={busy} checked={authorizeLive} onChange={e => setAuthorizeLive(e.target.checked)} />I authorize live calls within the displayed estimated cost and call caps</label></>}</div><div className="example-bar"><span>Try a scenario</span>{examples.map(example => <button className="example-button" key={example.label} disabled={busy || mode === "live"} onClick={() => { setPrompt(example.prompt); setFormat(example.format); setScenario(example.scenario); setPreview(null); }}><Sparkles size={12} />{example.label}</button>)}</div><Notice error={error} /><div className="router-grid"><section className="card padded"><div className="section-heading"><h2>Request configuration</h2><Badge tone="warning">{mode === "mock" ? "Mock provider" : "Live API · best effort"}</Badge></div><label>Prompt<textarea rows={7} value={prompt} onChange={e => setPrompt(e.target.value)} disabled={busy} placeholder="Describe your task…" /></label><div className="form-grid"><label>Routing policy<select value={policy} onChange={e => setPolicy(e.target.value)} disabled={busy}>{policies.data?.policies.map(p => <option value={p.id} key={p.id}>{p.config.name}</option>) || <option value="computeflow-v0">ComputeFlow adaptive</option>}</select></label><label>Routing priority<select value={routingPriority} onChange={e => { setRoutingPriority(e.target.value); setPreview(null); }} disabled={busy}><option value="balanced">Balanced · task difficulty</option><option value="cost">Lowest estimated cost</option><option value="speed">Fastest · observed latency, cost fallback</option><option value="quality">Higher assigned tier · unverified quality proxy</option></select></label><label>Expected format<select value={format} disabled={busy} onChange={e => setFormat(e.target.value)}><option value="text">Text · unverified</option><option value="json">JSON · parse check</option></select></label></div><p className="small-copy">Speed uses this installation’s observed median model latency when available; with no history it falls back to estimated cost. “Higher tier” is your configured label, not a measured quality score.</p><div className="divider" /><div className="section-heading"><h3>Resource envelope</h3><Badge>{mode === "mock" ? "Strict mock admission" : "Estimated live admission"}</Badge></div><div className="form-grid"><label>Maximum cost · USD<input type="number" min="0" step="0.001" value={cost} disabled={busy} onChange={e => setCost(e.target.value)} /></label><label>Total charged tokens<input type="number" min="0" value={tokens} disabled={busy} onChange={e => setTokens(Number(e.target.value))} /></label><label>Model call cap<input type="number" min="0" max="20" value={calls} disabled={busy} onChange={e => setCalls(Number(e.target.value))} /></label><label>Verification cap<input type="number" min="0" value={verification} disabled={busy} onChange={e => setVerification(Number(e.target.value))} /></label><label>Deadline · milliseconds<input type="number" min="0" value={deadline} disabled={busy} onChange={e => setDeadline(Number(e.target.value))} /></label><label>Fault injection<select value={scenario} disabled={busy || mode === "live"} onChange={e => setScenario(e.target.value)}>{["success", "format_failure", "truncation", "recoverable_failure", "delay", "unknown_usage", "failure"].map(s => <option key={s}>{s}</option>)}</select></label></div><p className="small-copy">Tools are disabled. Mock outcomes are synthetic; live prices are user supplied. Preview creates no reservation or provider call.</p><div className="button-row"><button className="button secondary" disabled={busy || !prompt} onClick={async () => { try { setPreview(await api("/v1/plan", body())); setError(""); } catch (e) { setError((e as Error).message); } }}><GitBranch size={14} /> Preview plan</button>{busy ? <button className="button danger" onClick={async () => { try { await api(`/v1/requests/${id}/cancel`, {}); } catch (e) { setError((e as Error).message); } }}><Square size={13} /> Cancel request</button> : <button className="button primary" disabled={!prompt.trim() || (mode === "live" && !authorizeLive)} onClick={() => void start()}><Play size={14} /> Execute request</button>}</div>{preview && <PlanCard plan={preview.plan} label="Estimate only · no dispatch" />}</section>
    <div className="stack"><section className="card padded outcome"><div className="section-heading"><h2>Execution outcome</h2>{result ? <Status status={result.status} /> : busy ? <Badge tone="purple"><span className="pulse" /> Running</Badge> : <Badge>Ready</Badge>}</div>{result ? <><pre className="answer">{result.answer || "No answer returned."}</pre><div className="result-strip"><span>Cost<strong>{usd(result.cost_micro_usd)}</strong></span><span>Model calls<strong>{result.budget.model_calls}</strong></span><span>Plans<strong>{result.plans?.length || 0}</strong></span></div><p className="small-copy mono">{result.stop_reason}</p><Link href={`/requests/${id}`} className="text-link">Inspect full request <ArrowUpRight size={14} /></Link></> : <Empty title={busy ? "Following the execution" : "Your next decision trace"} description={busy ? "Events stream below as reservations, calls, and observations are saved." : "Run a prompt to see the selected model and actual budget outcome."} />}</section><section className="card"><div className="card-heading"><h2>Live decision timeline</h2><Badge>{events.length} events</Badge></div><Timeline events={events} /></section></div></div></>;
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

function Settings() {
  return <div className="split"><section className="card padded"><div className="section-icon"><Terminal size={20} /></div><h2>API access</h2><label>Local API URL<input readOnly value="http://127.0.0.1:8000" /></label><label>Dashboard URL<input readOnly value="http://127.0.0.1:3000" /></label><p className="small-copy">The dashboard proxies requests through its server. Provider credentials belong on the server.</p><a className="button secondary" href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">Open API documentation <ArrowUpRight size={14} /></a><Json value={{ method: "POST", path: "/v1/requests", body: { prompt: "Your task", policy: "computeflow-v0", constraints: { max_cost_usd: "0.01", max_model_calls: 3 } } }} /></section><section className="card padded"><div className="section-icon teal"><ShieldCheck size={20} /></div><h2>Research & data boundaries</h2>{[["Prompt retention", "Hash only; answers may contain prompt fragments"], ["Execution store", "Local SQLAlchemy / SQLite development store"], ["Online verification", "Local JSON parsing; correctness remains unmeasured"], ["Code execution", "Disabled until isolated verification is validated"], ["Provider billing", "Synthetic fixture prices only"], ["Remote deployment", "Pending security and authentication review"]].map(([label, value]) => <div className="settings-row" key={label}><strong>{label}</strong><p>{value}</p></div>)}</section></div>;
}
