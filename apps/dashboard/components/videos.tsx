"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Check, Clapperboard, Film, Lightbulb, Trash2, Upload } from "lucide-react";
import { api, type Model } from "../lib/api";
import { type Brief, type Edits, FORMATS, type Format, guessRole, type Role, ROLES, rolesFor, sendFile, type Style, THEMES, type Video, type VideoSummary } from "../lib/videos";
import { FilesList, FilesStep, ScriptStep, Thumb } from "./video-script";
import ScenesStep from "./video-scenes";
import VideoStep, { StyleOptions } from "./video-result";
import ClipSetup, { StockOptions, useTools } from "./video-setup";

const LANGUAGES = ["English", "Spanish", "French", "Hindi", "Italian", "Portuguese", "Arabic", "Bengali", "German", "Malay"];
const STEPS = ["Script", "Your files", "Scenes", "Video"];
/** The brand kit is a project that only holds files and a style. */
const BRAND_ID = `vid-${"0".repeat(32)}`;
const WRITER_KEY = "openflow-video-writer";
const CHECKER_KEY = "openflow-video-checker";

export type Writer = { models: Model[]; model?: Model; setModel: (id: string) => void; cap: string; setCap: (cap: string) => void;
  /** Models that can see, and the one that checks every new picture and clip. */
  seers: Model[]; checker?: Model; setChecker: (id: string) => void; checkCap: string; setCheckCap: (cap: string) => void };
const paid = (model?: Model) => !!model && !model.local && (model.input_micro_usd_per_1k > 0 || model.output_micro_usd_per_1k > 0);

/** The language model that writes. Paid models need a limit for each step. */
function useWriter(): Writer {
  const [models, setModels] = useState<Model[]>([]);
  const [chosen, setChosen] = useState("");
  const [cap, setCap] = useState("0.10");
  const [checking, setChecking] = useState("");
  const [checkCap, setCheckCap] = useState("0.25");
  useEffect(() => {
    void api<{ models: Model[] }>("/v1/models").then(result => {
      setModels(result.models.filter(m => m.enabled && !m.synthetic));
      try { setChosen(localStorage.getItem(WRITER_KEY) || ""); setChecking(localStorage.getItem(CHECKER_KEY) || ""); } catch { /* The first model is used. */ }
    }).catch(() => setModels([]));
  }, []);
  const model = models.find(m => m.id === chosen) || models.find(m => m.local) || models[0];
  const seers = models.filter(m => m.supports_vision);
  // A paid model never starts to check by itself.
  const checker = checking === "none" ? undefined : seers.find(m => m.id === checking) || seers.find(m => m.local) || seers.find(m => !paid(m));
  const keep = (key: string, id: string) => { try { localStorage.setItem(key, id); } catch { /* Only this visit remembers it. */ } };
  return { models, model, cap, setCap, setModel: id => { setChosen(id); keep(WRITER_KEY, id); },
    seers, checker, checkCap, setCheckCap, setChecker: id => { setChecking(id); keep(CHECKER_KEY, id); } };
}

export default function Videos({ id }: { id?: string }) {
  const writer = useWriter();
  return id ? <Studio key={id} id={id === "brand" ? BRAND_ID : id} writer={writer} /> : <Start writer={writer} />;
}

