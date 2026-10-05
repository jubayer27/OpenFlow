"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";

type Provider = { id: string; name: string; synthetic: boolean; enabled?: boolean;
  health: string; credential_status: string; models: string[]; base_url?: string };
type ModelForm = { alias: string; provider_model_id: string; tier: string; context_limit: string;
  output_limit: string; input_price: string; output_price: string; price_source: string;
  price_checked_on: string; token_parameter: string };
const emptyModel = (): ModelForm => ({ alias: "", provider_model_id: "", tier: "small",
  context_limit: "", output_limit: "", input_price: "", output_price: "", price_source: "",
  price_checked_on: new Date().toISOString().slice(0, 10), token_parameter: "max_tokens" });

function RotateCredential({ id, onSaved }: { id: string; onSaved: () => Promise<void> }) {
  const key = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return <form onSubmit={async e => { e.preventDefault(); setBusy(true); setError("");
    try { await api(`/v1/providers/${id}`, { api_key: key.current?.value }, "PATCH"); await onSaved(); }
    catch (e) { setError((e as Error).message); }
    finally { if (key.current) key.current.value = ""; setBusy(false); }
  }}><label>Replacement API key<input ref={key} type="password" autoComplete="off" required maxLength={4096} /></label>
    <button className="button secondary" disabled={busy}>Replace stored key</button>
    {error && <p role="alert">{error}</p>}</form>;
}

