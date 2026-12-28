"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, microPer1k, type Provider as ApiProvider } from "../lib/api";
import { billsCacheWrites, CacheWritePrice, CloudSetup, FreeQuota, KEY_PROBLEMS, KEY_UNCHECKED, LocalSetup } from "./provider-setup";

type Provider = { id: string; name: string; synthetic: boolean; local?: boolean; enabled?: boolean;
  health: string; credential_status: string; models: string[]; base_url?: string; kind?: string; stale_price_models?: string[]; missing_cache_write_price_models?: string[];
  model_config?: Array<{alias: string; provider_model_id: string; [key: string]: unknown}> };
type ModelForm = { alias: string; provider_model_id: string; tier: string; context_limit: string;
  output_limit: string; input_price: string; output_price: string; cached_price: string; cache_write_price: string; long_cache_write_price: string; price_source: string;
  price_checked_on: string; token_parameter: string; supports_tools: boolean; supports_vision: boolean;
  image_tokens: string; free_quota: boolean };
const isLocalKind = (kind?: string) => kind === "ollama" || kind === "lmstudio" || kind === "local_openai";
const defaultPriceSource = (kind: string) =>
  kind === "nvidia" ? "https://build.nvidia.com/models"
  : kind === "openai" ? "https://openai.com/api/pricing/"
  : kind === "groq" ? "https://console.groq.com/docs/models"
  : kind === "anthropic" ? "https://www.anthropic.com/pricing"
  : kind === "gemini" ? "https://ai.google.dev/pricing"
  : kind === "ollama" ? "https://ollama.com/library"
  : kind === "lmstudio" ? "https://lmstudio.ai"
  : kind === "local_openai" ? "https://localhost.localdomain/local-model"
  : "https://openrouter.ai/models";
const isZeroPriced = (m: ModelForm) => m.input_price.trim() !== "" && m.output_price.trim() !== "" && Number(m.input_price) === 0 && Number(m.output_price) === 0;
const asksCacheWrite = (kind: string | undefined, m: ModelForm) => !isLocalKind(kind) && billsCacheWrites(kind) && !isZeroPriced(m);
/** Prices beyond plain input and output; each is omitted when blank. */
const extraCosts = (m: ModelForm) => ({
  ...(isZeroPriced(m) && m.free_quota ? { free_quota_confirmed: true } : {}),
  ...(m.supports_vision && m.image_tokens.trim() ? { max_tokens_per_image: Number(m.image_tokens) } : {}),
  ...(m.long_cache_write_price.trim() ? { extended_cache_write_micro_usd_per_1k: microPer1k(m.long_cache_write_price) } : {}),
  ...(m.cached_price.trim() ? { cached_input_micro_usd_per_1k: microPer1k(m.cached_price) } : {}),
  ...(m.cache_write_price.trim() ? { cache_write_micro_usd_per_1k: microPer1k(m.cache_write_price) } : {}),
});
const emptyModel = (kind = "openrouter"): ModelForm => ({
  alias: "",
  provider_model_id: "",
  tier: isLocalKind(kind) ? "small" : "medium",
  context_limit: isLocalKind(kind) ? "4096" : "",
  output_limit: isLocalKind(kind) ? "2048" : "",
  input_price: isLocalKind(kind) ? "0" : "",
  output_price: isLocalKind(kind) ? "0" : "",
  cached_price: "",
  cache_write_price: "",
  long_cache_write_price: "",
  price_source: defaultPriceSource(kind),
  price_checked_on: new Date().toISOString().slice(0, 10),
  token_parameter: (kind === "groq" || kind === "openai") ? "max_completion_tokens" : "max_tokens",
  supports_tools: false,
  supports_vision: false,
  image_tokens: "",
  free_quota: false,
});

function sanitizeAlias(raw: string): string {
  return raw.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^[^a-z0-9]+/, "").slice(0, 50);
}

