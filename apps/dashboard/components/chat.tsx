"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowUp, Check, Copy, MessageSquare, Plus, SlidersHorizontal, Sparkles } from "lucide-react";
import { api, errorText, Model, Result, usd, startingRoute } from "../lib/api";
import AllowanceMeter from "./allowance-meter";
import CompoundWorkflow from "./compound-workflow";
import LocalCompanion from "./local-companion";
import MarkdownView from "./markdown";
import { ChatPacketCanvas } from "./packet-canvas";
import FlowVisualizer from "./flow-visualizer";

type ProviderScope = "local" | "zero_price" | "cloud_and_local";
type Options = { history_pairs?: number; provider_scope?: ProviderScope; mode: "mock" | "live"; policy?: string; routing_priority: string; max_cost_usd?: string; max_model_calls: number; max_latency_ms?: number; wrap_up?: boolean; escalate_on_low_confidence?: boolean };
type Turn = { id: string; content: string; status: string; request_id: string | null; result: Result | null;
  omitted_turns: number; body: { model: string; max_tokens: number; computeflow: Options;
    messages?: { content: string | { type: string; image_url?: { url: string } | null }[] | null }[] } };
type Conversation = { id: string; revision: number; turns: Turn[]; created_at: string };
type Summary = Pick<Conversation, "id" | "created_at"> & { title?: string | null; turn_count?: number };


function providerMessage(code: string) {
  const messages: Record<string,string> = {
    provider_http_404: "The provider could not find this model endpoint. Check the complete model ID in Connections or select a different Target model in Options.",
    provider_auth_rejected: "The provider rejected this API key. Check or replace the credential in Connections.",
    provider_permission_denied: "The provider knows this API key, but the key has no permission for this model or request. Check the key's permissions and project on the provider's site.",
    cache_write_price_missing: "The answer arrived, but the provider billed cache writes and this model has no cache-write price. Its cost stays held as unknown. Enter the price in Connections, then settle this turn with its real cost.",
    provider_rate_limited: "The provider's rate limit or free quota was reached. Check your account limits before another attempt; this call is not automatically retried.",
    provider_stream_incomplete: "The provider's reply was cut off before its final usage report, so OpenFlow did not keep the partial answer. Usage is unknown and its reservation is held.",
    provider_stream_error: "The provider reported an error partway through its reply, so OpenFlow did not keep the partial answer. Usage is unknown and its reservation is held.",
    unsupported_provider_response: "The provider stopped without a usable answer, for example because of its own safety filter.",
    provider_timeout_usage_unknown: "The provider timed out and usage is unknown. The reservation is retained; inspect the request before retrying.",
    provider_unreachable: "The provider could not be reached, so nothing was sent and nothing was charged. Check your connection, or start the local model, and try again.",
    provider_configuration_unavailable: "The saved provider or credential is unavailable. Check Connections and the local server's credential vault.",
    provider_model_substitution_unverified: "The provider returned a different model identity. The response was stopped rather than accepting an unverified substitution.",
    provider_prompt_too_long: "This message and its history are longer than the local model can read. Shorten the history or choose a model with a larger context.",
    provider_prompt_truncated: "The local runtime truncated the prompt below its expected token length, so OpenFlow stopped rather than returning a partial-context answer. Shorten history or choose a larger-context model.",
  };
  return messages[code] || `Provider request failed (${code}). Inspect the saved request for details.`;
}

const isPending = (turn: Turn) => !turn.result && turn.status !== "failed";

/** Images saved with a turn; a retry must send the same content as the original. */
function turnImages(turn: Turn) {
  const last = turn.body.messages?.at(-1)?.content;
  return Array.isArray(last) ? last.flatMap(part => part.image_url ? [part.image_url.url] : []) : [];
}

function turnCost(result: Result) {
  if (result.budget.model_calls === 0) return "No model charge";
  if (result.cost_micro_usd == null || result.cost_basis === "unknown") return "Cost unresolved";
  const basis = result.cost_basis === "provider_reported" ? "Provider reported" : "Estimated API cost";
  return `${basis} ${usd(result.cost_micro_usd)}`;
}

