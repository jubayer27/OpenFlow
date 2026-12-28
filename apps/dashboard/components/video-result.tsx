"use client";

import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, Clapperboard, Download, RotateCcw, Square } from "lucide-react";
import { api } from "../lib/api";
import { clock, type Style, type Tools, type Video } from "../lib/videos";
import { autoBody, checkBody, CheckerChoice, type StepProps, type Writer } from "./videos";

const HOW: Record<string, string> = { generated: "New AI clip", speaks: "Person speaking", photo_moved: "Moving picture", photo: "Your photo", file_instead: "Your picture, no video model",
  file: "Your file", card: "Text card", card_instead: "Text card, no video model" };

export default function VideoStep({ video, writer, busy, edit, act, fail, go }: StepProps) {
  const [tools, setTools] = useState<Tools | null>(null);
  const player = useRef<HTMLVideoElement>(null);
  const refresh = useCallback(() => api<Tools>("/v1/video-tools").then(setTools).catch(fail), [fail]);
  useEffect(() => { void refresh(); }, [refresh]);
  const installing = tools?.voice.job?.status === "running";
  useEffect(() => {
    if (!installing) return;
    const poll = setInterval(() => void refresh(), 1500);
    return () => clearInterval(poll);
  }, [installing, refresh]);

  const running = video.job?.status === "running";
  const speaks = video.style.voice !== "none" && video.scenes.some(s => s.narration && !s.clip_sound);
  const needsVoice = !!tools && video.scenes.length > 0 && speaks && !tools.voice.installed;
  const make = () => video.scenes.length ? act("render", "/render", checkBody(writer)) : act("render", "/auto", autoBody(writer));
  async function remake(sceneId: string) {
    edit({ scenes: video.scenes.map(s => s.id === sceneId ? { ...s, take: s.take + 1 } : s) });
    await make();
  }
  const made = video.video;
  const file = `/api/v1/videos/${video.id}/file?v=${made?.id}`;
  return <>
    {made && <section className="card padded video-result" aria-labelledby="result-heading">
      <video ref={player} key={made.id} controls playsInline preload="metadata" src={file} poster={`/api/v1/videos/${video.id}/poster?v=${made.id}`} style={{ aspectRatio: `${made.width}/${made.height}` }} />
      <div><h3 id="result-heading">Your video</h3>
        <p className="small-copy">{clock(made.seconds)}, {made.width} × {made.height}, {(made.bytes / 1e6).toFixed(1)} MB</p>
        {!made.current && !running && <p className="notice" role="status">You changed something after this video was made. Make it again to see the change.</p>}
        <ul className="video-checks" aria-label="Checks">{made.checks.map(check => <li key={check.text} className={check.ok ? "" : "warn"}>{check.ok ? <Check size={15} aria-label="Passed" /> : <AlertTriangle size={15} aria-label="Look at this" />}{check.text}</li>)}</ul>
        <a className="button primary" href={file} download={`${video.brief.topic.replace(/[^\p{L}\p{N}]+/gu, "-").slice(0, 60) || "video"}.mp4`}><Download size={15} aria-hidden="true" />Download</a>
      </div>
      <ol className="video-parts" aria-label="Scenes in this video">{made.scenes.map((part, i) => {
        const scene = video.scenes.find(s => s.id === part.id);
        const model = ["generated", "speaks", "photo_moved"].includes(part.how);
        return <li key={part.id}><button type="button" onClick={() => { if (player.current) { player.current.currentTime = part.start + 0.05; void player.current.play().catch(() => undefined); } }}>{clock(part.start)}</button>
          <span><strong>{scene?.heading || scene?.narration || `Scene ${i + 1}`}</strong><small>{HOW[part.how] || part.how}{part.tries && part.tries > (part.how === "generated" ? 2 : 1) ? ", improved automatically" : ""}</small></span>
          {scene && model && <button type="button" className="button secondary small" disabled={running || !!busy} onClick={() => void remake(part.id)}><RotateCcw size={13} aria-hidden="true" />New take</button>}</li>;
      })}</ol>
    </section>}

    <section className="card padded">
      <h3>{made ? "Make it again" : "Make the video"}</h3>
      {running ? <div className="video-progress"><progress max={100} value={video.job!.percent} aria-label="Video progress" />
        <p role="status">{video.job!.message}… {video.job!.percent}%</p>
        <p className="small-copy">You can leave this page. OpenFlow keeps working while it is open.</p>
        <button type="button" className="button secondary" onClick={() => void api(`/v1/videos/${video.id}/render/cancel`, {}).catch(fail)}><Square size={13} aria-hidden="true" />Stop</button></div>
        : <>
          {video.job?.status === "failed" && <p className="notice error" role="alert">{video.job.message}</p>}
          {video.job?.status === "cancelled" && <p className="notice" role="status">{video.job.message}</p>}
          {tools && <Readiness {...{ video, tools, writer, needsVoice, refresh, fail }} />}
          <button type="button" className="button primary" disabled={!tools || needsVoice || !!busy} onClick={() => void make()}><Clapperboard size={15} aria-hidden="true" />{made ? "Make the video again" : "Make the video"}</button>
          {made && <p className="small-copy">Only scenes that changed are made again.</p>}
        </>}
    </section>
    {tools && <StyleOptions style={video.style} tools={tools} hasMusic={video.assets.some(a => a.role === "music")} onChange={style => edit({ style })} />}
    {tools && <EngineSettings tools={tools} onSaved={setTools} fail={fail} />}
    <div className="button-row"><button type="button" className="text-button" onClick={() => go(2)}>Back to the scenes</button></div>
  </>;
}