export default function ProviderConnections() {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("openrouter");
  const [baseURL, setBaseURL] = useState("");
  const [models, setModels] = useState<ModelForm[]>([emptyModel()]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [rotating, setRotating] = useState("");
  const key = useRef<HTMLInputElement>(null);
  const refresh = useCallback(async () => {
    const data = await api<{ providers: Provider[] }>("/v1/providers"); setProviders(data.providers);
  }, []);
  useEffect(() => { void refresh().catch(e => setError(e.message)); }, [refresh]);
  const editModel = (index: number, field: keyof ModelForm, value: string) =>
    setModels(previous => previous.map((m, i) => i === index ? { ...m, [field]: value } : m));
  return <><div className="notice"><span>Connections are stored on this local server. Saved keys are encrypted and never returned. Model limits, tiers and prices are supplied by you and remain unverified. Saving makes no provider call.</span></div>
    {error && <div className="notice error" role="alert">{error}</div>}
    {notice && <div className="notice" role="status">{notice}</div>}
    {providers.map(provider => <section className="card padded" key={provider.id}>
      <div className="section-heading"><h2>{provider.name}</h2><span className="badge">{provider.synthetic ? "Synthetic mock" : provider.enabled ? "Enabled" : "Disabled"}</span></div>
      <p className="small-copy">{provider.synthetic ? "Offline fixtures" : provider.base_url} · {provider.credential_status} · {provider.health}</p>
      <div className="chips">{provider.models.map(id => <span className="badge" key={id}>{id}</span>)}</div>
      {!provider.synthetic && <><div className="button-row">
        <button className="button secondary" disabled={busy || !provider.enabled} onClick={async () => {
          setBusy(true); setError(""); try { const result = await api<{ health: string; model_ids: string[] }>(`/v1/providers/${provider.id}/check`, {});
            setNotice(`Metadata check: ${result.health}. ${result.model_ids.length} model IDs returned; inference has not been tested.`); await refresh();
          } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
        }}>Check metadata access</button>
        <button className="button secondary" disabled={busy} onClick={async () => {
          setBusy(true); try { await api(`/v1/providers/${provider.id}`, { enabled: !provider.enabled }, "PATCH"); await refresh(); }
          catch (e) { setError((e as Error).message); } finally { setBusy(false); }
        }}>{provider.enabled ? "Disable provider" : "Enable provider"}</button>
        <button className="button secondary" onClick={() => setRotating(rotating === provider.id ? "" : provider.id)}>Rotate credential</button>
      </div>{rotating === provider.id && <RotateCredential id={provider.id} onSaved={async () => { await refresh(); setRotating(""); }} />}</>}
    </section>)}
    <form className="card padded" onSubmit={async e => {
      e.preventDefault(); setBusy(true); setError(""); setNotice("");
      try { await api("/v1/providers", { name, kind, base_url: kind === "compatible" ? baseURL : undefined,
        api_key: key.current?.value, models: models.map(m => ({ alias: m.alias, provider_model_id: m.provider_model_id,
          tier: m.tier, context_limit: Number(m.context_limit), output_limit: Number(m.output_limit),
          input_micro_usd_per_1k: Math.ceil(Number(m.input_price) * 1000),
          output_micro_usd_per_1k: Math.ceil(Number(m.output_price) * 1000), price_source: m.price_source,
          price_checked_on: m.price_checked_on, token_parameter: m.token_parameter })) });
        await refresh(); setNotice("Provider saved. Select Live API mode in Live Router to use it with an explicit cost cap.");
        setName(""); setModels([emptyModel()]);
      } catch (e) { setError((e as Error).message); }
      finally { if (key.current) key.current.value = ""; setBusy(false); }
    }}><h2>Add API provider</h2><div className="form-grid">
      <label>Connection name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} /></label>
      <label>Provider type<select value={kind} onChange={e => { setKind(e.target.value); setModels(previous => previous.map(m => ({ ...m, token_parameter: e.target.value === "groq" ? "max_completion_tokens" : "max_tokens" }))); }}>
        <option value="openrouter">OpenRouter</option><option value="groq">Groq</option><option value="compatible">Custom compatible API</option>
      </select></label></div>
      {kind === "compatible" && <label>HTTPS API base URL<input required type="url" value={baseURL} onChange={e => setBaseURL(e.target.value)} placeholder="Administrator-approved endpoint" /></label>}
      <label>Provider API key<input ref={key} required type="password" autoComplete="off" maxLength={4096} /></label>
      {models.map((model, index) => <fieldset key={index}><legend>Model {index + 1}</legend><div className="form-grid">
        <label>Model alias<input required pattern="[a-z0-9][a-z0-9_-]{0,49}" value={model.alias} onChange={e => editModel(index, "alias", e.target.value)} /></label>
        <label>Provider model ID<input required value={model.provider_model_id} onChange={e => editModel(index, "provider_model_id", e.target.value)} /></label>
        <label>Routing tier<select value={model.tier} onChange={e => editModel(index, "tier", e.target.value)}><option>small</option><option>medium</option><option>large</option></select></label>
        <label>Output cap parameter<select value={model.token_parameter} onChange={e => editModel(index, "token_parameter", e.target.value)}><option>max_tokens</option><option>max_completion_tokens</option></select></label>
        <label>Context limit<input required type="number" min="1" value={model.context_limit} onChange={e => editModel(index, "context_limit", e.target.value)} /></label>
        <label>Output limit<input required type="number" min="1" value={model.output_limit} onChange={e => editModel(index, "output_limit", e.target.value)} /></label>
        <label>Input USD per million tokens<input required type="number" min="0" step="0.001" value={model.input_price} onChange={e => editModel(index, "input_price", e.target.value)} /></label>
        <label>Output USD per million tokens<input required type="number" min="0" step="0.001" value={model.output_price} onChange={e => editModel(index, "output_price", e.target.value)} /></label>
        <label>Price source URL<input required type="url" value={model.price_source} onChange={e => editModel(index, "price_source", e.target.value)} /></label>
        <label>Price checked on<input required type="date" value={model.price_checked_on} onChange={e => editModel(index, "price_checked_on", e.target.value)} /></label>
      </div>{models.length > 1 && <button type="button" className="button secondary" onClick={() => setModels(previous => previous.filter((_, i) => i !== index))}>Remove model {index + 1}</button>}</fieldset>)}
      <p className="small-copy">Use current model IDs and limits from your provider. Tiers are your routing assignments, not measured capability rankings. Custom endpoints require a server administrator to add the hostname to COMPUTEFLOW_PROVIDER_HOSTS.</p>
      <div className="button-row"><button type="button" className="button secondary" disabled={models.length >= 30} onClick={() => setModels(previous => [...previous, emptyModel()])}>Add another model</button>
        <button className="button primary" disabled={busy}>{busy ? "Saving…" : "Save provider connection"}</button></div>
    </form></>;
}
