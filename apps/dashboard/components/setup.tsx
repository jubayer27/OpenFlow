"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check } from "lucide-react";
import { api, type Provider } from "../lib/api";
import { CloudSetup, isConnected, LocalSetup } from "./provider-setup";

type Allowance = { configured: boolean; month: { cap_micro_usd: number } | null };
const STEPS = ["Local models", "Cloud", "Spending limit", "Ready"];
export const SETUP_KEY = "openflow-setup";
export function finishSetup() {
  try { localStorage.setItem(SETUP_KEY, "done"); } catch { /* Setup can still be closed for this visit. */ }
}

export default function Setup() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [allowance, setAllowance] = useState<Allowance | null>(null);
  const [limit, setLimit] = useState("5");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const refresh = useCallback(async () => {
    setProviders((await api<{ providers: Provider[] }>("/v1/providers")).providers);
  }, []);
  useEffect(() => {
    void refresh().catch(e => setError(e.message));
    api<Allowance>("/v1/allowance").then(data => {
      setAllowance(data);
      if (data.month) setLimit(String(data.month.cap_micro_usd / 1e6));
    }).catch(e => setError(e.message));
  }, [refresh]);

  const local = providers.filter(p => isConnected(p) && p.local);
  const cloud = providers.filter(p => isConnected(p) && !p.local);
  const go = (next: number) => {
    setError(""); setNotice(""); setStep(next);
    requestAnimationFrame(() => heading.current?.focus());
  };
  const leave = (path: string) => { finishSetup(); router.push(path); };
  async function saveLimit() {
    setBusy(true); setError("");
    try {
      setAllowance(await api<Allowance>("/v1/allowance", { monthly_cap_usd: limit }, "PUT"));
      go(3);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return <section className="setup" aria-label="Quick setup">
    <ol className="setup-steps">{STEPS.map((label, i) => <li key={label} aria-current={i === step ? "step" : undefined} className={i < step ? "done" : ""}>
      <span>{i < step ? <Check size={13} aria-hidden="true" /> : i + 1}</span>{label}</li>)}</ol>
    {error && <p className="notice error" role="alert">{error}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}

    {step === 0 && <><h2 ref={heading} tabIndex={-1}>Use models on this computer</h2>
      <p className="setup-lead">Local models are private and have no API cost.</p>
      <LocalSetup providers={providers} onSaved={async () => { await refresh(); setNotice("Local models connected."); }} />
      <div className="setup-actions"><button type="button" className="text-button" onClick={() => leave("/")}>Skip setup</button>
        <button type="button" className={`button ${local.length ? "primary" : "secondary"}`} onClick={() => go(1)}>{local.length ? "Continue" : "Continue without local models"} <ArrowRight size={15} /></button></div></>}

    {step === 1 && <><h2 ref={heading} tabIndex={-1}>Add a cloud provider</h2>
      <p className="setup-lead">Optional. OpenFlow only uses it when you choose a cloud option for a message or task.</p>
      {cloud.length > 0 && <p className="small-copy"><Check size={13} aria-hidden="true" /> Connected: {cloud.map(p => p.name).join(", ")}</p>}
      <CloudSetup onSaved={async name => { await refresh(); setNotice(`${name} connected.`); }} />
      <div className="setup-actions"><button type="button" className="text-button" onClick={() => go(0)}>Back</button>
        <button type="button" className={`button ${cloud.length ? "primary" : "secondary"}`} onClick={() => go(2)}>{cloud.length ? "Continue" : "Continue without cloud"} <ArrowRight size={15} /></button></div></>}

    {step === 2 && <form onSubmit={e => { e.preventDefault(); void saveLimit(); }}><h2 ref={heading} tabIndex={-1}>Set a monthly limit</h2>
      <p className="setup-lead">Paid Chat messages stop at this amount each month. Tasks and workflows have their own limit for each run. Local models do not count.</p>
      <label className="setup-limit">Monthly limit in USD<input type="number" min="0" max="2000" step="0.01" required value={limit} onChange={e => setLimit(e.target.value)} /></label>
      <p className="small-copy">Limits use the prices you entered, so your provider&apos;s bill can differ.</p>
      <div className="setup-actions"><button type="button" className="text-button" onClick={() => go(1)}>Back</button>
        <span className="setup-actions-end">{!allowance?.configured && <button type="button" className="text-button" onClick={() => go(3)}>Not now</button>}
        <button className="button primary" disabled={busy}>{busy ? "Saving…" : "Save and continue"} <ArrowRight size={15} /></button></span></div></form>}

    {step === 3 && <><h2 ref={heading} tabIndex={-1}>{local.length || cloud.length ? "You're ready" : "Try the demo"}</h2>
      <dl className="setup-summary">
        <div><dt>Local models</dt><dd>{local.length ? local.reduce((n, p) => n + p.models.length, 0) : "Not connected"}</dd></div>
        <div><dt>Cloud</dt><dd>{cloud.length ? cloud.map(p => p.name).join(", ") : "Not connected"}</dd></div>
        <div><dt>Monthly Chat limit</dt><dd>{allowance?.month ? `$${(allowance.month.cap_micro_usd / 1e6).toFixed(2)}` : "Not set"}</dd></div>
      </dl>
      <p className="small-copy">You can change all of this in Connections and Settings.</p>
      <div className="setup-actions"><button type="button" className="text-button" onClick={() => go(2)}>Back</button>
        <span className="setup-actions-end"><Link className="button secondary" href="/playground/demo" onClick={finishSetup}>Try the demo</Link>
        {(local.length > 0 || cloud.length > 0) && <button type="button" className="button primary" onClick={() => leave("/chat?starter=1")}>Send a first message <ArrowRight size={15} /></button>}</span></div></>}
  </section>;
}
