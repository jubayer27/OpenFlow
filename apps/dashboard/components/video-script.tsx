"use client";

import { type DragEvent, useRef, useState } from "react";
import { ArrowRight, Clapperboard, Film, Music, Trash2, Upload } from "lucide-react";
import { type Asset, clock, type Role, ROLES, rolesFor, sendFile } from "../lib/videos";
import { autoBody, BriefFields, CheckerChoice, type StepProps, WriterChoice, writerBody } from "./videos";

export function ScriptStep({ video, writer, busy, edit, act, go }: StepProps) {
  const [notes, setNotes] = useState("");
  const words = video.script.split(/\s+/).filter(Boolean).length;
  const seconds = Math.round(words / 2.5);
  const write = async () => { if (await act("script", "/script", { ...writerBody(writer), notes })) setNotes(""); };
  return <>
    <section className="card padded">
      <h3>Script</h3>
      <p className="small-copy">These are the words that will be spoken. Paste your own script, or let a model write one about your topic.</p>
      <label>Spoken words<textarea className="video-script" maxLength={12000} value={video.script} disabled={busy === "script"} placeholder="Paste or type your script here" onChange={e => edit({ script: e.target.value })} /></label>
      {words > 0 && <p className="small-copy">{words} words, about {clock(seconds)} when spoken.{seconds > video.brief.seconds * 1.3 ? ` That is longer than the ${video.brief.seconds} seconds you chose.` : ""}</p>}
      <WriterChoice writer={writer} />
      {writer.models.length > 0 && <>
        <label>{words ? "What should change?" : "Anything it must include? (optional)"}<input maxLength={1000} value={notes} onChange={e => setNotes(e.target.value)} placeholder={words ? "For example: shorter, with a stronger first sentence" : "For example: mention our spring sale"} /></label>
        <button type="button" className={`button ${words ? "secondary" : "primary"}`} disabled={!!busy || (words > 0 && !notes.trim())} onClick={() => void write()}>
          {busy === "script" ? "Writing…" : words ? "Rewrite with AI" : "Write it for me"}</button>
      </>}
    </section>
    <details className="card padded"><summary>About this video</summary>
      <label>Topic<input maxLength={300} value={video.brief.topic} onChange={e => { if (e.target.value.trim()) edit({ brief: { ...video.brief, topic: e.target.value } }); }} /></label>
      <BriefFields brief={video.brief} onChange={brief => edit({ brief: { ...brief, language: brief.language || "English" } })} /></details>
    <div className="button-row"><button type="button" className="button primary" disabled={!words || !!busy} onClick={() => go(1)}>Continue to your files <ArrowRight size={15} aria-hidden="true" /></button></div>
  </>;
}

export function Thumb({ id, asset }: { id: string; asset?: Asset }) {
  if (!asset) return <span className="video-blank"><Film size={18} aria-hidden="true" /></span>;
  if (asset.kind === "audio") return <span className="video-blank"><Music size={18} aria-hidden="true" /></span>;
  return <img src={`/api/v1/videos/${id}/assets/${asset.id}/file?small=true`} alt="" />;
}

/** The files of a video or of the brand kit: add, describe and remove them. */
export function FilesList({ video, busy, act, accept, fail, title, hint, onSending }: StepProps & { title: string; hint: string; onSending?: (sending: boolean) => void }) {
  const picker = useRef<HTMLInputElement>(null);
  const [sending, setSending] = useState("");
  const [over, setOver] = useState(false);
  const [refused, setRefused] = useState<string[]>([]);
  async function add(files: File[]) {
    setRefused([]); onSending?.(true);
    for (const file of files) {
      try { accept(await sendFile(video.id, file, percent => setSending(`Adding ${file.name}, ${percent}%`))); }
      catch (e) { setRefused(list => [...list, `${file.name}: ${(e as Error).message}`]); }
    }
    setSending(""); onSending?.(false);
  }
  function drop(event: DragEvent) {
    event.preventDefault(); setOver(false);
    if (!sending) void add([...event.dataTransfer.files]);
  }
  const change = (asset: Asset, body: { role?: Role; note?: string }) => act("file", `/assets/${asset.id}`, body, "PATCH").catch(fail);
  return <>
    <section className="card padded">
      <h3>{title}</h3>
      <p className="small-copy">{hint} Files stay on this computer, unless you connect a video server that runs elsewhere.</p>
      <div className={`video-drop ${over ? "over" : ""}`} onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
        <Upload size={22} aria-hidden="true" /><p>{sending || "Drop files here"}</p>
        <button type="button" className="button secondary" disabled={!!sending} onClick={() => picker.current?.click()}>Choose files</button>
        <input ref={picker} type="file" multiple hidden aria-label="Files for the video" accept="image/jpeg,image/png,image/webp,video/*,audio/*"
          onChange={e => { const files = [...(e.target.files || [])]; e.target.value = ""; void add(files); }} />
      </div>
      {refused.map(text => <p key={text} className="notice error" role="alert">{text}</p>)}
      <p className="small-copy">Only add people who agreed to be in your videos.</p>
    </section>
    {video.assets.length > 0 && <ul className="video-files" aria-label="Your files">{video.assets.map(asset => <li key={asset.id} className="card">
      <Thumb id={video.id} asset={asset} />
      <div><strong>{asset.name}</strong><small>{asset.kind === "image" ? `${asset.width} × ${asset.height}` : clock(asset.seconds)}</small>
        <label>What is it?<select value={asset.role} disabled={!!busy || asset.kind === "audio"} onChange={e => void change(asset, { role: e.target.value as Role })}>
          {rolesFor(asset.kind).map(role => <option key={role} value={role}>{ROLES[role]}</option>)}</select></label>
        {asset.kind !== "audio" && <label>How should it be used? (optional)<input maxLength={300} defaultValue={asset.note} placeholder="For example: show it when I say the price"
          onBlur={e => { if (e.target.value !== asset.note) void change(asset, { note: e.target.value }); }} /></label>}
      </div>
      <button type="button" className="icon-button" aria-label={`Remove ${asset.name}`} disabled={!!busy} onClick={() => void act("file", `/assets/${asset.id}/delete`)}><Trash2 size={16} /></button>
    </li>)}</ul>}
  </>;
}

export function FilesStep(props: StepProps) {
  const { video, writer, busy, act, go } = props;
  const [sending, setSending] = useState(false);
  return <>
    <FilesList {...props} onSending={setSending} title="Add what should appear in the video" hint="Your face, a logo, product pictures, video clips or music. This step is optional." />
    <div className="button-row"><button type="button" className="text-button" onClick={() => go(0)}>Back</button>
      <button type="button" className="button primary" disabled={!!sending || !!busy} onClick={() => go(2)}>{video.assets.length ? "Continue to the scenes" : "Continue without files"} <ArrowRight size={15} aria-hidden="true" /></button></div>
    <section className="card padded"><h2>Or let OpenFlow finish it</h2>
      <p className="small-copy">It plans every scene, makes and checks the clips, and gives you the finished video.{video.scenes.length ? " The scenes you have now are replaced." : ""}</p>
      <CheckerChoice writer={writer} />
      <button type="button" className="button secondary" disabled={!!sending || !!busy} onClick={async () => { if (await act("render", "/auto", autoBody(writer))) go(3); }}>
        <Clapperboard size={15} aria-hidden="true" />Make the whole video</button></section>
  </>;
}
