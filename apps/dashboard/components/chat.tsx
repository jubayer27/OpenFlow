"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api, Result, shortId, usd } from "../lib/api";

type Options = { mode: "mock" | "live"; routing_priority: string; max_cost_usd?: string; max_model_calls: number };
type Turn = { id: string; content: string; status: string; request_id: string | null; result: Result | null;
  omitted_turns: number; body: { model: string; max_tokens: number; computeflow: Options } };
type Conversation = { id: string; revision: number; turns: Turn[]; created_at: string };
type Summary = Pick<Conversation, "id" | "created_at">;

export default function Chat() {
  const [list, setList] = useState<Summary[]>([]);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [content, setContent] = useState("");
  const [mode, setMode] = useState<"mock" | "live">("mock");
  const [priority, setPriority] = useState("balanced");
  const [cap, setCap] = useState("0");
  const [tokens, setTokens] = useState(512);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const selected = useRef<string | null>(null);
  const pending = conversation?.turns.find(t => !t.result);

  async function refreshList() {
    setList((await api<{ conversations: Summary[] }>("/v1/conversations")).conversations);
  }
  async function open(id: string) {
    selected.current = id;
    setConfirmDelete(false); setError("");
    const data = await api<Conversation>(`/v1/conversations/${id}`);
    if (selected.current === id) setConversation(data);
  }
  useEffect(() => { void refreshList().catch(e => setError(e.message)); }, []);
  useEffect(() => {
    if (!conversation || (!busy && !pending)) return;
    const id = conversation.id;
    const timer = setInterval(() => { void api<Conversation>(`/v1/conversations/${id}`).then(data => {
      if (selected.current === id) setConversation(data);
    }).catch(e => setError(e.message)); }, 750);
    return () => clearInterval(timer);
  }, [conversation?.id, busy, Boolean(pending)]);

  async function send(retry?: Turn) {
    if (!conversation || busy) return;
    const id = conversation.id;
    const originalContent = retry?.content || content;
    const body = retry ? { turn_id: retry.id, revision: conversation.turns.indexOf(retry),
      content: retry.content, model: retry.body.model, max_tokens: retry.body.max_tokens,
      computeflow: retry.body.computeflow } : {
      turn_id: crypto.randomUUID(), revision: conversation.revision, content,
      max_tokens: tokens, computeflow: { mode, routing_priority: priority, max_model_calls: 1,
        ...(mode === "live" ? { max_cost_usd: cap } : {}) },
    };
    setBusy(true); setError("");
    try {
      const data = await api<Conversation>(`/v1/conversations/${id}/turns`, body);
      if (selected.current === id) { setConversation(data); setContent(""); }
    } catch (e) {
      setError((e as Error).message);
      // Recover the durable turn after a lost response; never automatically resend.
      try { await open(id); } catch { /* Original error remains visible. */ }
      setError((e as Error).message); setContent(originalContent);
    } finally { setBusy(false); }
  }
  return <div className="stack">
    <section className="card padded stack">
      <p>Local conversation history is stored on this computer. Routing uses heuristic estimates; general chat quality has not been validated. Synthetic mode makes no provider calls.</p>
      {error && <div className="notice error" role="alert">{error}</div>}
      <div className="form-grid">
        <label>Conversation<select aria-label="Conversation" value={conversation?.id || ""} disabled={busy}
          onChange={e => { if (e.target.value) void open(e.target.value).catch(e => setError(e.message)); }}>
          <option value="">Select a conversation</option>{list.map(c => <option key={c.id} value={c.id}>{shortId(c.id)} · {new Date(c.created_at).toLocaleString()}</option>)}
        </select></label>
        <button className="button secondary" disabled={busy} onClick={async () => {
          try { const data = await api<Conversation>("/v1/conversations", {});
            selected.current = data.id; setConversation(data); setContent(""); setError("");
            setConfirmDelete(false); await refreshList(); } catch (e) { setError((e as Error).message); }
        }}>New conversation</button>
      </div>
    </section>
    {conversation && <>
      <section className="card padded stack" aria-label="Conversation history" aria-live="polite">
        {!conversation.turns.length && <p>No messages yet. Send a message below.</p>}
        {conversation.turns.map(t => <article key={t.id} className="stack" style={{ overflowWrap: "anywhere", minWidth: 0 }}>
          <div><strong>You</strong><p style={{ whiteSpace: "pre-wrap" }}>{t.content}</p></div>
          <div><strong>Assistant</strong><p style={{ whiteSpace: "pre-wrap" }}>{t.result?.answer || (t.result ? "No answer returned." : "Awaiting a saved result…")}</p></div>
          <p className="small-copy">{t.status.replaceAll("_", " ")} · {t.result?.synthetic ? "Synthetic" : t.result ? "Provider" : "Pending"}
            {t.result && <> · {t.result.final_plan?.model_id || t.result.initial_plan?.model_id || "No model dispatched"}
              {" · "}{t.result.usage ? `${t.result.usage.input_tokens + t.result.usage.output_tokens} tokens` : "Usage unknown"}
              {" · "}{usd(t.result.cost_micro_usd)} ({t.result.cost_basis}) · {t.result.elapsed_ms} ms</>}
            {t.omitted_turns > 0 && <> · {t.omitted_turns} earlier turns omitted from context</>}
          </p>
          {t.result && <p className="small-copy">Selection: {t.result.final_plan?.selection_basis || t.result.initial_plan?.selection_basis || "No feasible plan"}. Stop: {t.result.stop_reason}.</p>}
          {t.request_id && <Link href={`/requests/${t.request_id}`}>Inspect saved request</Link>}
          {!t.result && <div className="form-grid">
            <button className="button secondary" disabled={busy} onClick={() => void send(t)}>Recover original turn</button>
            {t.request_id && <button className="button secondary" onClick={() => {
              void api(`/v1/requests/${t.request_id}/cancel`, {}).catch(e => setError(e.message));
            }}>Cancel request</button>}
          </div>}
        </article>)}
      </section>
      <form className="card padded stack" onSubmit={e => { e.preventDefault(); void send(); }}>
        <div className="form-grid">
          <label>Execution mode<select value={mode} disabled={busy || !!pending} onChange={e => setMode(e.target.value as "mock" | "live")}><option value="mock">Synthetic mock</option><option value="live">Connected providers</option></select></label>
          <label>Routing preference<select value={priority} disabled={busy || !!pending} onChange={e => setPriority(e.target.value)}><option value="balanced">Balanced heuristic</option><option value="cost">Estimated cost</option><option value="speed">Observed speed / cost fallback</option></select></label>
          <label>Output token cap<input type="number" min={1} max={32768} required value={tokens} disabled={busy || !!pending} onChange={e => setTokens(Number(e.target.value))} /></label>
          {mode === "live" && <label>USD cap per turn<input type="number" min={0} step="0.000001" required value={cap} disabled={busy || !!pending} onChange={e => setCap(e.target.value)} /></label>}
        </div>
        <label>Message<textarea rows={4} maxLength={16000} value={content} disabled={busy || !!pending} onChange={e => setContent(e.target.value)} required /></label>
        <p className="small-copy">One model call per turn. Context keeps up to 12 complete successful pairs within 24,000 UTF-8 bytes. Older or failed turns remain visible here. Provider token estimates can differ from actual usage.</p>
        <button className="button primary" disabled={busy || !!pending || !content.trim()} type="submit">{busy ? "Sending…" : "Send message"}</button>
      </form>
      <section className="card padded stack">
        <p className="small-copy">Delete conversation content and cached answers. Accounting and retry protection remain. Backups and SQLite free pages may retain copies. Cancellation does not prove remote billing stopped.</p>
        {!confirmDelete ? <button className="button secondary" disabled={busy || !!pending} onClick={() => setConfirmDelete(true)}>Delete conversation</button> : <>
          <p>Remove this conversation’s content from active records?</p>
          <button className="button secondary" disabled={busy || !!pending} onClick={async () => {
            try { await api(`/v1/conversations/${conversation.id}/delete`, {});
              selected.current = null; setConversation(null); setConfirmDelete(false); await refreshList();
            } catch (e) { setError((e as Error).message); }
          }}>Confirm content deletion</button>
          <button className="button secondary" onClick={() => setConfirmDelete(false)}>Keep conversation</button>
        </>}
      </section>
    </>}
  </div>;
}