function conversationCosts(turns: Turn[]) {
  const totals = { reported: 0, estimated: 0, unresolved: 0, hasReported: false, hasEstimated: false };
  for (const turn of turns) {
    const result = turn.result;
    if (turn.body.computeflow.mode !== "live" || result?.synthetic) continue;
    if (result?.budget.model_calls === 0) continue;
    if (result?.cost_micro_usd == null || result.cost_basis === "unknown") {
      totals.unresolved++;
    } else if (result.cost_basis === "provider_reported") {
      totals.reported += result.cost_micro_usd;
      totals.hasReported = true;
    } else {
      totals.estimated += result.cost_micro_usd;
      totals.hasEstimated = true;
    }
  }
  return totals;
}

const QUICK_STARTERS = [
  {
    label: "Write & verify Python code",
    prompt: "Write Python def binary_search(nums, target) that returns the index or -1, with an example.",
  },
  {
    label: "Explain a topic clearly",
    prompt: "Explain how transformer attention works in simple terms with one everyday analogy.",
  },
  {
    label: "Solve math step by step",
    prompt: "A bakery bakes 48 loaves in the morning and 36 in the afternoon. If each box holds 12 loaves, how many full boxes is that? Show each step.",
  },
  {
    label: "Draft an email summary",
    prompt: "Draft a concise, polite update email summarizing today's progress on latency and cost reduction.",
  },
];

