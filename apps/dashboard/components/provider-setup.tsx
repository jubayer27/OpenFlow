"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUpRight, Cloud, Cpu, RefreshCw } from "lucide-react";
import { api, microPer1k, type Provider } from "../lib/api";

type LocalModel = Record<string, unknown> & { alias: string; provider_model_id: string };
type Runtime = { kind: string; name: string; base_url: string; status: string; models: LocalModel[]; skipped_models?: string[] };
type Advertised = { id: string; context_limit: number | null; output_limit: number | null;
  input_usd_per_million: string | null; output_usd_per_million: string | null; cache_write_usd_per_million?: string | null };

const CLOUD = [
  { kind: "openai", name: "OpenAI", keys: "https://platform.openai.com/api-keys", prices: "https://openai.com/api/pricing/" },
  { kind: "anthropic", name: "Anthropic", keys: "https://console.anthropic.com/settings/keys", prices: "https://www.anthropic.com/pricing" },
  { kind: "gemini", name: "Google Gemini", keys: "https://aistudio.google.com/apikey", prices: "https://ai.google.dev/pricing" },
  { kind: "openrouter", name: "OpenRouter", keys: "https://openrouter.ai/keys", prices: "https://openrouter.ai/models" },
  { kind: "groq", name: "Groq", keys: "https://console.groq.com/keys", prices: "https://groq.com/pricing" },
  { kind: "nvidia", name: "NVIDIA NIM", keys: "https://build.nvidia.com/", prices: "https://build.nvidia.com/models" },
];
const alias = (id: string) => id.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^[^a-z0-9]+/, "").slice(0, 50);
export const isConnected = (p: Provider) => !p.synthetic && Boolean(p.enabled);

