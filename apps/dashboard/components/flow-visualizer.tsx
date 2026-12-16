"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2, CircleDashed, Combine, Cpu, FileText, GitBranch,
  Loader2, Maximize2, MessageSquareText, Minus, Plus, RotateCcw,
  ShieldCheck, Sparkles, Wrench, XCircle,
} from "lucide-react";
import type { TraceEvent } from "../lib/api";

/*
 * Animated Execution Topology Visualizer (inspired by provider topology node graphs):
 *   [Prompt Packet]
 *        │  (animated curved packet lines)
 *        ├──▶ [Sub-task 1 Packet] ──▶ [Model Node] ──▶ [Result & Verify] ──┐
 *        └──▶ [Sub-task 2 Packet] ──▶ [Model Node] ──▶ [Result & Verify] ──┼──▶ [Rearrange] ──▶ [Final Output]
 */

type NodeState = "waiting" | "running" | "verifying" | "repairing" | "done" | "failed";
type Attempt = {
  model: string;
  state?: string;
  confidence?: number;
  latencyMs?: number;
  tokens?: number | null;
  error?: string | null;
  finish?: string;
};
type FlowNode = {
  id: string;
  title: string;
  family: string;
  difficulty?: number;
  criticality?: number;
  verifier?: string;
  model?: string;
  tier?: string;
  costTier?: string;
  reservedTokens?: number;
  reservedMicroUsd?: number;
  qLower?: number;
  floor?: number;
  fallback?: string | null;
  state: NodeState;
  attempts: Attempt[];
  resolvedReason?: string;
};
type Flow = {
  mode: string;
  source?: string;
  nodes: FlowNode[];
  abstain?: string | null;
  finished?: { status: string; stop_reason: string; elapsed_ms?: number };
  synthReason?: string;
  started: boolean;
};

const STAGES = ["Prompt", "Split", "Route", "Execute", "Rearrange", "Output"] as const;

function num(v: unknown): number | undefined { return typeof v === "number" ? v : undefined; }
function str(v: unknown): string | undefined { return typeof v === "string" ? v : undefined; }

