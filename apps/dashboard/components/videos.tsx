"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Film, Lightbulb, Trash2 } from "lucide-react";
import { api, type Model } from "../lib/api";
import { type Brief, type Edits, FORMATS, type Format, type Video, type VideoSummary } from "../lib/videos";
import { FilesStep, ScriptStep } from "./video-script";
import ScenesStep from "./video-scenes";
import VideoStep from "./video-result";

const LANGUAGES = ["English", "Spanish", "French", "Hindi", "Italian", "Portuguese", "Arabic", "Bengali", "German", "Malay"];
const STEPS = ["Script", "Your files", "Scenes", "Video"];
const WRITER_KEY = "openflow-video-writer";

export type Writer = { models: Model[]; model?: Model; setModel: (id: string) => void; cap: string; setCap: (cap: string) => void };

/** The language model that writes. Paid models need a limit for each step. */
function useWriter(): Writer {
  const [models, setModels] = useState<Model[]>([]);
  const [chosen, setChosen] = useState("");
  const [cap, setCap] = useState("0.10");
  useEffect(() => {
    void api<{ models: Model[] }>("/v1/models").then(result => {
      setModels(result.models.filter(m => m.enabled && !m.synthetic));
      try { setChosen(localStorage.getItem(WRITER_KEY) || ""); } catch { /* The first model is used. */ }
    }).catch(() => setModels([]));
  }, []);
  const model = models.find(m => m.id === chosen) || models.find(m => m.local) || models[0];
  return { models, model, cap, setCap, setModel: id => {
    setChosen(id);
    try { localStorage.setItem(WRITER_KEY, id); } catch { /* Only this visit remembers it. */ }
  } };
}

export default function Videos({ id }: { id?: string }) {
  const writer = useWriter();
  return id ? <Studio key={id} id={id} writer={writer} /> : <Start writer={writer} />;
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

export const needsCap = ({ model }: Writer) => !!model && !model.local && (model.input_micro_usd_per_1k > 0 || model.output_micro_usd_per_1k > 0);
export const writerBody = (writer: Writer) => ({ model: writer.model?.id, usd_cap: needsCap(writer) ? writer.cap || "0" : "0" });

function Start({ writer }: { writer: Writer }) {
  const router = useRouter();
  const [brief, setBrief] = useState<Brief>({ topic: "", audience: "", tone: "clear and friendly", seconds: 45, format: "portrait", language: "English" });
  const [topics, setTopics] = useState<string[]>([]);
  const [videos, setVideos] = useState<VideoSummary[] | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState("");
  const refresh = useCallback(() => api<{ videos: VideoSummary[] }>("/v1/videos").then(r => setVideos(r.videos)).catch(e => setError((e as Error).message)), []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function suggest() {
    setBusy("topics"); setError("");
    try { setTopics((await api<{ topics: string[] }>("/v1/video-tools/topics", { ...writerBody(writer), subject: brief.topic })).topics); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function create(event: FormEvent) {
    event.preventDefault(); setBusy("create"); setError("");
    try { router.push(`/videos/${(await api<Video>("/v1/videos", brief)).id}`); }
    catch (e) { setError((e as Error).message); setBusy(""); }
  }
  async function remove(id: string) {
    setError("");
    try { await api(`/v1/videos/${id}/delete`, {}); setRemoving(""); await refresh(); } catch (e) { setError((e as Error).message); }
  }

  return <div className="video-page">
    {error && <p className="notice error" role="alert">{error}</p>}
    <form className="card padded" onSubmit={create}>
      <h2>New video</h2>
      <label>What is the video about?<textarea className="video-topic" maxLength={300} required value={brief.topic} placeholder="For example: why honeybees dance" onChange={e => setBrief({ ...brief, topic: e.target.value })} /></label>
      {writer.models.length > 0 && <button type="button" className="button secondary" disabled={!!busy || brief.topic.trim().length < 2} onClick={() => void suggest()}>
        <Lightbulb size={15} aria-hidden="true" />{busy === "topics" ? "Thinking of topics…" : "Suggest topics about this"}</button>}
      {topics.length > 0 && <ul className="video-topics" aria-label="Suggested topics">{topics.map(topic => <li key={topic}>
        <button type="button" aria-pressed={brief.topic === topic} onClick={() => setBrief({ ...brief, topic })}>{topic}</button></li>)}</ul>}
      <BriefFields brief={brief} onChange={setBrief} />
      <WriterChoice writer={writer} />
      <div className="button-row"><button className="button primary" disabled={!!busy}>{busy === "create" ? "Creating…" : "Continue to the script"} <ArrowRight size={15} aria-hidden="true" /></button></div>
    </form>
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
    const poll = setInterval(() => void api<Video>(`/v1/videos/${id}`).then(({ job, video: made }) =>
      setVideo(current => current && { ...current, job, video: made })).catch(() => undefined), 1000);
    return () => clearInterval(poll);
  }, [running, id]);

  const go = (next: number) => { setStep(next); requestAnimationFrame(() => heading.current?.focus()); };
  if (!video) return error ? <><p className="notice error" role="alert">{error}</p><Link className="text-link" href="/videos">← All videos</Link></> : <p className="loading">Loading this video…</p>;
  const done = [!!video.script.trim(), video.assets.length > 0, video.scenes.length > 0, !!video.video];
  const open = [true, true, !!video.script.trim() || video.scenes.length > 0, video.scenes.length > 0];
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
