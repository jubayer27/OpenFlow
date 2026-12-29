"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Check, Download, Square } from "lucide-react";
import { api } from "../lib/api";
import { making, type Quality, type Tools } from "../lib/videos";

/** The state of the voice and the video model, refreshed while one of them is being installed. */
export function useTools(fail: (error: unknown) => void) {
  const [tools, setTools] = useState<Tools | null>(null);
  const refresh = useCallback(() => api<Tools>("/v1/video-tools").then(setTools).catch(fail), [fail]);
  useEffect(() => { void refresh(); }, [refresh]);
  const working = tools?.voice.job?.status === "running" || tools?.setup.job?.status === "running";
  useEffect(() => {
    if (!working) return;
    const poll = setInterval(() => void refresh(), 1500);
    return () => clearInterval(poll);
  }, [working, refresh]);
  return { tools, setTools, refresh };
}

const CHOICES: Record<Quality, [string, string, string]> = {
  pictures: ["Moving pictures", "AI pictures with a slow camera move. The fastest choice.", "moving pictures"],
  standard: ["Video clips", "Real movement in every AI scene, with Wan 2.2 5B.", "video clips"],
  high: ["Best video clips", "The larger Wan 2.2 14B, for a more natural look.", "best video clips"],
};
const ABILITIES = { standard: "Video clips, Wan 2.2 5B", high: "Best video clips, Wan 2.2 14B", picture: "First pictures, FLUX.2 Klein 4B", speech: "Speaking person, Wan 2.2 S2V" } as const;