export function deriveFlow(events: TraceEvent[]): Flow {
  const flow: Flow = { mode: "adaptive", nodes: [], started: events.length > 0 };
  const byId = new Map<string, FlowNode>();
  let pointer: FlowNode | undefined;

  const single = (): FlowNode => {
    if (!flow.nodes.length) {
      const node: FlowNode = { id: "task", title: "Whole request", family: "general", state: "waiting", attempts: [] };
      flow.nodes.push(node);
      byId.set(node.id, node);
    }
    return flow.nodes[0];
  };

  for (const e of events) {
    const p = e.payload || {};
    switch (e.event_type) {
      case "profiled": {
        const fam = str(p.family);
        if (fam && flow.mode !== "bard_sr" && flow.nodes[0]) flow.nodes[0].family = fam;
        break;
      }
      case "policy_snapshot": {
        const cfg = (p.config || {}) as Record<string, unknown>;
        flow.mode = str(cfg.routing_mode) || flow.mode;
        break;
      }
      case "bard_sr_allocated": {
        flow.mode = "bard_sr";
        flow.source = str(p.decomposition_source);
        flow.abstain = (p.abstain_reason as string | null) ?? null;
        const assignments = (p.assignments || {}) as Record<string, Record<string, unknown>>;
        flow.nodes = [];
        byId.clear();
        for (const raw of (p.nodes as Record<string, unknown>[] | undefined) || []) {
          const id = String(raw.node_id);
          const a = assignments[id] || {};
          const plan = (a.primary_plan || {}) as Record<string, unknown>;
          const node: FlowNode = {
            id,
            title: `Sub-task ${flow.nodes.length + 1}`,
            family: str(raw.family) || "general",
            difficulty: num(raw.difficulty),
            criticality: num(raw.criticality),
            verifier: str(raw.verifier_kind),
            model: str(plan.model_id),
            tier: str(plan.tier),
            costTier: str(a.cost_tier),
            reservedTokens: num(plan.reserved_tokens),
            reservedMicroUsd: num(plan.reserved_micro_usd),
            qLower: num(a.predicted_quality_lower),
            floor: num(a.required_quality_floor),
            fallback: (a.fallback_model_id as string | null | undefined) ?? null,
            state: "waiting",
            attempts: [],
          };
          flow.nodes.push(node);
          byId.set(id, node);
        }
        break;
      }
      case "planned": {
        if (flow.mode !== "bard_sr") {
          const node = single();
          node.model = node.model || str(p.model_id);
          node.tier = node.tier || str(p.tier);
          node.reservedTokens = node.reservedTokens ?? num(p.reserved_tokens);
          node.reservedMicroUsd = node.reservedMicroUsd ?? num(p.reserved_micro_usd);
        }
        break;
      }
      case "dispatch_started": {
        const id = str(p.node_id);
        pointer = (id && byId.get(id)) || (flow.mode === "bard_sr" ? pointer : single());
        if (pointer) {
          pointer.state = pointer.attempts.length ? "repairing" : "running";
          pointer.attempts.push({ model: str(p.model_id) || "unknown model" });
        }
        break;
      }
      case "settled": {
        const att = pointer?.attempts[pointer.attempts.length - 1];
        if (pointer && att) {
          const usage = p.usage as { input_tokens?: number; output_tokens?: number } | null;
          att.latencyMs = num(p.latency_ms);
          att.tokens = usage ? (usage.input_tokens || 0) + (usage.output_tokens || 0) : null;
          att.error = (p.error as string | null) ?? null;
          att.finish = str(p.finish_reason);
          pointer.state = flow.mode === "bard_sr" || flow.mode === "compound" ? "verifying" : (att.error ? "failed" : "done");
        }
        break;
      }
      case "subtask_verified": {
        const node = byId.get(String(p.node_id));
        const att = node?.attempts[node.attempts.length - 1];
        if (node && att) {
          att.state = str(p.state);
          att.confidence = num(p.confidence);
          node.state = p.repair_planned ? "repairing" : "verifying";
        }
        break;
      }
      case "estimated": {
        if (flow.mode !== "bard_sr" && pointer) {
          const att = pointer.attempts[pointer.attempts.length - 1];
          if (att && !att.state) att.state = str(p.validity) || str(p.signal);
          pointer.state = att?.error ? "failed" : "done";
        }
        break;
      }
      case "replanned": {
        const node = (str(p.node_id) && byId.get(String(p.node_id))) || pointer;
        if (node) node.state = "repairing";
        break;
      }
      case "subtask_resolved": {
        const node = byId.get(String(p.node_id));
        if (node) {
          node.state = "done";
          node.resolvedReason = str(p.reason);
        }
        break;
      }
      case "compound_synthesized":
        flow.synthReason = str(p.reason) || "synthesized";
        break;
      case "finished": {
        flow.finished = {
          status: String(p.status),
          stop_reason: String(p.stop_reason),
          elapsed_ms: num(p.elapsed_ms),
        };
        const ok = flow.finished.status === "completed";
        for (const n of flow.nodes) {
          if (n.state === "done") continue;
          if (n.state === "waiting" && !ok) continue;
          n.state = ok ? "done" : "failed";
        }
        break;
      }
    }
  }
  if (!flow.nodes.length && flow.started) single();
  return flow;
}

function activeStage(flow: Flow): number {
  if (flow.finished) return 6;
  const running = flow.nodes.some(n => n.attempts.length);
  if (running) return flow.nodes.every(n => n.state === "done") ? 4 : 3;
  if (flow.mode === "bard_sr" && flow.nodes.length) return 2;
  return flow.started ? 1 : 0;
}

const costLabel: Record<string, string> = { free: "Free", local: "Local", paid: "Paid" };
const stateLabel: Record<NodeState, string> = {
  waiting: "Waiting", running: "Running", verifying: "Checking", repairing: "Repairing", done: "Verified", failed: "Error",
};

function StateIcon({ state }: { state: NodeState }) {
  if (state === "done") return <CheckCircle2 size={14} aria-hidden />;
  if (state === "failed") return <XCircle size={14} aria-hidden />;
  if (state === "repairing") return <Wrench size={14} aria-hidden />;
  if (state === "waiting") return <CircleDashed size={14} aria-hidden />;
  return <Loader2 size={14} className="flow-spin" aria-hidden />;
}

/** Curved SVG Bezier connector with an animated glowing packet traveling along the path. */
function CurvedConnector({
  active,
  color = "#22c55e",
  vertical = false,
}: {
  active: boolean;
  color?: string;
  vertical?: boolean;
}) {
  const pathD = vertical ? "M 20 0 C 20 14, 20 22, 20 36" : "M 0 18 C 18 18, 22 18, 40 18";
  return (
    <div className={`topo-edge ${vertical ? "vertical" : "horizontal"} ${active ? "active" : ""}`} aria-hidden>
      <svg viewBox={vertical ? "0 0 40 36" : "0 0 40 36"} preserveAspectRatio="none">
        <path
          d={pathD}
          fill="none"
          stroke={active ? color : "#334155"}
          strokeWidth="2.2"
          strokeDasharray={active ? "5 4" : undefined}
          className={active ? "topo-edge-flow" : undefined}
        />
        {active && (
          <circle r="3.5" fill={color} className="topo-packet-dot">
            <animateMotion dur="1.15s" repeatCount="indefinite" path={pathD} />
          </circle>
        )}
      </svg>
    </div>
  );
}