function Readiness({ video, tools, writer, needsVoice, refresh, fail }: { video: Video; tools: Tools; writer: Writer; needsVoice: boolean; refresh: () => Promise<void>; fail: (e: unknown) => void }) {
  const { voice, engine } = tools;
  const clips = video.scenes.filter(s => s.visual === "generate" || s.animate).length;
  const speaking = video.scenes.filter(s => s.visual === "presenter").length;
  const films = engine.abilities.standard?.ready || engine.abilities.high?.ready;
  return <div className="video-ready">
    {needsVoice && (voice.supported ? <div className="notice" role="status"><span>{voice.job?.status === "running" ? `Downloading the voice, ${voice.job.percent}%` : `The voice is a one-time download of ${voice.download_mb} MB. It then runs on this computer for free.`}</span>
      {voice.job?.status !== "running" && <button type="button" className="button primary small" onClick={() => void api("/v1/video-tools/voice", {}).then(refresh).catch(fail)}>Install the voice</button>}</div>
      : <p className="notice">The voice does not run on this Mac. Choose &quot;No voice&quot; under Look and sound.</p>)}
    {voice.job?.status === "failed" && <p className="notice error" role="alert">{voice.job.message}</p>}
    {clips > 0 && !films && <p className="notice">{clips === 1 ? "One scene needs" : `${clips} scenes need`} an AI clip, and no video model is ready. They will show {video.scenes.some(s => s.animate) ? "your picture or " : ""}a text card for now. Set up the video model below.</p>}
    {speaking > 0 && !engine.abilities.speech?.ready && <p className="notice">The speaking model is not ready, so {speaking === 1 ? "one scene shows" : `${speaking} scenes show`} the photo without moving lips.</p>}
    {(clips > 0 && films || speaking > 0 && engine.abilities.speech?.ready) && <p className="small-copy">Each AI clip can take several minutes, depending on your graphics card.</p>}
    {(clips > 0 || speaking > 0) && <CheckerChoice writer={writer} />}
    {!engine.this_computer && engine.connected && <p className="notice">Pictures, voice and descriptions for AI clips are sent to {new URL(tools.engine_url).host}.</p>}
  </div>;
}