/** Images stay off for a paid model until its cost per image is known. */
function ImageCost({ model, onSave }: { model: string; onSave: (tokens: number) => Promise<void> }) {
  const [tokens, setTokens] = useState("");
  return <form className="spaced" onSubmit={e => { e.preventDefault(); void onSave(Number(tokens)); }}>
    <p className="small-copy" role="status">Images are off for {model} until OpenFlow knows what one can cost. Find the largest number of tokens for one image on the provider&apos;s price page.</p>
    <label>Most tokens for one image<input required type="number" min="1" max="1000000" value={tokens} onChange={e => setTokens(e.target.value)} /></label>
    <button className="button secondary small">Turn images on</button></form>;
}

const perMillion = (micro: unknown) => typeof micro === "number" ? String(micro / 1000) : "";

/** Prices change, and every spending limit depends on them. */
function EditPrices({ provider, onSaved }: { provider: Provider; onSaved: () => Promise<void> }) {
  const [rows, setRows] = useState(() => (provider.model_config ?? []).map(m => ({ alias: m.alias, name: m.provider_model_id,
    input: perMillion(m.input_micro_usd_per_1k), output: perMillion(m.output_micro_usd_per_1k), cached: perMillion(m.cached_input_micro_usd_per_1k),
    write: perMillion(m.cache_write_micro_usd_per_1k), long: perMillion(m.extended_cache_write_micro_usd_per_1k), free: Boolean(m.free_quota_confirmed) })));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  type Row = (typeof rows)[number];
  const edit = (alias: string, change: Partial<Row>) => setRows(previous => previous.map(r => r.alias === alias ? { ...r, ...change } : r));
  const zero = (r: Row) => r.input !== "" && r.output !== "" && Number(r.input) === 0 && Number(r.output) === 0;
  const optional = (value: string) => value.trim() ? microPer1k(value) : null;
  return <form className="spaced" aria-label={`Prices for ${provider.name}`} onSubmit={async e => {
    e.preventDefault(); setBusy(true); setError("");
    try {
      await api(`/v1/providers/${provider.id}`, { models: provider.model_config!.map(m => {
        const r = rows.find(row => row.alias === m.alias)!;
        return { ...m, input_micro_usd_per_1k: microPer1k(r.input), output_micro_usd_per_1k: microPer1k(r.output),
          cached_input_micro_usd_per_1k: optional(r.cached), cache_write_micro_usd_per_1k: optional(r.write),
          extended_cache_write_micro_usd_per_1k: optional(r.long), free_quota_confirmed: zero(r) && r.free,
          price_checked_on: new Date().toISOString().slice(0, 10) };
      }) }, "PATCH");
      await onSaved();
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }}>
    <p className="small-copy">In USD per 1M tokens, from the provider&apos;s price page. New prices apply to new calls. Saving also records today as the date you checked them.</p>
    {rows.map(r => <fieldset key={r.alias}><legend>{r.name}</legend><div className="form-grid">
      <label>Input<input required type="number" min="0" step="any" value={r.input} onChange={e => edit(r.alias, { input: e.target.value })} /></label>
      <label>Output<input required type="number" min="0" step="any" value={r.output} onChange={e => edit(r.alias, { output: e.target.value })} /></label>
      <label>Cached input (optional)<input type="number" min="0" step="any" value={r.cached} onChange={e => edit(r.alias, { cached: e.target.value })} /></label>
      {billsCacheWrites(provider.kind) && !zero(r) && <CacheWritePrice label="Cache write" value={r.write} input={r.input} onChange={write => edit(r.alias, { write })} />}
      <label>Longer cache write, 1 hour or more (optional)<input type="number" min="0" step="any" value={r.long} onChange={e => edit(r.alias, { long: e.target.value })} /></label>
    </div>{zero(r) && <FreeQuota checked={r.free} onChange={free => edit(r.alias, { free })} />}</fieldset>)}
    {error && <p className="notice error" role="alert">{error}</p>}
    <button className="button primary small" disabled={busy}>{busy ? "Saving…" : "Save prices"}</button></form>;
}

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

function AddModelInline({ id, kind, onSaved }: { id: string; kind?: string; onSaved: () => Promise<void> }) {
  const [m, setM] = useState<ModelForm>(() => emptyModel(kind || "nvidia"));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [available, setAvailable] = useState<string[]>([]);
  return <form className="spaced" onSubmit={async e => {
    e.preventDefault(); setBusy(true); setError("");
    try {
      await api(`/v1/providers/${id}`, {
        add_models: [{
          alias: sanitizeAlias(m.alias),
          provider_model_id: m.provider_model_id.trim(),
          tier: m.tier,
          context_limit: Number(m.context_limit),
          output_limit: Number(m.output_limit),
          input_micro_usd_per_1k: microPer1k(m.input_price),
          output_micro_usd_per_1k: microPer1k(m.output_price),
          ...extraCosts(m),
          price_source: m.price_source.trim(),
          price_checked_on: m.price_checked_on,
          token_parameter: m.token_parameter,
          supports_tools: m.supports_tools,
          supports_vision: m.supports_vision,
        }],
      }, "PATCH");
      setM(emptyModel(kind || "nvidia"));
      await onSaved();
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }}>
    <p className="small-copy">Use the complete provider model ID, including nvidia/ for NVIDIA-owned models. Metadata discovery makes no completion call.</p>
    <button type="button" className="button secondary small" disabled={busy} onClick={async () => {
      setBusy(true); setError("");
      try { const result = await api<{health:string;model_ids:string[]}>(`/v1/providers/${id}/check`, {});
        setAvailable(result.model_ids); if (result.health !== "metadata_accessible") setError(`Metadata check: ${result.health}. Check the connection or credential.`);
      } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
    }}>Find available model IDs</button>
    {available.length > 0 && <label>Available model ID<select value={available.includes(m.provider_model_id) ? m.provider_model_id : ""} onChange={e => setM({...m, provider_model_id:e.target.value, alias:m.alias || sanitizeAlias(e.target.value)})}>
      <option value="">Choose an advertised model</option>{available.map(id => <option key={id}>{id}</option>)}</select></label>}
    <div className="form-grid">
      <label>Model alias<input required placeholder="e.g. llama-3-70b" value={m.alias} onChange={e => setM({ ...m, alias: sanitizeAlias(e.target.value) })} /></label>
      <label>Provider model ID<input required placeholder="e.g. meta/llama-3.3-70b-instruct" value={m.provider_model_id} onChange={e => setM({ ...m, provider_model_id: e.target.value })} /></label>
      <label>Routing tier<select value={m.tier} onChange={e => setM({ ...m, tier: e.target.value })}><option>small</option><option>medium</option><option>large</option></select></label>
      <label>Context limit<input required type="number" min="1" value={m.context_limit} onChange={e => setM({ ...m, context_limit: e.target.value })} /></label>
      <label>Output limit<input required type="number" min="1" value={m.output_limit} onChange={e => setM({ ...m, output_limit: e.target.value })} /></label>
      <label>Output cap parameter<select value={m.token_parameter} onChange={e => setM({...m,token_parameter:e.target.value})}><option>max_tokens</option><option>max_completion_tokens</option></select></label>
      <label>Input USD per million tokens<input required type="number" min="0" step="0.001" value={m.input_price} onChange={e => setM({...m,input_price:e.target.value})} /></label>
      <label>Output USD per million tokens<input required type="number" min="0" step="0.001" value={m.output_price} onChange={e => setM({...m,output_price:e.target.value})} /></label>
      <label>Cached input USD per million (optional)<input type="number" min="0" step="0.001" value={m.cached_price} onChange={e => setM({...m,cached_price:e.target.value})} /></label>
      {asksCacheWrite(kind, m) && <CacheWritePrice label="Cache write USD per million tokens" value={m.cache_write_price} input={m.input_price} onChange={cache_write_price => setM({ ...m, cache_write_price })} />}
      <label>One-hour cache write USD per million (optional)<input type="number" min="0" step="0.001" value={m.long_cache_write_price} onChange={e => setM({...m,long_cache_write_price:e.target.value})} /></label>
      <label>Price checked on<input required type="date" value={m.price_checked_on} onChange={e => setM({...m,price_checked_on:e.target.value})} /></label>
      <label>Price source URL<input required type="url" value={m.price_source} onChange={e => setM({ ...m, price_source: e.target.value })} /></label>
    </div>
    {!isLocalKind(kind) && isZeroPriced(m) && <FreeQuota checked={m.free_quota} onChange={free_quota => setM({ ...m, free_quota })} />}
    {error && <p className="notice error" role="alert">{error}</p>}
    <button className="button primary small" disabled={busy}>{busy ? "Adding…" : "Save model to provider"}</button>
  </form>;
}

export default function ProviderConnections() {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("openrouter");
  const [baseURL, setBaseURL] = useState("");
  const [models, setModels] = useState<ModelForm[]>([emptyModel("openrouter")]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [rotating, setRotating] = useState("");
  const [addingModelFor, setAddingModelFor] = useState("");
  const [pricing, setPricing] = useState("");
  const [deleting, setDeleting] = useState("");
  const [metadata, setMetadata] = useState<Record<string, string[]>>({});
  const [loaded, setLoaded] = useState(false);
  const key = useRef<HTMLInputElement>(null);
  const refresh = useCallback(async () => {
    const data = await api<{ providers: Provider[] }>("/v1/providers"); setProviders(data.providers); setLoaded(true);
  }, []);
  useEffect(() => { void refresh().catch(e => setError(e.message)); }, [refresh]);
  const live = providers.filter(provider => !provider.synthetic);
  const editModel = (index: number, field: keyof ModelForm, value: string | boolean) =>
    setModels(previous => previous.map((m, i) => i === index ? { ...m, [field]: field === "alias" && typeof value === "string" ? sanitizeAlias(value) : value } : m));
  return <>
    {error && <div className="notice error" role="alert">{error}</div>}
    {notice && <div className="notice" role="status">{notice}</div>}
    {live.length === 0 && loaded && <p className="small-copy">Nothing connected yet. Start with a model on this computer or a cloud provider below.</p>}
    {live.map(provider => <section className="card padded" key={provider.id}>
      <div className="section-heading"><h2>{provider.name}</h2><span className="badge">{provider.local ? (provider.enabled ? "Local · $0" : "Local · Disabled") : provider.enabled ? "Enabled" : "Disabled"}</span></div>
      <p className="small-copy">{provider.base_url} · {provider.local ? "No key needed" : "Key stored encrypted"} · {({ not_checked: "Not checked yet", metadata_accessible: "Reachable", credential_rejected: "Key not accepted", credential_forbidden: "Key has no permission", unreachable: "Could not connect" } as Record<string, string>)[provider.health] ?? provider.health}</p>
      {provider.stale_price_models?.length ? <p className="small-copy" role="status">Price not re-checked in 90+ days: {provider.stale_price_models.join(", ")}. Cost limits use these prices, so check them with Edit prices.</p> : null}
      {provider.missing_cache_write_price_models?.length ? <p className="small-copy" role="status">Cache-write price missing: {provider.missing_cache_write_price_models.join(", ")}. If the provider bills a cache write, the cost of that call stays held as unknown. Add the price with Edit prices.</p> : null}
      <div className="chips">{provider.models.map((id, i) => <span className="badge" key={id}>{provider.model_config?.[i]?.provider_model_id || id}</span>)}</div>
      {metadata[provider.id] && provider.model_config?.map(model => {
        const ids = metadata[provider.id];
        const matches = ids.filter(id => id.endsWith("/" + model.provider_model_id));
        const suggestion = !model.provider_model_id.includes("/") && matches.length === 1 ? matches[0] : null;
        return <p className="small-copy" key={model.alias}>{model.provider_model_id}: {ids.includes(model.provider_model_id) ? "advertised by this provider (inference not tested)" : "not in this provider's model list"}
          {suggestion && <button className="button secondary small" disabled={busy} onClick={async () => {
            setBusy(true); setError(""); try {
              await api(`/v1/providers/${provider.id}`, {models:provider.model_config!.map(m => m.alias === model.alias ? {...m,provider_model_id:suggestion} : m)}, "PATCH");
              await refresh(); setNotice(`Saved complete model ID: ${suggestion}`);
            } catch (e) {setError((e as Error).message);} finally {setBusy(false);}
          }}>Use {suggestion}</button>}
        </p>;
      })}
      {!provider.local && provider.model_config?.filter(m => m.supports_vision && !m.max_tokens_per_image && (m.input_micro_usd_per_1k || m.output_micro_usd_per_1k)).map(m =>
        <ImageCost key={m.alias} model={m.provider_model_id} onSave={async tokens => {
          setBusy(true); setError(""); try {
            await api(`/v1/providers/${provider.id}`, { models: provider.model_config!.map(item => item.alias === m.alias ? { ...item, max_tokens_per_image: tokens } : item) }, "PATCH");
            await refresh(); setNotice(`Images are on for ${m.provider_model_id}.`);
          } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
        }} />)}
      {!provider.synthetic && <><div className="button-row">
        <button className="button secondary" disabled={busy || !provider.enabled} onClick={async () => {
          setBusy(true); setError(""); try { const result = await api<{ health: string; model_ids: string[] }>(`/v1/providers/${provider.id}/check`, {});
            setMetadata(previous => ({...previous,[provider.id]:result.model_ids}));
            setNotice(result.health === "metadata_accessible" ? provider.kind === "nvidia" ? `${result.model_ids.length} models are available. ${KEY_UNCHECKED}` : `Connected. ${result.model_ids.length} models are available. No message was sent.` : KEY_PROBLEMS[result.health] ? `${provider.name} ${KEY_PROBLEMS[result.health]}` : "Could not reach this provider. Check that it is running or that you are online."); await refresh();
          } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
        }}>Test connection</button>
        <button className="button secondary" disabled={busy} onClick={async () => {
          setBusy(true); try { await api(`/v1/providers/${provider.id}`, { enabled: !provider.enabled }, "PATCH"); await refresh(); }
          catch (e) { setError((e as Error).message); } finally { setBusy(false); }
        }}>{provider.enabled ? "Turn off" : "Turn on"}</button>
        {!provider.local && <button className="button secondary" onClick={() => setRotating(rotating === provider.id ? "" : provider.id)}>Replace key</button>}
        {!provider.local && <button className="button secondary" onClick={() => setPricing(pricing === provider.id ? "" : provider.id)}>Edit prices</button>}
        <button className="button secondary" onClick={() => setAddingModelFor(addingModelFor === provider.id ? "" : provider.id)}>Add model</button>
        <button className="button secondary" onClick={() => setDeleting(deleting === provider.id ? "" : provider.id)}>Delete</button>
      </div>{deleting === provider.id && <div className="spaced" role="group" aria-label={`Delete ${provider.name}`}>
        <p className="small-copy">Delete {provider.name}{provider.local ? "" : " and its saved key"}? Past costs stay in your records. This cannot be undone.</p>
        <div className="button-row"><button className="button danger" disabled={busy} onClick={async () => {
          setBusy(true); setError(""); try { await api(`/v1/providers/${provider.id}/delete`, {}); setDeleting(""); await refresh(); setNotice(`${provider.name} deleted.`); }
          catch (e) { setError((e as Error).message); } finally { setBusy(false); }
        }}>Delete {provider.name}</button><button className="button secondary" onClick={() => setDeleting("")}>Keep it</button></div></div>}
      {pricing === provider.id && <EditPrices provider={provider} onSaved={async () => { await refresh(); setPricing(""); setNotice(`Prices saved for ${provider.name}.`); }} />}
      {rotating === provider.id && <RotateCredential id={provider.id} onSaved={async () => { await refresh(); setRotating(""); }} />}
      {addingModelFor === provider.id && <AddModelInline id={provider.id} kind={provider.base_url?.includes("nvidia") ? "nvidia" : provider.kind || "openrouter"} onSaved={async () => { await refresh(); setAddingModelFor(""); setNotice("Model added to provider."); }} />}</>}
    </section>)}
    <div className="split connection-setup">
      <section className="card padded"><h2>On this computer</h2><p className="small-copy">Private, with no API cost.</p>
        <LocalSetup providers={providers as ApiProvider[]} onSaved={async () => { await refresh(); setNotice("Local models connected."); }} /></section>
      <section className="card padded"><h2>Cloud providers</h2><p className="small-copy">Used only when you choose a cloud option.</p>
        <CloudSetup onSaved={async name => { await refresh(); setNotice(`${name} connected.`); }} /></section>
    </div>
    <details className="card padded manual-setup"><summary>Manual setup</summary>
    <form onSubmit={async e => {
      e.preventDefault(); setBusy(true); setError(""); setNotice("");
      try {
        const rawKey = key.current?.value?.trim() || "";
        await api("/v1/providers", { name: name.trim(), kind,
          base_url: (kind === "compatible" || kind === "local_openai") ? baseURL.trim() : undefined,
          api_key: isLocalKind(kind) ? (rawKey || "local-llm-no-key") : rawKey,
          models: models.map(m => ({ alias: sanitizeAlias(m.alias), provider_model_id: m.provider_model_id.trim(),
            tier: m.tier, context_limit: Number(m.context_limit), output_limit: Number(m.output_limit),
            input_micro_usd_per_1k: microPer1k(m.input_price),
            output_micro_usd_per_1k: microPer1k(m.output_price), ...extraCosts(m), price_source: m.price_source.trim(),
            price_checked_on: m.price_checked_on, token_parameter: m.token_parameter,
            supports_tools: m.supports_tools, supports_vision: m.supports_vision })) });
        await refresh(); setNotice("Provider saved. You can now select it in Chat or Run a task.");
        setName(""); setModels([emptyModel(kind)]);
      } catch (e) { setError((e as Error).message); }
      finally { if (key.current) key.current.value = ""; setBusy(false); }
    }}><p className="small-copy">For several models at once, cache prices, or a custom endpoint.</p><div className="form-grid">
      <label>Connection name<input required maxLength={80} placeholder={isLocalKind(kind) ? "e.g. Local Ollama" : "e.g. NVIDIA NIM"} value={name} onChange={e => setName(e.target.value)} /></label>
      <label>Provider type<select value={kind} onChange={e => {
        const next = e.target.value;
        setKind(next);
        setModels([emptyModel(next)]);
        if (key.current) key.current.value = "";
      }}>
        <option value="openai">OpenAI API</option><option value="openrouter">OpenRouter</option><option value="groq">Groq</option><option value="nvidia">NVIDIA NIM</option><option value="anthropic">Anthropic (Claude · native API)</option><option value="gemini">Google Gemini (native API)</option><option value="ollama">Ollama (Local · 127.0.0.1:11434 · $0)</option><option value="lmstudio">LM Studio (Local · 127.0.0.1:1234 · $0)</option><option value="local_openai">Local OpenAI Server (127.0.0.1 · $0)</option><option value="compatible">Custom compatible API</option>
      </select></label></div>
      {(kind === "compatible" || kind === "local_openai") && <label>{kind === "local_openai" ? "Local HTTP API base URL" : "HTTPS API base URL"}<input required type="url" value={baseURL} onChange={e => setBaseURL(e.target.value)} placeholder={kind === "local_openai" ? "http://127.0.0.1:8080/v1" : "Administrator-approved endpoint"} /></label>}
      <label>Provider API key<input ref={key} required={!isLocalKind(kind)} type="password" autoComplete="off" maxLength={4096} placeholder={isLocalKind(kind) ? "Optional for local LLMs" : ""} /></label>
      {models.map((model, index) => <fieldset key={index}><legend>Model {index + 1}</legend><div className="form-grid">
        <label>Model alias<input required pattern="[a-z0-9][a-z0-9_-]{0,49}" value={model.alias} onChange={e => editModel(index, "alias", e.target.value)} /></label>
        <label>Provider model ID<input required value={model.provider_model_id} onChange={e => editModel(index, "provider_model_id", e.target.value)} /></label>
        <label>Routing tier<select value={model.tier} onChange={e => editModel(index, "tier", e.target.value)}><option>small</option><option>medium</option><option>large</option></select></label>
        <label>Output cap parameter<select value={model.token_parameter} onChange={e => editModel(index, "token_parameter", e.target.value)}><option>max_tokens</option><option>max_completion_tokens</option></select></label>
        <label>Context limit<input required type="number" min="1" value={model.context_limit} onChange={e => editModel(index, "context_limit", e.target.value)} /></label>
        <label>Output limit<input required type="number" min="1" value={model.output_limit} onChange={e => editModel(index, "output_limit", e.target.value)} /></label>
        <label>Input USD per million tokens<input required type="number" min="0" step="0.001" value={model.input_price} onChange={e => editModel(index, "input_price", e.target.value)} /></label>
        <label>Output USD per million tokens<input required type="number" min="0" step="0.001" value={model.output_price} onChange={e => editModel(index, "output_price", e.target.value)} /></label>
        <label>Cached input USD per million (optional)<input type="number" min="0" step="0.001" value={model.cached_price} onChange={e => editModel(index, "cached_price", e.target.value)} /></label>
        {asksCacheWrite(kind, model) && <CacheWritePrice label="Cache write USD per million tokens" value={model.cache_write_price} input={model.input_price} onChange={value => editModel(index, "cache_write_price", value)} />}
        <label>One-hour cache write USD per million (optional)<input type="number" min="0" step="0.001" value={model.long_cache_write_price} onChange={e => editModel(index, "long_cache_write_price", e.target.value)} /></label>
        <label>Price source URL<input required type="url" value={model.price_source} onChange={e => editModel(index, "price_source", e.target.value)} /></label>
        <label>Price checked on<input required type="date" value={model.price_checked_on} onChange={e => editModel(index, "price_checked_on", e.target.value)} /></label>
        <label><input type="checkbox" checked={model.supports_tools} onChange={e => editModel(index, "supports_tools", e.target.checked)} /> Supports tool calling</label>
        <label><input type="checkbox" checked={model.supports_vision} onChange={e => editModel(index, "supports_vision", e.target.checked)} /> Supports vision (images)</label>
        {model.supports_vision && !isLocalKind(kind) && <label>Most tokens for one image<input type="number" min="1" max="1000000" required={!isZeroPriced(model)} value={model.image_tokens} onChange={e => editModel(index, "image_tokens", e.target.value)} /></label>}
      </div>{!isLocalKind(kind) && isZeroPriced(model) && <FreeQuota checked={model.free_quota} onChange={checked => editModel(index, "free_quota", checked)} />}{models.length > 1 && <button type="button" className="button secondary" onClick={() => setModels(previous => previous.filter((_, i) => i !== index))}>Remove model {index + 1}</button>}</fieldset>)}
      <p className="small-copy">Use the model ID, limits, and rates for your API account. Enter zero only when your provider confirms a zero API charge for the model. A consumer AI subscription may have separate API billing. Tiers are your routing assignments, not measured capability rankings. Custom endpoints require a server administrator to add the hostname to COMPUTEFLOW_PROVIDER_HOSTS.</p>
      <div className="button-row"><button type="button" className="button secondary" disabled={models.length >= 30} onClick={() => setModels(previous => [...previous, emptyModel(kind)])}>Add another model</button>
        <button className="button primary" disabled={busy}>{busy ? "Saving…" : "Save provider connection"}</button></div>
    </form></details></>;
}