/** Fan-out / Fan-in curved SVG connectors between 1 central node and N sub-task lanes. */
function FanSvg({ count, active, direction }: { count: number; active: boolean; direction: "out" | "in" }) {
  const n = Math.max(1, count);
  const h = 44;
  return (
    <div className={`topo-fan ${active ? "active" : ""}`} aria-hidden>
      <svg viewBox={`0 0 100 ${h}`} preserveAspectRatio="none">
        {Array.from({ length: n }).map((_, idx) => {
          const x = n === 1 ? 50 : ((idx + 0.5) / n) * 100;
          const d =
            direction === "out"
              ? `M 50 0 C 50 22, ${x} 22, ${x} ${h}`
              : `M ${x} 0 C ${x} 22, 50 22, 50 ${h}`;
          return (
            <g key={idx}>
              <path
                d={d}
                fill="none"
                stroke={active ? "#22c55e" : "#334155"}
                strokeWidth="1.6"
                strokeDasharray={active ? "4 3" : undefined}
                className={active ? "topo-edge-flow" : undefined}
              />
              {active && (
                <circle r="2.2" fill="#4ade80">
                  <animateMotion dur={`${1.1 + idx * 0.15}s`} repeatCount="indefinite" path={d} />
                </circle>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const pct = (v?: number) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const usd = (micro?: number) => (micro == null ? "—" : micro === 0 ? "$0" : `$${(micro / 1e6).toFixed(5)}`);

export default function FlowVisualizer({
  requestId,
  prompt,
  answer,
  defaultOpen = true,
}: {
  requestId: string;
  prompt: string;
  answer: string | null;
  defaultOpen?: boolean;
}) {
  const [events, setEvents] = useState<TraceEvent[]>([]);
  const [shown, setShown] = useState(0);
  const [live, setLive] = useState(true);
  const [error, setError] = useState("");
  const [zoom, setZoom] = useState(1);
  const seen = useRef(new Set<number>());

  useEffect(() => {
    seen.current = new Set();
    setEvents([]);
    setShown(0);
    setLive(true);
    setError("");
    const add = (list: TraceEvent[]) => {
      const fresh = list.filter(e => !seen.current.has(e.sequence));
      fresh.forEach(e => seen.current.add(e.sequence));
      if (fresh.length) setEvents(prev => [...prev, ...fresh].sort((a, b) => a.sequence - b.sequence));
    };
    const source = new EventSource(`/api/v1/requests/${requestId}/events`);
    source.addEventListener("trace", msg => {
      try {
        add([JSON.parse((msg as MessageEvent).data) as TraceEvent]);
      } catch {
        /* ignore */
      }
    });
    source.addEventListener("complete", () => {
      source.close();
      setLive(false);
    });
    source.onerror = () => {
      source.close();
      setLive(false);
      fetch(`/api/v1/traces/${requestId}`)
        .then(r => r.json())
        .then(d => add((d.events || []) as TraceEvent[]))
        .catch(() => setError("Could not load the execution trace."));
    };
    return () => source.close();
  }, [requestId]);

  useEffect(() => {
    if (shown >= events.length) return;
    const timer = setTimeout(() => setShown(s => s + 1), 170);
    return () => clearTimeout(timer);
  }, [shown, events.length]);

  const flow = useMemo(() => deriveFlow(events.slice(0, shown)), [events, shown]);
  const stage = activeStage(flow);
  const replaying = !live && shown < events.length;
  const complete = Boolean(flow.finished);
  const verified = flow.nodes.filter(n => n.state === "done").length;
  const isSplit = flow.mode === "bard_sr";

  const stageTone = (i: number) => (i < stage ? "done" : i === stage ? "active" : "idle");

  return (
    <details className="topo-panel" open={defaultOpen}>
      <summary>
        <span className="topo-summary-title">
          <GitBranch size={14} aria-hidden />
          Execution Topology &amp; Packet Flow
        </span>
        <span className="topo-legend" aria-hidden>
          <span><i className="topo-dot green" /> Active</span>
          <span><i className="topo-dot amber" /> Running</span>
          <span><i className="topo-dot red" /> Error</span>
        </span>
        <span className={`badge ${complete ? (flow.finished?.status === "completed" ? "success" : "warning") : "purple"}`}>
          {complete ? flow.finished?.status.replaceAll("_", " ") : replaying ? "Replay" : live ? "Live" : "Loading"}
        </span>
      </summary>

      {error && <p className="notice error" role="alert">{error}</p>}

      <ol className="flow-stepper" aria-label="Execution stages">
        {STAGES.map((s, i) => (
          <li key={s} className={stageTone(i)}>
            <span>{i + 1}</span>
            {s}
          </li>
        ))}
      </ol>

      <div className="topo-canvas-wrap">
        <div className="topo-canvas" style={{ transform: `scale(${zoom})`, transformOrigin: "top center" }}>
          {/* 1. Prompt Packet */}
          <div className={`topo-node topo-prompt ${stageTone(0)}`}>
            <div className="topo-node-head">
              <span className="topo-icon green"><MessageSquareText size={15} aria-hidden /></span>
              <strong>Prompt Packet</strong>
              <i className="topo-status-dot green" />
            </div>
            <p className="topo-node-body">{prompt}</p>
          </div>

          <CurvedConnector active={stage >= 1} color="#22c55e" vertical />

          {/* 2. Sub-task Splitter Packet */}
          <div className={`topo-node topo-split ${stageTone(1)}`}>
            <div className="topo-node-head">
              <span className="topo-icon purple"><Sparkles size={15} aria-hidden /></span>
              <strong>
                {isSplit
                  ? `BARD-SR Split (${flow.nodes.length} sub-task${flow.nodes.length === 1 ? "" : "s"})`
                  : "Single-Task Packet"}
              </strong>
              <i className={`topo-status-dot ${stage >= 1 ? "green" : "muted"}`} />
            </div>
            <p className="topo-node-sub">
              {isSplit
                ? `Decomposed via ${flow.source === "local_slm" ? "Local Brain SLM" : "BARD-SR DAG Parser"}${flow.abstain ? ` · stopped: ${flow.abstain.replaceAll("_", " ")}` : ""}`
                : `Policy mode: ${flow.mode.replaceAll("_", " ")}`}
            </p>
          </div>

          <FanSvg count={flow.nodes.length} active={stage >= 2} direction="out" />

          {/* 3. Sub-task -> Model -> Output Lanes */}
          <div className="topo-lanes">
            {flow.nodes.length === 0 && (
              <div className="topo-node idle">
                <p className="topo-node-sub">Waiting for routing plan…</p>
              </div>
            )}
            {flow.nodes.map((n, idx) => {
              const last = n.attempts[n.attempts.length - 1];
              const isRunning = n.state === "running" || n.state === "verifying" || n.state === "repairing";
              const edgeColor =
                n.state === "failed" ? "#ef4444" : isRunning ? "#f59e0b" : "#22c55e";
              const dotClass =
                n.state === "failed"
                  ? "red"
                  : isRunning
                    ? "amber"
                    : n.state === "done"
                      ? "green"
                      : "muted";
              return (
                <div key={n.id} className="topo-lane" style={{ animationDelay: `${idx * 70}ms` }}>
                  {/* Sub-task packet */}
                  <div className={`topo-node topo-subtask ${n.state !== "waiting" ? "active-border" : ""}`}>
                    <div className="topo-node-head">
                      <span className="topo-icon teal"><FileText size={14} aria-hidden /></span>
                      <strong>{n.title}</strong>
                      <i className={`topo-status-dot ${dotClass}`} />
                    </div>
                    <div className="flow-tags">
                      <span className="badge">{n.family}</span>
                      {n.verifier && <span className="badge">{n.verifier.replaceAll("_", " ")}</span>}
                    </div>
                    {(n.difficulty != null || n.criticality != null) && (
                      <p className="topo-node-sub">
                        Diff {pct(n.difficulty)} · Crit {pct(n.criticality)}
                      </p>
                    )}
                  </div>

                  <CurvedConnector active={Boolean(n.model)} color={edgeColor} />

                  {/* Target Model Node */}
                  <div className={`topo-node topo-model ${isRunning ? "glow-amber" : n.state === "done" ? "glow-green" : n.state === "failed" ? "glow-red" : ""}`}>
                    <div className="topo-node-head">
                      <span className="topo-icon amber"><Cpu size={14} aria-hidden /></span>
                      <strong className="mono">{n.model || "Selecting model…"}</strong>
                      <i className={`topo-status-dot ${dotClass}`} />
                    </div>
                    <div className="flow-tags">
                      {n.costTier && (
                        <span className={`badge cost-${n.costTier}`}>
                          {costLabel[n.costTier] || n.costTier}
                        </span>
                      )}
                      {n.tier && <span className="badge">{n.tier}</span>}
                    </div>
                    <p className="topo-node-sub">
                      {n.reservedTokens ?? "—"} tok · {usd(n.reservedMicroUsd)}
                      {n.qLower != null && <> · est ≥{pct(n.qLower)}</>}
                    </p>
                    {n.fallback && <p className="topo-node-sub">Backup: {n.fallback}</p>}
                  </div>

                  <CurvedConnector active={n.attempts.length > 0} color={edgeColor} />

                  {/* Result & Verification Node */}
                  <div className={`topo-node topo-result state-${n.state}`}>
                    <div className="topo-node-head">
                      <StateIcon state={n.state} />
                      <strong>{stateLabel[n.state]}</strong>
                      <i className={`topo-status-dot ${dotClass}`} />
                    </div>
                    {n.attempts.length === 0 ? (
                      <p className="topo-node-sub">Queued for dispatch</p>
                    ) : (
                      n.attempts.map((a, i) => (
                        <p key={i} className="topo-node-sub">
                          {i === 0 ? "Try" : "Repair"} {i + 1}:{" "}
                          <strong>{a.state ? a.state.replaceAll("_", " ") : "running"}</strong>
                          {a.latencyMs != null && <> · {Math.round(a.latencyMs)} ms</>}
                          {a.tokens != null && <> · {a.tokens} tok</>}
                        </p>
                      ))
                    )}
                    {last?.finish === "length" && (
                      <p className="topo-node-sub">Hit output token cap</p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          <FanSvg count={flow.nodes.length} active={stage >= 4} direction="in" />

          {/* 4. Rearrange & Combine Node */}
          <div className={`topo-node topo-merge ${stageTone(4)}`}>
            <div className="topo-node-head">
              <span className="topo-icon purple"><Combine size={15} aria-hidden /></span>
              <strong>Rearrange &amp; Harm-Free Synthesis (Φ_synth)</strong>
              <i className={`topo-status-dot ${stage >= 4 ? "green" : "muted"}`} />
            </div>
            <p className="topo-node-sub">
              {isSplit
                ? `${verified}/${flow.nodes.length} sub-tasks verified & merged in topological order.`
                : flow.synthReason
                  ? `Selected: ${flow.synthReason.replaceAll("_", " ")}`
                  : "Single output verified."}
            </p>
          </div>

          <CurvedConnector active={complete} color={flow.finished?.status === "completed" ? "#22c55e" : "#ef4444"} vertical />

          {/* 5. Final Output Packet */}
          <div className={`topo-node topo-output ${complete ? (flow.finished?.status === "completed" ? "glow-green" : "glow-red") : "idle"}`}>
            <div className="topo-node-head">
              <span className="topo-icon green"><ShieldCheck size={15} aria-hidden /></span>
              <strong>Final Output Packet</strong>
              <i className={`topo-status-dot ${complete ? (flow.finished?.status === "completed" ? "green" : "red") : "muted"}`} />
            </div>
            {complete ? (
              <>
                <p className="topo-node-sub">
                  {flow.finished?.status.replaceAll("_", " ")} · {flow.finished?.stop_reason.replaceAll("_", " ")}
                  {flow.finished?.elapsed_ms != null && <> · {Math.round(flow.finished.elapsed_ms)} ms</>}
                </p>
                {answer && <p className="topo-answer">{answer}</p>}
              </>
            ) : (
              <p className="topo-node-sub">Waiting for final output…</p>
            )}
          </div>
        </div>

        {/* Zoom controls matching topology canvas */}
        <div className="topo-zoom-controls" aria-label="Zoom controls">
          <button type="button" title="Zoom in" onClick={() => setZoom(z => Math.min(1.25, Number((z + 0.1).toFixed(2))))}>
            <Plus size={13} />
          </button>
          <button type="button" title="Zoom out" onClick={() => setZoom(z => Math.max(0.7, Number((z - 0.1).toFixed(2))))}>
            <Minus size={13} />
          </button>
          <button type="button" title="Reset zoom" onClick={() => setZoom(1)}>
            <Maximize2 size={12} />
          </button>
        </div>
      </div>

      <div className="flow-footer">
        <span className="small-copy">
          Live packet topology from trace events (sub-task text stays private outside traces).
        </span>
        {!live && events.length > 0 && (
          <button type="button" className="button secondary small" onClick={() => setShown(0)}>
            <RotateCcw size={13} aria-hidden /> Replay animation
          </button>
        )}
      </div>
    </details>
  );
}