/** The routing picture is drawn only when opened, so long chats stay light. */
function RouteDetails({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details className="chat-receipt" onToggle={e => setOpen(e.currentTarget.open)}><summary>How this was routed</summary>{open && <div className="chat-packet-compact">{children}</div>}</details>;
}

function ConversationChat({onBusyChange,viewPicker}:{onBusyChange?:(busy:boolean)=>void;viewPicker:React.ReactNode}) {
  const [list, setList] = useState<Summary[]>([]);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [content, setContent] = useState("");
  const [mode, setMode] = useState<"mock" | "live">("mock");
  const [policy, setPolicy] = useState("computeflow-v0");
  const [selectedModel, setSelectedModel] = useState("computeflow/auto");
  const [modelsList, setModelsList] = useState<Model[]>([]);
  const [priority, setPriority] = useState("cost");
  const [cap, setCap] = useState("0");
  const [providerScope, setProviderScope] = useState<ProviderScope>("local");
  const [tokens, setTokens] = useState(2048);
  const [compactHistory, setCompactHistory] = useState(true);
  const [streamLive, setStreamLive] = useState(true);
  const [wrapUp, setWrapUp] = useState(false);
  const [escalateLowConfidence, setEscalateLowConfidence] = useState(false);
  const [meterKey, setMeterKey] = useState(0);
  const [streamingText, setStreamingText] = useState("");
  const [attachedImages, setAttachedImages] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  // Until the first model list arrives, a message would go to the demo instead of the user's model.
  const [modelsReady, setModelsReady] = useState(false);
  const [connectingLocal, setConnectingLocal] = useState(false);
  const [copiedId, setCopiedId] = useState("");
  const [error, setError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const selected = useRef<string | null>(null);
  const modeTouched = useRef(false);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const pending = conversation?.turns.find(isPending);
  const costs = conversationCosts(conversation?.turns ?? []);
  const eligibleModels = modelsList.filter(model => {
    if (!model.enabled || model.synthetic !== (mode === "mock")) return false;
    if (mode === "mock" || providerScope === "cloud_and_local") return true;
    if (providerScope === "local") return model.local;
    return model.input_micro_usd_per_1k === 0 && model.output_micro_usd_per_1k === 0;
  });
  const modelName = (id?: string) => modelsList.find(m => m.id === id)?.provider_model_id || id || "Auto";
  const needsPaidCap = mode === "live" && providerScope === "cloud_and_local";
  const selectedModelObj = selectedModel === "computeflow/auto"
    ? undefined
    : eligibleModels.find(m => m.id === selectedModel);
  const activeLocalModels = selectedModelObj
    ? (selectedModelObj.local ? [selectedModelObj] : [])
    : eligibleModels.filter(m => m.local);
  const completedPairs = (conversation?.turns ?? []).filter(
    t => t.result?.status === "completed" && !!t.result.answer,
  );
  const includedPairs = completedPairs.slice(-(compactHistory ? 4 : 12));
  const historyChars = includedPairs.reduce(
    (acc, t) => acc + t.content.length + (t.result?.answer?.length ?? 0),
    0,
  );
  const approxPromptTokens = Math.ceil((content.length + historyChars + 320) / 3.5) + attachedImages.length * 512;
  const approxTotalTokens = approxPromptTokens + tokens;
  const minLocalContext = activeLocalModels.length
    ? Math.min(...activeLocalModels.map(m => m.context_limit))
    : 0;
  const localContextWarning = mode === "live" && activeLocalModels.length > 0
    ? (attachedImages.length > 0 && approxPromptTokens > 4096
        ? `Context warning (~${approxPromptTokens.toLocaleString()} input tokens): multimodal turns on local Ollama use the /v1 endpoint (4,096-token window) and fail closed if truncated.`
        : (minLocalContext > 0 && approxTotalTokens > minLocalContext
            ? `Context warning (~${approxTotalTokens.toLocaleString()} total tokens): exceeds the local model context limit (${minLocalContext.toLocaleString()} tokens). Enable Compact history, lower the output cap, or pick a larger-context model.`
            : (approxPromptTokens > 4096
                ? `Long local context (~${approxPromptTokens.toLocaleString()} input tokens): OpenFlow sizes native Ollama num_ctx above its 4,096-token /v1 default and stops on silent truncation.`
                : "")))
    : "";
  useEffect(()=>{onBusyChange?.(busy||!!pending);},[busy,Boolean(pending),onBusyChange]);

  async function refreshModels() {
    try {
      const d = await api<{ models: Model[] }>("/v1/models");
      setModelsList(d.models);
      const start = modeTouched.current ? null : await startingRoute(d.models);
      if (start && !modeTouched.current) {
        setMode("live");
        setProviderScope(start.scope);
        setCap(start.cap);
        setTokens(prev => (prev < 2048 ? 2048 : prev));
      }
    } catch { /* optional */ } finally { setModelsReady(true); }
  }
  async function connectLocalQuick() {
    setConnectingLocal(true); setError("");
    try {
      const res = await api<{ runtimes: Array<{ kind: string; name: string; base_url: string; status: string; models: unknown[] }> }>("/v1/local-llms/discover");
      const active = res.runtimes.find(r => r.status === "running" && r.models.length > 0);
      if (!active) {
        setError("No running Ollama (127.0.0.1:11434) or LM Studio (127.0.0.1:1234) server found. Start one locally or add a cloud key in Connections.");
        return;
      }
      const { providers } = await api<{ providers: Array<{ local: boolean; enabled: boolean; base_url: string }> }>("/v1/providers");
      if (!providers.some(provider => provider.local && provider.enabled && provider.base_url === active.base_url)) {
        await api("/v1/providers", { name: active.name, kind: active.kind, base_url: active.base_url, models: active.models });
      }
      modeTouched.current = true;
      setMode("live");
      setProviderScope("local");
      setSelectedModel("computeflow/auto");
      await refreshModels();
    } catch (e) { setError((e as Error).message); }
    finally { setConnectingLocal(false); }
  }
  async function startQuickStarter(text: string) {
    setContent(text);
    composerRef.current?.focus();
  }
  async function copyAnswer(id: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId(prev => prev === id ? "" : prev), 1500);
    } catch { /* clipboard optional */ }
  }

  async function refreshList() {
    setList((await api<{ conversations: Summary[] }>("/v1/conversations")).conversations);
  }
  async function open(id: string) {
    selected.current = id;
    setConfirmDelete(false); setError("");
    const data = await api<Conversation>(`/v1/conversations/${id}`);
    if (selected.current === id) setConversation(data);
  }
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("starter") === "1") setContent(QUICK_STARTERS[1].prompt);
    void refreshList().catch(e => setError(e.message));
    void refreshModels();
  }, []);
  useEffect(() => {
    if (!conversation || (!busy && !pending)) return;
    const id = conversation.id;
    const timer = setInterval(() => { void api<Conversation>(`/v1/conversations/${id}`).then(data => {
      if (selected.current !== id) return;
      setConversation(current => {
        if (current?.id !== id) return current;
        if (data.revision < current.revision) return current;
        if (data.revision === current.revision && data.turns.some((turn, index) =>
          !turn.result && current.turns[index]?.result)) return current;
        return data;
      });
    }).catch(e => setError(e.message)); }, 750);
    return () => clearInterval(timer);
  }, [conversation?.id, busy, Boolean(pending)]);

  async function send(retry?: Turn) {
    if (busy || !modelsReady) return;
    if (!retry && needsPaidCap && (!Number.isFinite(Number(cap)) || Number(cap) <= 0)) {
      setError("Set a positive USD cap to use cloud and local models together.");
      return;
    }
    const originalContent = retry?.content || content;
    if (!retry && !originalContent.trim()) return;
    setBusy(true); setError(""); setStreamingText("");
    let activeConv = conversation;
    try {
      if (!activeConv) {
        activeConv = await api<Conversation>("/v1/conversations", {});
        selected.current = activeConv.id;
        setConversation(activeConv);
        setConfirmDelete(false);
      }
      const id = activeConv.id;
      const body = retry ? { turn_id: retry.id, revision: activeConv.turns.indexOf(retry),
        content: retry.content, ...(turnImages(retry).length > 0 ? { images: turnImages(retry) } : {}), model: retry.body.model, max_tokens: retry.body.max_tokens,
        computeflow: retry.body.computeflow } : {
        turn_id: crypto.randomUUID(), revision: activeConv.revision, content: originalContent,
        ...(attachedImages.length > 0 ? { images: attachedImages } : {}),
        model: selectedModel,
        max_tokens: tokens, computeflow: { mode, policy, routing_priority: priority,
          max_model_calls: policy === "bard-sr-v1" ? 6 : (escalateLowConfidence || policy.startsWith("compound-") || policy === "openflow-v1.1") ? 2 : 1,
          max_latency_ms: mode === "live" ? 120000 : 30000,
          ...(compactHistory ? { history_pairs: 4 } : {}),
          ...(mode === "live" ? { max_cost_usd: needsPaidCap ? cap : "0", provider_scope: providerScope } : {}),
          ...(mode === "live" && wrapUp ? { wrap_up: true } : {}),
          ...(escalateLowConfidence ? { escalate_on_low_confidence: true } : {}) },
      };
      const useStream = !retry && mode === "live" && streamLive;
      if (useStream) {
        const resp = await fetch(`/api/v1/conversations/${id}/turns/stream`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (!resp.ok || !resp.body) {
          const errData = await resp.json().catch(() => ({ detail: `Streaming error (${resp.status})` }));
          throw new Error(errorText(errData.detail));
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buf = "";
        let eventName = "";
        let finalConv: Conversation | null = null;
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });
          const lines = buf.split("\n");
          buf = lines.pop() || "";
          for (const rawLine of lines) {
            const line = rawLine.trim();
            if (line.startsWith("event:")) {
              eventName = line.slice(6).trim();
            } else if (line.startsWith("data:")) {
              const payload = JSON.parse(line.slice(5).trim());
              if (eventName === "delta" && typeof payload.content === "string") {
                setStreamingText(prev => prev + payload.content);
              } else if (eventName === "done") {
                finalConv = payload as Conversation;
              }
            }
          }
        }
        if (finalConv && selected.current === id) {
          setConversation(finalConv); setContent(""); setAttachedImages([]);
        } else {
          await open(id); setContent(""); setAttachedImages([]);
        }
        await refreshList();
      } else {
        const data = await api<Conversation>(`/v1/conversations/${id}/turns`, body);
        if (selected.current === id) { setConversation(data); setContent(""); setAttachedImages([]); }
        await refreshList();
      }
    } catch (e) {
      setError((e as Error).message);
      // Recover the durable turn after a lost response; never automatically resend.
      if (activeConv) {
        try { await open(activeConv.id); } catch { /* Original error remains visible. */ }
      }
      setError((e as Error).message); setContent(originalContent);
    } finally { setStreamingText(""); setBusy(false); setMeterKey(k => k + 1); }
  }
  const recentTitled = list.filter(c => c.title).slice(0, 6);
  return <div className="chat-workspace">
    {error && <div className="notice error" role="alert">{error}</div>}
    <div className="chat-toolbar">
      <label><span className="sr-only">Conversation</span><select aria-label="Conversation" value={conversation?.id || ""} disabled={busy}
        onChange={e => { if (e.target.value) void open(e.target.value).catch(e => setError(e.message)); else { selected.current = null; setConversation(null); } }}>
        <option value="">{list.length ? `Saved chats (${list.length})` : "No saved chats yet"}</option>{list.map((c, index) => <option key={c.id} value={c.id}>{c.title ? `${c.title} (${c.turn_count || 1})` : `Chat ${list.length - index} · ${new Date(c.created_at).toLocaleDateString()} ${new Date(c.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`}</option>)}
      </select></label>
      {viewPicker}
      <button className="button secondary" aria-label="New conversation" disabled={busy} onClick={async () => {
        setBusy(true);
        try {
          const data = await api<Conversation>("/v1/conversations", {});
          selected.current = data.id;
          setConversation(data);
          setContent("");
          setError("");
          setConfirmDelete(false);
          await refreshList();
        } catch (e) {
          setError((e as Error).message);
        } finally {
          setBusy(false);
          requestAnimationFrame(() => composerRef.current?.focus());
        }
      }}><Plus size={16} />New chat</button>
    </div>
    {recentTitled.length > 0 && <div className="chat-recent-strip" aria-label="Recent conversations">
      {recentTitled.map(c => <button type="button" key={c.id} disabled={busy} className={`chat-thread-pill ${conversation?.id === c.id ? "active" : ""}`} onClick={() => void open(c.id).catch(e => setError(e.message))}>
        <MessageSquare size={12} /><span>{c.title}</span>
      </button>)}
    </div>}
    {!conversation ? <section className="chat-welcome"><h2>What would you like to work on?</h2><div className="quick-starters">{QUICK_STARTERS.map(s => <button type="button" key={s.label} className="starter-chip" onClick={() => void startQuickStarter(s.prompt)}><Sparkles size={13} />{s.label}</button>)}</div></section> : (
      <section className="chat-history" aria-label="Conversation history" aria-live="polite">
        {(costs.hasReported || costs.hasEstimated || costs.unresolved > 0) && (
          <p className="small-copy">Conversation API costs
            {costs.hasReported && <> · Provider reported {usd(costs.reported)}</>}
            {costs.hasEstimated && <> · Estimated {usd(costs.estimated)}</>}
            {costs.unresolved > 0 && <> · {costs.unresolved} unresolved</>}
          </p>
        )}
        {!conversation.turns.length && <div className="chat-welcome"><h2>What would you like to work on?</h2><div className="quick-starters">{QUICK_STARTERS.map(s => <button type="button" key={s.label} className="starter-chip" onClick={() => void startQuickStarter(s.prompt)}><Sparkles size={13} />{s.label}</button>)}</div></div>}
        {conversation.turns.map(t => <article key={t.id} className="chat-turn">
          <div className="chat-message user-message"><strong>You</strong><p>{t.content}</p></div>
          <div className="chat-message assistant-message">
            <div className="chat-answer-head"><strong>{t.result?.synthetic ? "Demo response" : "Assistant"}</strong>
              {t.result?.answer && <button type="button" className="copy-btn" onClick={() => void copyAnswer(t.id, t.result?.answer || "")}>{copiedId === t.id ? <><Check size={12} />Copied</> : <><Copy size={12} />Copy answer</>}</button>}
            </div>
            {t.result?.synthetic ? <><p>Your message was saved. This is a demo, so no language model was called.</p><p className="small-copy">Choose a connected model to get a generated answer.</p></> : t.result?.status === "provider_failed" ? <p className="notice error" role="status">Provider call failed on {t.result.final_plan?.model_id || t.result.initial_plan?.model_id || "model"} ({t.result.stop_reason.replaceAll("_", " ")}). Check your API key / model ID in Connections, or pick another model in Options.</p> : t.result?.answer ? <MarkdownView text={t.result.answer} /> : <p>{t.result ? "No answer returned." : isPending(t) ? "Thinking and checking your response…" : "This message was interrupted before an answer was saved. Its usage is unknown. You can send it again as a new message."}</p>}
            {t.result?.stop_reason.startsWith("insufficient_budget_for_quality_floor") && <p className="notice" role="status">This experimental BARD-SR policy could not meet its configured quality floor, so no model was called. Choose Single-call adaptive in Options, or Compound chat above for model-planned subtasks.</p>}
            {t.result?.provider_error && <p className="notice error" role="alert">{providerMessage(t.result.provider_error)}</p>}
            {t.result && t.result.status !== "provider_failed" && !t.result.answer && t.result.final_plan && !t.result.provider_error && <p className="notice">No final text was returned. Check the output cap and request receipt; a reasoning model can exhaust its allowance before answering.</p>}
            {t.result && !t.result.synthetic && t.result.status === "completed" && (() => {
              const verSig = t.result.evaluations?.[t.result.evaluations.length - 1]?.signal;
              return <div className="chips">
                <span className="badge">{modelName(t.result.final_plan?.model_id || t.result.initial_plan?.model_id)}</span>
                <span className="badge">{t.result.budget.model_calls} call(s)</span>
                {verSig && <span className="badge">{verSig}</span>}
                <span className="badge">{turnCost(t.result)}</span>
              </div>;
            })()}
            {t.result?.stop_reason === "no_feasible_plan" && <p className="notice" role="status">
              No model fits this turn’s limits. Try a smaller output cap, a compatible model, or a different USD cap.
            </p>}
            {t.result && !t.result.usage && <p className="notice" role="status">Usage is unknown. Check the request details before continuing.</p>}
            {t.omitted_turns > 0 && <p className="notice" role="status">{t.omitted_turns} earlier turns were left out of this model’s context. They remain saved here.</p>}
            <details className="chat-receipt"><summary>Usage and details</summary>
              <p className="small-copy">{t.status.replaceAll("_", " ")} · {t.result?.synthetic ? "Synthetic" : t.result ? "Provider" : "Pending"}
                {t.result && <> · {t.result.final_plan?.model_id || t.result.initial_plan?.model_id || "No model dispatched"}
                  {" · "}{t.result.usage ? `${t.result.usage.input_tokens + t.result.usage.output_tokens} tokens` : "Usage unknown"}
                  {" · "}{t.result.synthetic ? usd(t.result.cost_micro_usd) : turnCost(t.result)} · {t.result.elapsed_ms} ms</>}
              </p>
              {t.result && <p className="small-copy">Selection: {t.result.final_plan?.selection_basis || t.result.initial_plan?.selection_basis || "No feasible plan"}. Stop: {t.result.stop_reason}.</p>}
              {t.result?.synthetic && <pre className="json">{t.result.answer || "No answer returned."}</pre>}
              {t.request_id && <Link className="text-link" href={`/requests/${t.request_id}`}>Inspect saved request</Link>}
            </details>
            {t.request_id && <details className="chat-receipt"><summary>Full trace</summary><FlowVisualizer requestId={t.request_id} prompt={t.content} answer={t.result?.answer ?? null} defaultOpen={false} /></details>}
            {t.request_id && <RouteDetails><ChatPacketCanvas requestId={t.request_id} prompt={t.content} answer={t.result?.answer||null} pending={isPending(t)} synthetic={t.body.computeflow.mode==="mock"} /></RouteDetails>}
            {isPending(t) && <div className="button-row"><button className="button secondary" disabled={busy} onClick={() => void send(t)}>Recover original turn</button>
              {t.request_id && <button className="button secondary" onClick={() => {
                void api(`/v1/requests/${t.request_id}/cancel`, {}).catch(e => setError(e.message));
              }}>Cancel request</button>}
            </div>}
          </div>
        </article>)}
        {busy && streamingText && <article className="chat-turn">
          <div className="chat-message assistant-message">
            <div className="chat-answer-head"><strong>Assistant (streaming live…)</strong></div>
            <MarkdownView text={streamingText} />
          </div>
        </article>}
      </section>
    )}
    <form className="chat-composer" onSubmit={e => { e.preventDefault(); void send(); }}>
      <label className="chat-message-label"><span className="sr-only">Message</span><textarea aria-label="Message" ref={composerRef} rows={3} placeholder="Ask anything" maxLength={16000} value={content} disabled={busy || !!pending} onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && content.trim() && !busy && !pending) { e.preventDefault(); void send(); } }} onChange={e => setContent(e.target.value)} required /></label>
      {attachedImages.length > 0 && <div className="chips">{attachedImages.map((_, i) => <span className="badge" key={i}>Image {i + 1} attached <button type="button" onClick={() => setAttachedImages(prev => prev.filter((_, idx) => idx !== i))}>×</button></span>)}</div>}
      <div className="chat-composer-actions"><label><span className="sr-only">Where to run</span><select aria-label="Where to run" value={mode === "mock" ? "demo" : providerScope} disabled={busy || !!pending} onChange={e => {
          modeTouched.current = true; setSelectedModel("computeflow/auto");
          if (e.target.value === "demo") { setMode("mock"); return; }
          setMode("live"); setProviderScope(e.target.value as ProviderScope);
          if (tokens < 2048) setTokens(2048);
        }}>
          <option value="local">On this computer</option>
          <option value="zero_price">Local and free APIs</option>
          <option value="cloud_and_local">Local and cloud APIs</option>
          <option value="demo">Demo, no model</option>
        </select></label>
        <label><span className="sr-only">Target model</span><select aria-label="Target model" value={selectedModel} disabled={busy || !!pending} onChange={e => setSelectedModel(e.target.value)}><option value="computeflow/auto">Auto</option>{eligibleModels.map(m => <option key={m.id} value={m.id}>{m.provider_model_id || m.id}</option>)}</select></label>
        {needsPaidCap && <label className="chat-cap">Limit, USD<input aria-label="USD cap per turn" type="number" min="0.000001" step="0.000001" required value={cap} disabled={busy || !!pending} onChange={e => setCap(e.target.value)} /></label>}
        <button className="button primary" aria-label="Send message" disabled={busy || !modelsReady || !!pending || !content.trim()} type="submit"><ArrowUp size={16} />{busy ? "Sending…" : "Send"}</button>
      </div>
      {localContextWarning && <p className="notice" role="status">{localContextWarning}</p>}
      {mode === "mock" ? <p className="chat-mode-note">Demo mode saves messages without calling a language model.{" "}
        <button type="button" className="button secondary small" disabled={connectingLocal || busy}
          onClick={() => void connectLocalQuick()}>{connectingLocal ? "Connecting…" : "Find local models"}</button>{" "}
        <Link className="text-link" href="/providers">Connect an API</Link></p> : (
        <p className="chat-mode-note">
          {!eligibleModels.length && "No models are connected for this choice."}
          {providerScope === "zero_price" && " Selected cloud providers receive your context. Confirm the API project's free quota before sending."}
          {providerScope === "cloud_and_local" && " Selected cloud providers receive your context. The limit uses the prices you entered."}
          {!eligibleModels.length && <>{" "}<Link className="text-link" href="/providers">Open Connections</Link>
            {providerScope === "local" && <>{" "}<button type="button" className="button secondary small" disabled={connectingLocal || busy}
              onClick={() => void connectLocalQuick()}>{connectingLocal ? "Connecting…" : "Find local models"}</button></>}</>}
        </p>
      )}
      {needsPaidCap && <AllowanceMeter refreshKey={meterKey} />}
      <details className="chat-options"><summary><SlidersHorizontal size={14} />Options</summary>
      <div className="mode-pills" role="group" aria-label="Smart routing preset">
        <button type="button" disabled={busy || !!pending} aria-pressed={policy === "computeflow-v0" && priority === "cost" && selectedModel === "computeflow/auto" && !escalateLowConfidence}
          className={`mode-pill ${policy === "computeflow-v0" && priority === "cost" && selectedModel === "computeflow/auto" && !escalateLowConfidence ? "active" : ""}`}
          onClick={() => { setPolicy("computeflow-v0"); setPriority("cost"); setSelectedModel("computeflow/auto"); setEscalateLowConfidence(false); }}>Daily · One call</button>
        <button type="button" disabled={busy || !!pending} className={`mode-pill ${policy === "openflow-v1.1" && priority === "balanced" ? "active" : ""}`} onClick={() => { setPolicy("openflow-v1.1"); setPriority("balanced"); }}>Verify &amp; adapt</button>
        <button type="button" disabled={busy || !!pending} className={`mode-pill ${policy === "compound-v3-mlp" && priority === "quality" ? "active" : ""}`} onClick={() => { setPolicy("compound-v3-mlp"); setPriority("quality"); }}>Higher tier first</button>
      </div>
      {policy === "computeflow-v0" && priority === "cost" && selectedModel === "computeflow/auto" && !escalateLowConfidence &&
        <p className="small-copy">Daily picks the lowest estimated-cost model that fits the turn and its limits.</p>}
      {mode === "live" && eligibleModels.length > 1 && <label className="task-check">
        <input type="checkbox" checked={escalateLowConfidence} disabled={busy || !!pending}
          onChange={e => setEscalateLowConfidence(e.target.checked)} />
        Escalate on low confidence (allow a second call to a stronger eligible model within this turn&apos;s cap)
      </label>}
        <div className="form-grid">
        <label>Routing policy<select value={policy} disabled={busy || !!pending} onChange={e => setPolicy(e.target.value)}>
          <option value="computeflow-v0">Single-call adaptive</option>
          <option value="openflow-v1.1">OpenFlow v1.1 · Auto (6D gate + r3 MLP)</option>
          <option value="compound-v3-mlp">OpenFlow v1.1 · r3 MLP (verify + escalate)</option>
          <option value="compound-v3-gbdt">OpenFlow v1.1 · r3 GBDT (verify + escalate)</option>
          <option value="compound-v3-logistic">OpenFlow v1.1 · r3 Logistic (verify + escalate)</option>
          <option value="compound-v2-gbdt">OpenFlow v2 · GBDT (legacy)</option>
          <option value="compound-v2-mlp">OpenFlow v2 · MLP (legacy)</option>
          <option value="compound-v2-logistic">OpenFlow v2 · Logistic (legacy)</option>
          <option value="compound-v1">OpenFlow v1 · Heuristic micro-route</option>
          <option value="bard-sr-v1">Experimental BARD-SR · may abstain</option>
        </select></label>
        <label>Routing preference<select value={priority} disabled={busy || !!pending} onChange={e => setPriority(e.target.value)}><option value="balanced">Balanced</option><option value="cost">Lower estimated cost</option><option value="speed">Observed speed / cost fallback</option><option value="quality">Higher tier first</option></select></label>
        <label>Output token cap<input type="number" min={1} max={32768} required value={tokens} disabled={busy || !!pending} onChange={e => setTokens(Number(e.target.value))} /></label>
        <label><input type="checkbox" checked={compactHistory} disabled={busy || !!pending}
          onChange={e => setCompactHistory(e.target.checked)} /> Compact history (up to 4 exchanges)</label>
        {mode === "live" && <label><input type="checkbox" checked={wrapUp} disabled={busy || !!pending}
          onChange={e => setWrapUp(e.target.checked)} /> Wrap-up turn (may use the allowance&apos;s final-answer reserve)</label>}
        <label><input type="checkbox" checked={streamLive} disabled={busy || !!pending} onChange={e => setStreamLive(e.target.checked)} /> Stream tokens live</label>
        <label>Attach vision image (optional)<input type="file" accept="image/png,image/jpeg,image/webp,image/gif" disabled={busy || !!pending || attachedImages.length >= 4} onChange={e => {
          const file = e.target.files?.[0];
          if (!file) return;
          if (file.size > 1_500_000) { setError("Image exceeds 1.5 MB limit."); return; }
          const reader = new FileReader();
          reader.onload = () => { if (typeof reader.result === "string") setAttachedImages(prev => [...prev, reader.result as string]); };
          reader.readAsDataURL(file);
          e.target.value = "";
        }} /></label>
      </div><p className="small-copy">Routing uses estimates; general chat quality has not been validated (v1.1 validates math, coding, extraction, and MC reasoning). Experimental BARD-SR may abstain at its quality gate. Compact history sends up to four recent successful exchanges. Turn it off for longer context. All saved turns remain visible.</p></details>
    </form>
    {conversation && <details className="chat-controls"><summary>History and privacy</summary><p className="small-copy">Conversation history is stored on this computer. Delete removes active content and cached answers; accounting and retry protection remain. Backups and SQLite free pages may retain copies. Cancellation does not prove remote billing stopped.</p>
      {!confirmDelete ? <button className="button secondary small" disabled={busy || !!pending} onClick={() => setConfirmDelete(true)}>Delete conversation</button> : <>
        <p className="small-copy">Remove this conversation’s content from active records?</p><div className="button-row">
        <button className="button secondary" disabled={busy || !!pending} onClick={async () => {
          try { await api(`/v1/conversations/${conversation.id}/delete`, {});
            selected.current = null; setConversation(null); setConfirmDelete(false); await refreshList();
          } catch (e) { setError((e as Error).message); }
        }}>Confirm content deletion</button><button className="button secondary" onClick={() => setConfirmDelete(false)}>Keep conversation</button></div>
      </>}
    </details>}
  </div>;
}


export default function Chat() {
  const [view,setView]=useState<"conversation"|"compound"|"companion">("conversation");
  const [active,setActive]=useState(false);
  useEffect(()=>{
    const q=new URLSearchParams(window.location.search).get("view");
    if(q==="compound"||q==="companion")setView(q);
  },[]);
  const viewPicker=<label className="chat-view-choice"><span className="sr-only">Chat experience</span><select aria-label="Chat experience" value={view} disabled={active} onChange={e=>setView(e.target.value as "conversation"|"compound"|"companion")}>
    <option value="conversation">Chat</option><option value="compound">Compound chat</option><option value="companion">Computer companion</option>
  </select></label>;
  return <div className="chat-experience">{view!=="conversation"&&<div className="chat-experience-bar">{viewPicker}</div>}{view==="compound"?<CompoundWorkflow chatView onBusyChange={setActive}/>:view==="companion"?<LocalCompanion onBusyChange={setActive}/>:<ConversationChat onBusyChange={setActive} viewPicker={viewPicker}/>}</div>;
}