/** Finds what this computer can run, then installs and downloads it with one button. */
export default function ClipSetup({ tools, onChanged, refresh, fail, open }: { tools: Tools; onChanged: (tools: Tools) => void; refresh: () => Promise<void>; fail: (e: unknown) => void; open?: boolean }) {
  const { setup, engine } = tools;
  const makes = making(tools);
  const [picked, setPicked] = useState<Quality | null>(null);
  const [speech, setSpeech] = useState(false);
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const chosen = picked || makes || setup.recommended;
  const choice = setup.choices.find(c => c.id === chosen);
  const running = setup.job?.status === "running";
  const download = (choice?.download_gb || 0) + (speech ? setup.speech.download_gb : 0);
  const full = download + 5 > setup.disk_free_gb;
  const speaks = engine.abilities.speech?.ready;

  async function run(step: () => Promise<unknown>) {
    setBusy(true);
    try { await step(); await refresh(); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  const start = () => run(async () => {
    if (choice?.ready && !speech) onChanged(await api<Tools>("/v1/video-tools", { quality: chosen }, "PUT"));
    else await api("/v1/video-tools/setup", { choice: chosen, speech });
  });

  const name = setup.computer.name.replace(/^(cuda:\d+|mps)\s*/i, "") || "This computer";
  return <details className="card padded video-setup" open={open || running || undefined}>
    <summary>AI clips, optional: {running ? "being set up" : makes ? `ready, ${CHOICES[makes][2]}` : "not set up"}</summary>
    {running ? <div className="video-progress"><progress max={100} value={setup.job!.percent} aria-label="Setup progress" />
      <p role="status">{setup.job!.message}</p>
      <p className="small-copy">You can use OpenFlow in the meantime. Keep it open until this is done.</p>
      <button type="button" className="button secondary" onClick={() => void run(() => api("/v1/video-tools/setup/cancel", {}))}><Square size={13} aria-hidden="true" />Stop</button></div>
    : <>
      {setup.job && <p className={`notice ${setup.job.status === "failed" ? "error" : ""}`} role="status">{setup.job.message}</p>}
      {setup.possible ? <>
        <p className="small-copy">{name} with {setup.computer.graphics_gb} GB{setup.computer.kind === "nvidia" ? " of graphics memory" : ""}. {setup.recommended ? "OpenFlow picked what fits. Everything is free and stays on this computer." : "This is less memory than the AI models need, so they may stop with an error."}</p>
        <fieldset className="video-choices" disabled={busy}><legend>What to install</legend>{setup.choices.map(c => <label key={c.id} className={c.id === chosen ? "chosen" : ""}>
          <input type="radio" name="clip-choice" checked={c.id === chosen} onChange={() => setPicked(c.id)} />
          <span><strong>{CHOICES[c.id][0]}{c.id === setup.recommended && <span className="badge success">Recommended</span>}{!c.fits && <span className="badge">May not fit</span>}</strong>
            <small>{CHOICES[c.id][1]}{setup.computer.kind === "apple" && c.id === "standard" ? " Slow on a Mac." : ""}</small>
            <small>{c.ready ? "Installed" : `Downloads ${c.download_gb} GB`}</small></span></label>)}</fieldset>
        {setup.speech.fits && !speaks && <label className="task-check"><input type="checkbox" checked={speech} disabled={busy} onChange={e => setSpeech(e.target.checked)} />Also let a photo speak with moving lips, up to {setup.speech.download_gb} GB more</label>}
        {full && !choice?.ready && <p className="notice">This disk has {setup.disk_free_gb} GB free, which is too little for this choice.</p>}
        {chosen && !(choice?.ready && !speech && chosen === makes) && <button type="button" className="button primary" disabled={busy || (full && !choice?.ready)} onClick={() => void start()}><Download size={15} aria-hidden="true" />{choice?.ready && !speech ? "Use this" : "Set up AI clips"}</button>}
      </> : <p className="small-copy">{engine.connected && !engine.this_computer ? `Connected to ComfyUI ${engine.version} on ${new URL(tools.engine_url).host}. Download missing files on that computer.`
        : "This computer has no graphics card that can make AI clips. Animated graphics, free photos and your files still work. For AI clips, use another computer or rent one, and enter its address below."}</p>}
    </>}
    <EngineAddress tools={tools} onSaved={onChanged} fail={fail} />
    {tools.managed && !running && (removing ? <div className="video-confirm"><button type="button" className="button danger small" disabled={busy} onClick={() => void run(async () => { onChanged(await api<Tools>("/v1/video-tools/setup/remove", {})); setRemoving(false); })}>Delete the models</button>
      <button type="button" className="button secondary small" onClick={() => setRemoving(false)}>Keep</button></div>
      : <button type="button" className="text-button" onClick={() => setRemoving(true)}>Remove AI clips from this computer</button>)}
  </details>;
}

/** Real photos and films from the internet. Only the search words are sent. */
export function StockOptions({ tools, onSaved, fail }: { tools: Tools; onSaved: (tools: Tools) => void; fail: (e: unknown) => void }) {
  const [key, setKey] = useState("");
  /** The new choice, shown while it is being saved. */
  const [wanted, setWanted] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  async function save(changes: object) {
    setBusy(true);
    try { onSaved(await api<Tools>("/v1/video-tools", changes, "PUT")); setKey(""); } catch (e) { fail(e); } finally { setBusy(false); setWanted(null); }
  }
  return <div className="video-stock">
    <label className="task-check"><input type="checkbox" checked={wanted ?? tools.stock} disabled={busy} onChange={e => { setWanted(e.target.checked); void save({ stock: e.target.checked }); }} />Use free photos and films from the internet</label>
    {tools.stock && <><p className="small-copy">Only a few search words from your script are sent. Photos come from <a className="text-link" href="https://openverse.org" target="_blank" rel="noreferrer">Openverse</a>, which does not endorse OpenFlow, under licences that allow commercial use{tools.pexels ? <>, and first from <a className="text-link" href="https://www.pexels.com" target="_blank" rel="noreferrer">Pexels</a></> : ""}.</p>
      <details><summary>{tools.pexels ? "Pexels films are on" : "Add films from Pexels"}</summary>
        {tools.pexels ? <button type="button" className="text-button" disabled={busy} onClick={() => void save({ pexels_key: "" })}>Remove my Pexels key</button>
          : <><p className="small-copy">Pexels has free films that fit most topics. Create a free key at <a className="text-link" href="https://www.pexels.com/api/" target="_blank" rel="noreferrer">pexels.com/api</a> and paste it here. It stays on this computer.</p>
            <div className="form-grid"><label>Pexels key<input type="password" autoComplete="off" maxLength={100} value={key} onChange={e => setKey(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }} /></label>
              <button type="button" className="button secondary" disabled={busy || key.trim().length < 20} onClick={() => void save({ pexels_key: key.trim() })}>Save key</button></div></>}</details></>}
  </div>;
}

function EngineAddress({ tools, onSaved, fail }: { tools: Tools; onSaved: (tools: Tools) => void; fail: (e: unknown) => void }) {
  const [url, setUrl] = useState(tools.engine_url);
  const [busy, setBusy] = useState(false);
  const { engine } = tools;
  const own = engine.connected && !tools.managed;
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true);
    try { onSaved(await api<Tools>("/v1/video-tools", { engine_url: url }, "PUT")); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  return <details className="video-own"><summary>Use your own ComfyUI or a rented one</summary>
    <p className="small-copy">Enter the address of a running <a className="text-link" href="https://www.comfy.org/download" target="_blank" rel="noreferrer">ComfyUI</a>. A server on the internet needs https.</p>
    <form onSubmit={save} className="form-grid">
      <label>ComfyUI address<input required maxLength={300} value={url} onChange={e => setUrl(e.target.value)} /></label>
      <button className="button secondary" disabled={busy}>{busy ? "Checking…" : "Save and check"}</button>
    </form>
    {own ? <><p className="small-copy">Connected to ComfyUI {engine.version}. {engine.device} {engine.memory_gb ? `(${engine.memory_gb} GB)` : ""}</p>
      {(["standard", "high", "picture", "speech"] as const).map(name => { const ability = engine.abilities[name]; return ability && <div key={name} className="video-ability">
        <strong>{ability.ready && <Check size={14} aria-hidden="true" />}{ABILITIES[name]}: {ability.ready ? "ready" : `${ability.missing.length} files missing`}</strong>
        {!ability.ready && <ul>{ability.missing.map(item => <li key={item.file}><a className="text-link" href={item.url} target="_blank" rel="noreferrer">{item.file}</a> into <code>models/{item.folder}</code></li>)}</ul>}</div>; })}</>
      : !tools.managed && <p className="notice">No ComfyUI answers at {tools.engine_url}.</p>}
  </details>;
}