export function BriefFields({ brief, onChange }: { brief: Brief; onChange: (brief: Brief) => void }) {
  return <div className="form-grid video-brief">
    <label>Length<select value={brief.seconds} onChange={e => onChange({ ...brief, seconds: Number(e.target.value) })}>
      {[...new Set([15, 30, 45, 60, 90, 120, 180, 300, 600, brief.seconds])].sort((a, b) => a - b).map(s =>
        <option key={s} value={s}>{s < 120 ? `${s} seconds` : `${s / 60} minutes`}</option>)}</select></label>
    <label>Shape<select value={brief.format} onChange={e => onChange({ ...brief, format: e.target.value as Format })}>
      {Object.entries(FORMATS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    <label>Language<input list="video-languages" maxLength={40} required value={brief.language} onChange={e => onChange({ ...brief, language: e.target.value })} />
      <datalist id="video-languages">{LANGUAGES.map(l => <option key={l} value={l} />)}</datalist></label>
    <label>Tone<input maxLength={100} value={brief.tone} onChange={e => onChange({ ...brief, tone: e.target.value })} /></label>
    <label className="video-wide">Who is it for? (optional)<input maxLength={200} value={brief.audience} placeholder="For example: new gardeners" onChange={e => onChange({ ...brief, audience: e.target.value })} /></label>
  </div>;
}

export function WriterChoice({ writer }: { writer: Writer }) {
  if (!writer.models.length) return <p className="small-copy">To write with AI, <Link className="text-link" href="/providers">connect a model</Link> first.</p>;
  return <div className="video-writer">
    <label>Writing model<select value={writer.model?.id} onChange={e => writer.setModel(e.target.value)}>
      {writer.models.map(m => <option key={m.id} value={m.id}>{m.provider_model_id || m.id}{m.local ? " (this computer)" : ""}</option>)}</select></label>
    {needsCap(writer) && <label>Limit for each step, USD<input type="number" min="0.001" step="0.001" required value={writer.cap} onChange={e => writer.setCap(e.target.value)} /></label>}
  </div>;
}

export function CheckerChoice({ writer }: { writer: Writer }) {
  if (!writer.seers.length) return <p className="small-copy">To check every AI picture and clip automatically, connect a model that can see, such as <code>qwen3-vl:8b</code> in Ollama.</p>;
  return <div className="video-writer">
    <label>Checks AI pictures and clips<select value={writer.checker?.id || "none"} onChange={e => writer.setChecker(e.target.value)}>
      <option value="none">No automatic checks</option>
      {writer.seers.map(m => <option key={m.id} value={m.id}>{m.provider_model_id || m.id}{m.local ? " (this computer)" : ""}</option>)}</select></label>
    {writer.checker && !writer.checker.local && <p className="small-copy">This online model receives the new pictures, and your photo when a scene copies it.</p>}
    {paid(writer.checker) && <label>Limit for all checks of one video, USD<input type="number" min="0.001" step="0.001" required value={writer.checkCap} onChange={e => writer.setCheckCap(e.target.value)} /></label>}
  </div>;
}

export const needsCap = ({ model }: Writer) => paid(model);
export const checkBody = (writer: Writer) => writer.checker ? { check: { model: writer.checker.id, usd_cap: paid(writer.checker) ? writer.checkCap || "0" : "0" } } : {};
/** From the script to the finished video without a question in between. */
export const autoBody = (writer: Writer) => ({ ...(writer.model ? writerBody(writer) : {}), ...checkBody(writer) });
export const writerBody = (writer: Writer) => ({ model: writer.model?.id, usd_cap: needsCap(writer) ? writer.cap || "0" : "0" });

function Start({ writer }: { writer: Writer }) {
  const router = useRouter();
  const [theme, setTheme] = useState<Style["theme"] | "">("");
  const [brief, setBrief] = useState<Brief>({ topic: "", audience: "", tone: "clear and friendly", seconds: 45, format: "portrait", language: "English" });
  const [topics, setTopics] = useState<string[]>([]);
  const [videos, setVideos] = useState<VideoSummary[] | null>(null);
  const [script, setScript] = useState("");
  const [files, setFiles] = useState<{ file: File; role: Role; note: string }[]>([]);
  const picker = useRef<HTMLInputElement>(null);
  const [kit, setKit] = useState<Video | null>(null);
  const [useKit, setUseKit] = useState(true);
  const [remember, setRemember] = useState(false);
  const [more, setMore] = useState(false);
  const fail = useCallback((e: unknown) => setError((e as Error).message), []);
  const { tools, setTools, refresh: refreshTools } = useTools(fail);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState("");
  const refresh = useCallback(() => api<{ videos: VideoSummary[] }>("/v1/videos").then(r => setVideos(r.videos)).catch(e => setError((e as Error).message)), []);
  useEffect(() => { void refresh(); void api<Video>("/v1/video-brand").then(setKit).catch(() => undefined); }, [refresh]);

  async function suggest() {
    setBusy("topics"); setError("");
    try { setTopics((await api<{ topics: string[] }>("/v1/video-tools/topics", { ...writerBody(writer), subject: brief.topic })).topics); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function create(automatic: boolean) {
    setBusy("Creating…"); setError("");
    let id = "";
    try {
      let video = await api<Video>(`/v1/videos?brand=${!!kit?.revision && useKit}`, brief);
      id = video.id;
      const changes = { ...(script.trim() ? { script } : {}), ...(theme ? { style: { ...video.style, theme } } : {}) };
      if (Object.keys(changes).length) video = await api<Video>(`/v1/videos/${id}`, { revision: video.revision, ...changes }, "PATCH");
      for (const { file, role, note } of files) {
        try { video = await sendFile(id, file, percent => setBusy(`Adding ${file.name}, ${percent}%`), role); }
        catch (e) { throw new Error(`${file.name}: ${(e as Error).message}`); }
        const added = video.assets.at(-1);
        if (note.trim() && added) await api(`/v1/videos/${id}/assets/${added.id}`, { note }, "PATCH");
      }
      if (remember && keepable) await api(`/v1/videos/${id}/keep`, {});
      if (automatic) await api(`/v1/videos/${id}/auto`, autoBody(writer));
      router.push(`/videos/${id}`);
    } catch (e) {
      // Everything is still in the form, so a half-filled video is not kept.
      if (id) await api(`/v1/videos/${id}/delete`, {}).catch(() => undefined);
      setError((e as Error).message); setBusy("");
    }
  }
  const keepable = files.some(f => ["person", "logo", "music"].includes(f.role));
  const change = (index: number, changes: { role?: Role; note?: string }) => setFiles(list => list.map((item, i) => i === index ? { ...item, ...changes } : item));
  async function remove(id: string) {
    setError("");
    try { await api(`/v1/videos/${id}/delete`, {}); setRemoving(""); await refresh(); } catch (e) { setError((e as Error).message); }
  }

  const scriptField = <label>Your script{writer.models.length > 0 ? " (optional)" : ""}<textarea maxLength={12000} required={!writer.models.length} value={script} placeholder={writer.models.length ? "Leave this empty and the model writes it" : "Paste the words that will be spoken"} onChange={e => setScript(e.target.value)} /></label>;
  const named = (model: Model) => `${model.provider_model_id || model.id}${model.local ? " on this computer" : ""}`;
  const downloads = !tools ? [] : [tools.graphics.installed ? "" : `the graphics engine, ${tools.graphics.download_mb} MB,`,
    tools.voice.installed || !tools.voice.supported ? "" : `the voice, ${tools.voice.download_mb} MB`].filter(Boolean).map((text, i, all) => all.length === 1 ? text.replace(/,$/, "") : text);
  const summary = [`${brief.seconds < 120 ? `${brief.seconds} seconds` : `${brief.seconds / 60} minutes`}, ${brief.format}, ${brief.language || "no language"}.`,
    writer.model ? `Written by ${named(writer.model)}${needsCap(writer) ? `, for at most $${writer.cap} a step` : ""}.` : "",
    writer.checker ? `Checked by ${named(writer.checker)}${paid(writer.checker) ? `, for at most $${writer.checkCap} a video` : ""}.` : "",
    "With animated graphics, music and sound effects.",
    downloads.length ? `The first video also downloads ${downloads.join(" and ")}.` : ""].filter(Boolean).join(" ");
  return <div className="video-page">
    {error && <p className="notice error" role="alert">{error}</p>}
    <form className="card padded" onSubmit={(event: FormEvent) => { event.preventDefault(); void create(true); }}>
      <h2>New video</h2>
      <label>What is the video about?<textarea className="video-topic" maxLength={300} required value={brief.topic} placeholder="For example: why honeybees dance" onChange={e => setBrief({ ...brief, topic: e.target.value })} /></label>
      {writer.models.length > 0 && <button type="button" className="button secondary" disabled={!!busy || brief.topic.trim().length < 2} onClick={() => void suggest()}>
        <Lightbulb size={15} aria-hidden="true" />{busy === "topics" ? "Thinking of topics…" : "Suggest topics about this"}</button>}
      {topics.length > 0 && <ul className="video-topics" aria-label="Suggested topics">{topics.map(topic => <li key={topic}>
        <button type="button" aria-pressed={brief.topic === topic} onClick={() => setBrief({ ...brief, topic })}>{topic}</button></li>)}</ul>}
      {!writer.models.length && scriptField}
      <div className="video-start-files"><strong>Your files (optional)</strong>
        <p className="small-copy">A face, logo, product pictures, clips or music. Only add people who agreed to be in this video.</p>
        <button type="button" className="button secondary" disabled={!!busy} onClick={() => picker.current?.click()}><Upload size={15} aria-hidden="true" />Add files</button>
        <input ref={picker} type="file" multiple hidden aria-label="Files for the video" accept="image/jpeg,image/png,image/webp,video/*,audio/*"
          onChange={e => { const chosen = [...(e.target.files || [])]; e.target.value = ""; setFiles(list => [...list, ...chosen.map(file => ({ file, role: guessRole(file), note: "" }))]); }} />
        {files.length > 0 && <ul aria-label="Added files">{files.map(({ file, role, note }, index) => <li key={`${file.name}-${index}`}>
          <span>{file.name}</span>
          <select aria-label={`What is ${file.name}?`} value={role} onChange={e => change(index, { role: e.target.value as Role })}>{rolesFor(file.type).map(r => <option key={r} value={r}>{ROLES[r]}</option>)}</select>
          <input aria-label={`How to use ${file.name}`} maxLength={300} value={note} placeholder="How to use it (optional)" onChange={e => change(index, { note: e.target.value })} />
          <button type="button" className="icon-button" aria-label={`Remove ${file.name}`} onClick={() => setFiles(list => list.filter((_, i) => i !== index))}><Trash2 size={16} /></button></li>)}</ul>}
        {keepable && <label className="task-check"><input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)} />Save my face, logo and music in the brand kit for next time</label>}
      </div>
      {kit && (kit.revision > 0 ? <div className="video-kit"><label className="task-check"><input type="checkbox" checked={useKit} onChange={e => setUseKit(e.target.checked)} />Use my brand kit</label>
        {kit.assets.slice(0, 5).map(asset => <span key={asset.id} title={asset.name}><Thumb id={kit.id} asset={asset} /></span>)}
        <Link className="text-link" href="/videos/brand">Edit</Link></div>
        : <p className="small-copy"><Link className="text-link" href="/videos/brand">Set up a brand kit</Link> to reuse your face, logo, colors, voice and music in every video.</p>)}
      <details className="video-more" open={more} onToggle={e => setMore(e.currentTarget.open)}><summary>More options</summary>
        {writer.models.length > 0 && scriptField}
        <BriefFields brief={brief} onChange={setBrief} />
        <label>Design<select value={theme || (useKit && kit?.style.theme) || "midnight"} onChange={e => setTheme(e.target.value as Style["theme"])}>{Object.entries(THEMES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <WriterChoice writer={writer} />
        <CheckerChoice writer={writer} />
      </details>
      {tools && <StockOptions tools={tools} onSaved={setTools} fail={fail} />}
      <p className="small-copy">{summary}</p>
      <div className="button-row"><button type="button" className="button secondary" disabled={!!busy || !brief.topic.trim()} onClick={() => void create(false)}>Go step by step</button>
        <button className="button primary" disabled={!!busy} onClick={e => { if (!e.currentTarget.form?.checkValidity()) flushSync(() => setMore(true)); }}><Clapperboard size={15} aria-hidden="true" />{busy || "Make my video"}</button></div>
    </form>
    {tools && <ClipSetup tools={tools} onChanged={setTools} refresh={refreshTools} fail={fail} />}
    {videos && videos.length > 0 && <section className="card" aria-labelledby="videos-heading">
      <div className="card-heading"><h2 id="videos-heading">Your videos</h2></div>
      <ul className="video-list">{videos.map(video => <li key={video.id}>
        <Link href={`/videos/${video.id}`}>
          {video.ready ? <img src={`/api/v1/videos/${video.id}/poster?v=${encodeURIComponent(video.updated_at)}`} alt="" /> : <span className="video-blank"><Film size={18} aria-hidden="true" /></span>}
          <span><strong>{video.topic}</strong><small>{video.running ? "Being made now" : video.ready ? "Ready to watch" : video.scenes ? `${video.scenes} scenes planned` : "Script"} · {new Date(video.updated_at).toLocaleDateString()}</small></span>
        </Link>
        {removing === video.id ? <span className="video-confirm"><button className="button danger small" onClick={() => void remove(video.id)}>Delete with its files</button>
          <button className="button secondary small" onClick={() => setRemoving("")}>Keep</button></span>
          : <button className="icon-button" aria-label={`Delete ${video.topic}`} onClick={() => setRemoving(video.id)}><Trash2 size={16} /></button>}
      </li>)}</ul>
    </section>}
  </div>;
}

export type StepProps = {
  video: Video; writer: Writer; busy: string;
  /** Change fields now and save them shortly after. */
  edit: (changes: Edits) => void;
  /** Save waiting edits, then call a route that answers with the changed video. */
  act: (label: string, path: string, body?: unknown, method?: string) => Promise<Video | null>;
  accept: (video: Video) => void;
  fail: (error: unknown) => void;
  go: (step: number) => void;
};

function Studio({ id, writer }: { id: string; writer: Writer }) {
  const [video, setVideo] = useState<Video | null>(null);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const revision = useRef(0);
  const waiting = useRef<Edits>({});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const line = useRef<Promise<void>>(Promise.resolve());
  const heading = useRef<HTMLDivElement>(null);

  const accept = useCallback((saved: Video, typed: Edits = {}) => {
    revision.current = saved.revision;
    // What the owner typed since then stays on screen.
    setVideo({ ...saved, ...typed, ...waiting.current });
  }, []);
  const fail = useCallback((e: unknown) => setError((e as Error).message), []);
  const flush = useCallback(() => {
    if (timer.current) { clearTimeout(timer.current); timer.current = null; }
    const next = line.current.catch(() => undefined).then(async () => {
      const changes = waiting.current;
      if (!Object.keys(changes).length) return;
      waiting.current = {};
      try { accept(await api<Video>(`/v1/videos/${id}`, { revision: revision.current, ...changes }, "PATCH"), changes); setError(""); }
      catch (e) { waiting.current = { ...changes, ...waiting.current }; throw e; }
    });
    line.current = next;
    return next;
  }, [accept, id]);
  const edit = useCallback((changes: Edits) => {
    waiting.current = { ...waiting.current, ...changes };
    setVideo(current => current && { ...current, ...changes });
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush().catch(fail), 700);
  }, [fail, flush]);
  const act = useCallback(async (label: string, path: string, body: unknown = {}, method = "POST") => {
    setBusy(label); setError("");
    try {
      await flush();
      const changed = await api<Video>(`/v1/videos/${id}${path}`, body, method);
      accept(changed);
      return changed;
    } catch (e) { fail(e); return null; } finally { setBusy(""); }
  }, [accept, fail, flush, id]);

  useEffect(() => {
    void api<Video>(`/v1/videos/${id}`).then(found => {
      accept(found);
      setStep(found.video || found.job ? 3 : found.scenes.length ? 2 : 0);
    }).catch(fail);
    const save = () => { void flush().catch(() => undefined); };
    document.addEventListener("visibilitychange", save);
    return () => { document.removeEventListener("visibilitychange", save); save(); };
  }, [accept, fail, flush, id]);

  const running = video?.job?.status === "running";
  useEffect(() => {
    if (!running) return;
    const poll = setInterval(() => void api<Video>(`/v1/videos/${id}`).then(found => {
      // An automatic run also writes the script and the scenes. Edits that are not saved yet stay.
      if (timer.current || Object.keys(waiting.current).length) setVideo(current => current && { ...current, job: found.job, video: found.video });
      else accept(found);
    }).catch(() => undefined), 1000);
    return () => clearInterval(poll);
  }, [accept, running, id]);

  const go = (next: number) => { setStep(next); requestAnimationFrame(() => heading.current?.focus()); };
  if (!video) return error ? <><p className="notice error" role="alert">{error}</p><Link className="text-link" href="/videos">← All videos</Link></> : <p className="loading">Loading this video…</p>;
  if (id === BRAND_ID) return <div className="video-page">
    <div className="video-title"><Link className="text-link" href="/videos">← All videos</Link><h2>Brand kit</h2></div>
    {error && <p className="notice error" role="alert">{error}</p>}
    <BrandKit {...{ video, writer, busy, edit, act, accept, fail }} go={() => undefined} />
  </div>;
  const done = [!!video.script.trim(), video.assets.length > 0, video.scenes.length > 0, !!video.video];
  const open = [true, true, !!video.script.trim() || video.scenes.length > 0, video.scenes.length > 0 || !!video.job];
  const props: StepProps = { video, writer, busy, edit, act, accept, fail, go };
  return <div className="video-page">
    <div className="video-title"><Link className="text-link" href="/videos">← All videos</Link><h2>{video.brief.topic}</h2></div>
    <nav aria-label="Steps"><ol className="video-steps">{STEPS.map((label, i) => <li key={label} className={done[i] ? "done" : ""}>
      <button type="button" aria-current={i === step ? "step" : undefined} disabled={!open[i]} onClick={() => go(i)}><span>{done[i] && i !== step ? <Check size={13} aria-hidden="true" /> : i + 1}</span>{label}</button></li>)}</ol></nav>
    {error && <p className="notice error" role="alert">{error}</p>}
    <div ref={heading} tabIndex={-1} className="video-step" aria-label={STEPS[step]} role="group">
      {step === 0 ? <ScriptStep {...props} /> : step === 1 ? <FilesStep {...props} /> : step === 2 ? <ScenesStep {...props} /> : <VideoStep {...props} />}
    </div>
  </div>;
}

/** Files and a style that every new video starts with. */
function BrandKit(props: StepProps) {
  const { video, edit, fail } = props;
  const { tools } = useTools(fail);
  return <>
    <FilesList {...props} title="Your face, logo and music" hint="New videos start with these files. Changing them here does not change finished videos." />
    {tools && <StyleOptions open style={video.style} tools={tools} hasMusic={video.assets.some(a => a.role === "music")} onChange={style => edit({ style })} />}
    <p className="small-copy">Changes are saved by themselves.</p>
  </>;
}
