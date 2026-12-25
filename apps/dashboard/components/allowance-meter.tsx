"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";

type Level = { kind: string; cap_micro_usd: number; held_micro_usd: number; spent_micro_usd: number;
  uncertain_micro_usd: number; in_flight_micro_usd: number; remaining_micro_usd: number };
type Snapshot = { configured: boolean; month: Level | null; day: Level | null; wrap_up_fraction: number;
  uncertain_turns: { action_id: string; held_micro_usd: number; label: string | null; reason?: string | null }[] };

/** The provider refused these before generating, so its bill will normally show no charge. */
const REFUSED: Record<string, string> = {
  provider_auth_rejected: "the provider rejected the API key",
  provider_permission_denied: "the API key has no permission for this model",
  provider_rate_limited: "the provider's rate limit was reached",
  provider_http_400: "the provider rejected the request",
  provider_http_404: "the provider could not find the model",
};

/** The provider answered, but OpenFlow has no price for part of the charge. */
const UNPRICED: Record<string, string> = {
  cache_write_price_missing: "the provider billed cache writes, and this model has no cache-write price. Enter it in Connections, then enter the real cost here",
};

const dollars = (micro: number) => `$${(micro / 1e6).toFixed(micro < 10_000 ? 4 : 2)}`;

/** Quiet meter for the monthly cloud allowance: shows what is left, and keeps "held" apart from "spent". */
export default function AllowanceMeter({ refreshKey }: { refreshKey: number }) {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [monthly, setMonthly] = useState("5");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [costs, setCosts] = useState<Record<string, string>>({});
  const load = useCallback(() => api<Snapshot>("/v1/allowance").then(setSnap).catch(e => setError(e.message)), []);
  useEffect(() => { void load(); }, [load, refreshKey]);

  async function act(path: string, body: unknown, method?: string) {
    setBusy(true); setError("");
    try { setSnap(await api<Snapshot>(path, body, method)); } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  if (!snap) return null;
  if (!snap.configured) return <div className="allowance-meter" role="region" aria-label="Monthly allowance">
    <p className="small-copy">No monthly cloud allowance is set, so only each turn&apos;s own cap applies. Local models are always free.</p>
    <label>Monthly allowance (USD)<input type="number" min={0} step="0.01" value={monthly} onChange={e => setMonthly(e.target.value)} /></label>
    <button type="button" className="button secondary small" disabled={busy}
      onClick={() => void act("/v1/allowance", { monthly_cap_usd: monthly }, "PUT")}>Set allowance</button>
    {error && <p className="notice" role="alert">{error}</p>}
  </div>;

  const month = snap.month, day = snap.day;
  return <div className="allowance-meter" role="region" aria-label="Monthly allowance">
    <p className="small-copy">
      {month ? <>This month: <strong>{dollars(month.remaining_micro_usd)}</strong> left of {dollars(month.cap_micro_usd)}</> : null}
      {day ? <> · today: {dollars(day.remaining_micro_usd)} left</> : null}
      {month && month.spent_micro_usd > 0 ? <> · spent {dollars(month.spent_micro_usd)}</> : null}
    </p>
    {snap.uncertain_turns.length > 0 && <div className="notice" role="status">
      {dollars(snap.uncertain_turns.reduce((n, t) => n + t.held_micro_usd, 0))} is held, not spent:
      {" "}{snap.uncertain_turns.length} turn(s) ended without a cost that OpenFlow can confirm. Check your provider&apos;s bill, then settle each one.
      <ul>{snap.uncertain_turns.map(t => <li key={t.action_id}>{t.label || "turn"} · {dollars(t.held_micro_usd)}{" "}
        {t.reason && REFUSED[t.reason] && <>· {REFUSED[t.reason]}{" "}</>}
        {t.reason && UNPRICED[t.reason] && <>· {UNPRICED[t.reason]}{" "}</>}
        <button type="button" className="button secondary small" disabled={busy}
          onClick={() => void act("/v1/allowance/reconcile", { action_id: t.action_id, cost_usd: "0" })}>
          Not charged</button>{" "}
        <button type="button" className="button secondary small" disabled={busy}
          onClick={() => void act("/v1/allowance/reconcile", { action_id: t.action_id, settle_at_reservation: true })}>
          Count as spent and continue</button>{" "}
        <label>Real cost, USD<input type="number" min={0} step="0.000001" value={costs[t.action_id] ?? ""} disabled={busy}
          onChange={e => setCosts(c => ({ ...c, [t.action_id]: e.target.value }))} /></label>{" "}
        <button type="button" className="button secondary small" disabled={busy || !costs[t.action_id]}
          onClick={() => void act("/v1/allowance/reconcile", { action_id: t.action_id, cost_usd: costs[t.action_id] })}>
          Save real cost</button></li>)}</ul>
    </div>}
    {error && <p className="notice" role="alert">{error}</p>}
  </div>;
}

/** Monthly limit form for Settings; changing the limit keeps spending already recorded this month. */
export function LimitSettings() {
  const [limit, setLimit] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  useEffect(() => { api<Snapshot>("/v1/allowance").then(data => setLimit(typed => typed || (data.month ? String(data.month.cap_micro_usd / 1e6) : ""))).catch(e => setError(e.message)); }, []);
  return <form onSubmit={async e => { e.preventDefault(); setStatus(""); setError("");
    try { await api("/v1/allowance", { monthly_cap_usd: limit }, "PUT"); setStatus("Limit saved."); } catch (e) { setError((e as Error).message); } }}>
    <p className="small-copy">Applies to paid Chat messages and Tasks, starting now. Each paid message or task also has its own limit.</p>
    <label>Limit in USD<input type="number" min="0" max="2000" step="0.01" required placeholder="Not set" value={limit} onChange={e => setLimit(e.target.value)} /></label>
    <button className="button secondary">Save limit</button>
    {status && <p className="small-copy" role="status">{status}</p>}{error && <p className="notice error" role="alert">{error}</p>}
  </form>;
}