/** Finds Ollama / LM Studio on this computer and connects the models the user keeps ticked. */
export function LocalSetup({ providers, onSaved }: { providers: Provider[]; onSaved: () => Promise<void> }) {
  const [runtimes, setRuntimes] = useState<Runtime[] | null>(null);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const scan = useCallback(async () => {
    setBusy(true); setError("");
    try {
      const found = (await api<{ runtimes: Runtime[] }>("/v1/local-llms/discover")).runtimes;
      setRuntimes(found); setSkipped([]);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }, []);
  useEffect(() => { void scan(); }, [scan]);

  async function connect(runtime: Runtime, models: LocalModel[], saved?: Provider) {
    setBusy(true); setError("");
    try {
      if (saved) {
        // Two models can shorten to the same alias, for example when one was added by hand.
        const taken = new Set(saved.model_config?.map(m => m.alias));
        await api(`/v1/providers/${saved.id}`, { add_models: models.map(m => {
          let name = m.alias;
          for (let n = 2; taken.has(name); n++) name = `${m.alias.slice(0, 46)}-${n}`;
          taken.add(name);
          return { ...m, alias: name };
        }) }, "PATCH");
      } else await api("/v1/providers", { name: runtime.name, kind: runtime.kind, base_url: runtime.base_url, models });
      await onSaved();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  const running = runtimes?.filter(r => r.status === "running") ?? [];
  return <div className="setup-stack">
    {error && <p className="notice error" role="alert">{error}</p>}
    {!runtimes && !error && <p className="small-copy" role="status">Looking for Ollama and LM Studio…</p>}
    {running.map(runtime => {
      const saved = providers.find(p => p.base_url === runtime.base_url);
      const known = new Set(saved?.model_config?.map(m => m.provider_model_id));
      const offered = saved && !saved.enabled ? [] : runtime.models.filter(m => !known.has(m.provider_model_id));
      const chosen = offered.filter(m => !skipped.includes(m.provider_model_id));
      const noAnswers = runtime.skipped_models ?? [];
      return <div className="setup-choice" key={runtime.kind}>
        <div className="setup-choice-head"><Cpu size={18} aria-hidden="true" /><strong>{runtime.name.replace("Local ", "")}</strong>
          <span className="badge success">{!saved ? "Running" : saved.enabled ? "Connected" : "Turned off"}</span></div>
        {saved && <p className="small-copy">{!saved.enabled ? "Turn it on again in Connections." : offered.length ? "Its models are ready to use. These are new:" : "Its models are ready to use."}</p>}
        {!saved && runtime.models.length === 0 ? <p className="small-copy">It is running but has no downloaded models yet. Download one, then scan again.</p>
          : offered.length > 0 && <><div className="setup-models">{offered.map(m => <label className="task-check" key={m.provider_model_id}>
              <input type="checkbox" checked={!skipped.includes(m.provider_model_id)} disabled={busy}
                onChange={e => setSkipped(previous => e.target.checked ? previous.filter(id => id !== m.provider_model_id) : [...previous, m.provider_model_id])} />
              <span>{m.provider_model_id}</span></label>)}</div>
            <button type="button" className="button primary" disabled={busy || !chosen.length} onClick={() => void connect(runtime, chosen, saved)}>
              {saved ? "Add" : "Connect"} {chosen.length} {chosen.length === 1 ? "model" : "models"}</button></>}
        {noAnswers.length > 0 && <p className="small-copy">Left out because {noAnswers.length === 1 ? "it cannot" : "they cannot"} answer messages: {noAnswers.join(", ")}.</p>}
      </div>;
    })}
    {runtimes && !running.length && <div className="setup-choice">
      <strong>No local models found</strong>
      <p className="small-copy">Install <a className="text-link" href="https://ollama.com/download" target="_blank" rel="noreferrer">Ollama</a> or <a className="text-link" href="https://lmstudio.ai" target="_blank" rel="noreferrer">LM Studio</a>, download a model and start it. You can also continue with a cloud provider or the demo.</p>
    </div>}
    <div><button type="button" className="button secondary small" disabled={busy} onClick={() => void scan()}>
      <RefreshCw size={13} aria-hidden="true" /> {busy ? "Scanning…" : "Scan again"}</button></div>
  </div>;
}

/** Shown only when both prices are zero: a zero price would otherwise hide real charges from every limit. */
export function FreeQuota({ checked, onChange }: { checked: boolean; onChange: (checked: boolean) => void }) {
  return <label className="task-check"><input type="checkbox" required checked={checked} onChange={e => onChange(e.target.checked)} />
    <span>This model is free on my account. Spending limits will count it as $0.</span></label>;
}

/** Asked for every paid model: writes to a provider's prompt cache can cost more than plain input. */
export function CacheWritePrice({ label, value, input, onChange }: { label: string; value: string; input: string; onChange: (value: string) => void }) {
  return <div><label>{label}<input required type="number" min="0" step="any" value={value} onChange={e => onChange(e.target.value)} /></label>
    <button type="button" className="button secondary small" style={{ whiteSpace: "normal" }} disabled={!input} onClick={() => onChange(input)}>None listed: use the input price</button></div>;
}

/** Google and Groq list no charge for cache writes. */
export const billsCacheWrites = (kind?: string) => kind !== "gemini" && kind !== "groq";

export const KEY_PROBLEMS: Record<string, string> = {
  credential_rejected: "does not accept this key. Copy the whole key again, or create a new one.",
  credential_forbidden: "knows this key, but the key has no permission to list models. Check its permissions and project on the provider's site.",
};

/** NVIDIA shows its model list to anyone, so finding models says nothing about the key. */
export const KEY_UNCHECKED = "NVIDIA lists its models without checking the key. Your first message will show whether the key works.";

/** Key first, then a model from the provider's own list, then the limits and prices used for budgets. */
export function CloudSetup({ onSaved }: { onSaved: (name: string) => Promise<void> }) {
  const [kind, setKind] = useState("");
  const [models, setModels] = useState<Advertised[] | null>(null);
  const [form, setForm] = useState({ id: "", tier: "medium", context: "", output: "", input: "", out: "", write: "", free: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const key = useRef<HTMLInputElement>(null);
  const provider = CLOUD.find(p => p.kind === kind);

  function choose(next: string) {
    if (key.current) key.current.value = "";
    setKind(next); setModels(null); setError(""); setForm({ id: "", tier: "medium", context: "", output: "", input: "", out: "", write: "", free: false });
  }
  function pick(id: string) {
    const m = models?.find(item => item.id === id);
    setForm(previous => ({ ...previous, id, context: String(m?.context_limit ?? ""), output: String(m?.output_limit ?? ""),
      input: m?.input_usd_per_million ?? "", out: m?.output_usd_per_million ?? "", write: m?.cache_write_usd_per_million ?? "", free: false }));
  }
  const zeroPriced = form.input !== "" && form.out !== "" && Number(form.input) === 0 && Number(form.out) === 0;
  const asksWrite = billsCacheWrites(kind) && !zeroPriced;
  async function findModels() {
    setBusy(true); setError("");
    try {
      const result = await api<{ health: string; models: Advertised[] }>("/v1/providers/preview", { kind, api_key: key.current?.value.replace(/\s+/g, "") });
      if (KEY_PROBLEMS[result.health]) setError(`${provider?.name} ${KEY_PROBLEMS[result.health]}`);
      else if (result.health !== "metadata_accessible") setError(`Could not reach ${provider?.name}. Check your internet connection and try again.`);
      else if (!result.models.length) setError("This key has no models available.");
      else setModels(result.models);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function save() {
    if (!provider) return;
    setBusy(true); setError("");
    try {
      await api("/v1/providers", { name: provider.name, kind, api_key: key.current?.value.replace(/\s+/g, ""), models: [{
        alias: alias(form.id), provider_model_id: form.id, tier: form.tier,
        context_limit: Number(form.context), output_limit: Number(form.output),
        input_micro_usd_per_1k: microPer1k(form.input), output_micro_usd_per_1k: microPer1k(form.out),
        ...(asksWrite ? { cache_write_micro_usd_per_1k: microPer1k(form.write) } : {}),
        ...(zeroPriced && form.free ? { free_quota_confirmed: true } : {}),
        price_source: provider.prices, price_checked_on: new Date().toISOString().slice(0, 10),
        token_parameter: kind === "openai" || kind === "groq" ? "max_completion_tokens" : "max_tokens",
      }] });
      const name = provider.name;
      choose("");
      await onSaved(name);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return <div className="setup-stack">
    <div className="cloud-cards" role="group" aria-label="Cloud provider">{CLOUD.map(p =>
      <button type="button" key={p.kind} className="cloud-card" aria-pressed={kind === p.kind} disabled={busy} onClick={() => choose(p.kind)}>
        <Cloud size={17} aria-hidden="true" />{p.name}</button>)}</div>
    {provider && <form className="setup-choice" onSubmit={e => { e.preventDefault(); void (models ? save() : findModels()); }}>
      <label>{provider.name} API key<input ref={key} type="password" autoComplete="off" required maxLength={4096}
        onChange={() => { if (models) setModels(null); }} /></label>
      <p className="small-copy">The key is encrypted on this computer. <a className="text-link" href={provider.keys} target="_blank" rel="noreferrer">Get a key <ArrowUpRight size={12} /></a></p>
      {models && kind === "nvidia" && <p className="small-copy">{KEY_UNCHECKED}</p>}
      {models && <><label>Model<input required list="setup-model-ids" placeholder="Type to search" value={form.id} onChange={e => pick(e.target.value)} /></label>
        <datalist id="setup-model-ids">{models.map(m => <option key={m.id} value={m.id} />)}</datalist>
        {form.id && !models.some(m => m.id === form.id) && <p className="small-copy">Choose one of the {models.length} models this key can use.</p>}
        <p className="small-copy">OpenFlow uses these limits and prices to keep you inside your budget. Check them on the <a className="text-link" href={provider.prices} target="_blank" rel="noreferrer">{provider.name} price page <ArrowUpRight size={12} /></a>.</p>
        <div className="form-grid">
          <label>Input price, USD per 1M tokens<input required type="number" min="0" step="any" value={form.input} onChange={e => setForm({ ...form, input: e.target.value })} /></label>
          <label>Output price, USD per 1M tokens<input required type="number" min="0" step="any" value={form.out} onChange={e => setForm({ ...form, out: e.target.value })} /></label>
          {asksWrite && <CacheWritePrice label="Cache-write price, USD per 1M tokens" value={form.write} input={form.input} onChange={write => setForm({ ...form, write })} />}
          <label>Context size, tokens<input required type="number" min="1" value={form.context} onChange={e => setForm({ ...form, context: e.target.value })} /></label>
          <label>Longest reply, tokens<input required type="number" min="1" value={form.output} onChange={e => setForm({ ...form, output: e.target.value })} /></label>
          <label>Use it for<select value={form.tier} onChange={e => setForm({ ...form, tier: e.target.value })}>
            <option value="small">Simple work</option><option value="medium">Everyday work</option><option value="large">Hard work</option></select></label>
        </div>
        {zeroPriced && <FreeQuota checked={form.free} onChange={free => setForm({ ...form, free })} />}</>}
      {error && <p className="notice error" role="alert">{error}</p>}
      <div className="button-row"><button type="button" className="button secondary" disabled={busy} onClick={() => choose("")}>Cancel</button>
        <button className="button primary" disabled={busy || Boolean(models && !models.some(m => m.id === form.id))}>
          {busy ? "Checking…" : models ? `Connect ${provider.name}` : "Find models"}</button></div>
    </form>}
  </div>;
}