function StyleOptions({ style, tools, hasMusic, onChange }: { style: Style; tools: Tools; hasMusic: boolean; onChange: (style: Style) => void }) {
  const set = (changes: Partial<Style>) => onChange({ ...style, ...changes });
  return <details className="card padded"><summary>Look and sound</summary><div className="form-grid">
    <label>Voice<select value={style.voice} onChange={e => set({ voice: e.target.value })}><option value="none">No voice, text only</option>
      {[...new Set(tools.voices.map(v => v.language))].map(language => <optgroup key={language} label={language}>{tools.voices.filter(v => v.language === language).map(v => <option key={v.id} value={v.id}>{v.name}</option>)}</optgroup>)}</select></label>
    <label>Between scenes<select value={style.transition} onChange={e => set({ transition: e.target.value as Style["transition"] })}><option value="fade">Fade</option><option value="slide">Slide</option><option value="cut">Straight cut</option></select></label>
    <label>Color for highlights<input type="color" value={style.accent} onChange={e => set({ accent: e.target.value })} /></label>
    {hasMusic && <label>Music volume, {style.music_volume}%<input type="range" min={0} max={100} value={style.music_volume} onChange={e => set({ music_volume: Number(e.target.value) })} /></label>}
    <label className="video-wide">Look of AI clips<input maxLength={300} value={style.look} onChange={e => set({ look: e.target.value })} /></label>
    <label className="task-check"><input type="checkbox" checked={style.captions} onChange={e => set({ captions: e.target.checked })} />Show captions</label>
    <label className="task-check"><input type="checkbox" checked={style.show_logo} onChange={e => set({ show_logo: e.target.checked })} />Show my logo</label>
  </div></details>;
}

const ABILITIES = { standard: ["Standard quality", "Wan 2.2 5B. Fits graphics cards from 8 GB."], high: ["High quality", "Wan 2.2 14B. Best with 24 GB or more."],
  picture: ["First pictures", "FLUX.2 Klein 4B. Draws and checks a still before each clip, and copies the look of your product or person. Fits 8 GB."],
  speech: ["Speaking person", "Wan 2.2 S2V. Moves the lips of a photo to the voice."] } as const;

function EngineSettings({ tools, onSaved, fail }: { tools: Tools; onSaved: (tools: Tools) => void; fail: (e: unknown) => void }) {
  const [url, setUrl] = useState(tools.engine_url);
  const [quality, setQuality] = useState(tools.quality);
  const [busy, setBusy] = useState(false);
  const { engine } = tools;
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true);
    try { onSaved(await api<Tools>("/v1/video-tools", { engine_url: url, quality }, "PUT")); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  return <details className="card padded"><summary>Video model: {engine.connected ? (engine.abilities.standard?.ready || engine.abilities.high?.ready ? "ready" : "ComfyUI found, model files missing") : "not connected"}</summary>
    <p className="small-copy">AI clips are made by free open models, Wan 2.2 and FLUX.2 Klein, inside <a className="text-link" href="https://www.comfy.org/download" target="_blank" rel="noreferrer">ComfyUI</a>. Install and start ComfyUI on a computer with a strong graphics card, or enter the https address of one you rent. Then add the model files listed here.</p>
    <form onSubmit={save} className="form-grid">
      <label>ComfyUI address<input required maxLength={300} value={url} onChange={e => setUrl(e.target.value)} /></label>
      <label>Quality<select value={quality} onChange={e => setQuality(e.target.value as Tools["quality"])}><option value="standard">Standard, faster</option><option value="high">High, needs a larger card</option></select></label>
      <button className="button secondary" disabled={busy}>{busy ? "Checking…" : "Save and check"}</button>
    </form>
    {engine.connected ? <><p className="small-copy">Connected to ComfyUI {engine.version}. {engine.device} {engine.memory_gb ? `(${engine.memory_gb} GB)` : ""}</p>
      {(["standard", "high", "picture", "speech"] as const).map(name => { const ability = engine.abilities[name]; return ability && <div key={name} className="video-ability">
        <strong>{ability.ready && <Check size={14} aria-hidden="true" />}{ABILITIES[name][0]}: {ability.ready ? "ready" : `${ability.missing.length} files missing`}</strong><small>{ABILITIES[name][1]}</small>
        {!ability.ready && <ul>{ability.missing.map(item => <li key={item.file}><a className="text-link" href={item.url} target="_blank" rel="noreferrer">{item.file}</a> into <code>models/{item.folder}</code></li>)}</ul>}</div>; })}</>
      : <p className="notice">ComfyUI does not answer at {tools.engine_url}. You can still make a video from your files and text cards.</p>}
  </details>;
}
