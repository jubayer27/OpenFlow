"use client";

import { useState } from "react";
import { ArrowDown, ArrowRight, ArrowUp, Plus, Sparkles, Trash2, Type } from "lucide-react";
import type { Scene } from "../lib/videos";
import { Thumb } from "./video-script";
import { type StepProps, WriterChoice, writerBody } from "./videos";

const newScene = (): Scene => ({ id: "s" + crypto.randomUUID().replaceAll("-", "").slice(0, 12), narration: "", heading: "", visual: "generate",
  asset_id: null, prompt: "", clip_start: 0, clip_sound: false, animate: false, added: true, take: 1 });

export default function ScenesStep({ video, writer, busy, edit, act, go }: StepProps) {
  const [notes, setNotes] = useState("");
  const [improve, setImprove] = useState(false);
  const planned = video.scenes.length > 0;
  const plan = async (body: object) => { if (await act("scenes", "/scenes", body)) setNotes(""); };
  const update = (index: number, changes: Partial<Scene>) => edit({ scenes: video.scenes.map((s, i) => i === index ? { ...s, ...changes } : s) });
  function move(index: number, by: number) {
    const scenes = [...video.scenes];
    [scenes[index], scenes[index + by]] = [scenes[index + by], scenes[index]];
    edit({ scenes });
  }
  return <>
    <section className="card padded">
      <h3>{planned ? "Change the plan" : "Review the script and plan the scenes"}</h3>
      <p className="small-copy">{planned ? "Edit any scene below, or ask for a new plan. A new plan replaces your scene edits." : "The model reviews your script, picks a picture for every line, places your files, and adds scenes where they help."}</p>
      <WriterChoice writer={writer} />
      {writer.models.length > 0 && <>
        <label>{planned ? "What should change?" : "Any wishes? (optional)"}<input maxLength={1000} value={notes} onChange={e => setNotes(e.target.value)} placeholder="For example: start with the product, more close-ups" /></label>
        <label className="task-check"><input type="checkbox" checked={improve} onChange={e => setImprove(e.target.checked)} />The model may also improve my wording</label>
      </>}
      <div className="video-actions">
        {writer.models.length > 0 && <button type="button" className={`button ${planned ? "secondary" : "primary"}`} disabled={!!busy} onClick={() => void plan({ ...writerBody(writer), notes, improve })}>
          <Sparkles size={15} aria-hidden="true" />{busy === "scenes" ? "Working on it…" : planned ? "Review and plan again" : "Review and plan with AI"}</button>}
        <button type="button" className="button secondary" disabled={!!busy} onClick={() => void plan({})}>{planned ? "Start over from the script" : "Plan without AI"}</button>
      </div>
    </section>
    {video.review.length > 0 && <section className="card padded" aria-labelledby="review-heading"><h3 id="review-heading">Review notes</h3>
      <ul className="video-notes">{video.review.map(note => <li key={note}>{note}</li>)}</ul></section>}
    {planned && <ol className="video-scenes" aria-label="Scenes">{video.scenes.map((scene, index) => <SceneCard key={scene.id} {...{ scene, index, video }}
      onChange={changes => update(index, changes)} onMove={by => move(index, by)} onRemove={() => edit({ scenes: video.scenes.filter(s => s.id !== scene.id) })} />)}</ol>}
    <div className="button-row">
      {planned && <button type="button" className="button secondary" disabled={video.scenes.length >= 60} onClick={() => edit({ scenes: [...video.scenes, newScene()] })}><Plus size={15} aria-hidden="true" />Add a scene</button>}
      <button type="button" className="text-button" onClick={() => go(1)}>Back</button>
      <button type="button" className="button primary" disabled={!planned || !!busy} onClick={() => go(3)}>Continue to the video <ArrowRight size={15} aria-hidden="true" /></button></div>
  </>;
}

function SceneCard({ scene, index, video, onChange, onMove, onRemove }: { scene: Scene; index: number; video: StepProps["video"];
  onChange: (changes: Partial<Scene>) => void; onMove: (by: number) => void; onRemove: () => void }) {
  const files = video.assets.filter(a => a.kind !== "audio");
  const faces = files.filter(a => a.kind === "image" && a.role === "person");
  const looks = files.filter(a => a.kind === "image" && a.role !== "logo");
  const asset = files.find(a => a.id === scene.asset_id);
  const ownSound = scene.clip_sound && asset?.kind === "video" && asset.has_sound;
  function show(visual: Scene["visual"]) {
    const choices = visual === "presenter" ? faces : files;
    const keep = choices.some(a => a.id === scene.asset_id) ? scene.asset_id : choices[0]?.id ?? null;
    onChange({ visual, asset_id: visual === "asset" || visual === "presenter" ? keep : null, clip_sound: false, animate: false });
  }
  return <li className="card video-scene" aria-label={`Scene ${index + 1}`}>
    <div className="video-scene-picture"><b>{index + 1}</b>{scene.visual === "card" ? <span className="video-blank"><Type size={18} aria-hidden="true" /></span> : <Thumb id={video.id} asset={asset} />}
      {scene.added && <small>Added</small>}</div>
    <div className="video-scene-fields">
      <label>Spoken words<textarea rows={2} maxLength={600} value={scene.narration} disabled={ownSound} placeholder="Nothing is said in this scene" onChange={e => onChange({ narration: e.target.value })} /></label>
      <div className="form-grid">
        <label>Picture<select value={scene.visual} onChange={e => show(e.target.value as Scene["visual"])}>
          <option value="generate">New AI clip</option><option value="asset" disabled={!files.length}>One of my files</option>
          <option value="presenter" disabled={!faces.length}>Person speaks to the camera</option><option value="card">Text card</option></select></label>
        {scene.visual === "asset" || scene.visual === "presenter" ? <label>File<select value={scene.asset_id || ""} onChange={e => onChange({ asset_id: e.target.value, clip_sound: false, animate: false, clip_start: 0 })}>
          {!asset && <option value="">Choose a file</option>}{(scene.visual === "presenter" ? faces : files).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
          : <label>Text on screen{scene.visual === "card" ? "" : " (optional)"}<input maxLength={90} value={scene.heading} onChange={e => onChange({ heading: e.target.value })} /></label>}
      </div>
      {scene.visual === "generate" && looks.length > 0 && <label>Must look like (optional)<select value={scene.asset_id || ""} onChange={e => onChange({ asset_id: e.target.value || null })}>
        <option value="">Nothing special</option>{looks.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>}
      {(scene.visual === "generate" || scene.visual === "presenter" || scene.animate) && <label>{scene.visual === "generate" ? "What should the clip show?" : "How should it move?"}
        <textarea rows={2} maxLength={1200} value={scene.prompt} onChange={e => onChange({ prompt: e.target.value })} /></label>}
      {(scene.visual === "asset" || scene.visual === "presenter") && <div className="video-scene-options">
        <label>Text on screen (optional)<input maxLength={90} value={scene.heading} onChange={e => onChange({ heading: e.target.value })} /></label>
        {asset?.kind === "video" && <label>Start at second<input type="number" min={0} max={Math.max(0, Math.floor(asset.seconds - 1))} step="0.5" value={scene.clip_start} onChange={e => onChange({ clip_start: Math.max(0, Number(e.target.value) || 0) })} /></label>}
        {asset?.has_sound && asset.kind === "video" && <label className="task-check"><input type="checkbox" checked={scene.clip_sound} onChange={e => onChange({ clip_sound: e.target.checked })} />Play the clip&apos;s own sound instead of the voice</label>}
        {scene.visual === "asset" && asset?.kind === "image" && <label className="task-check"><input type="checkbox" checked={scene.animate} onChange={e => onChange({ animate: e.target.checked })} />Let AI bring this picture to life. It may change details.</label>}
      </div>}
    </div>
    <div className="video-scene-buttons">
      <button type="button" className="icon-button" aria-label={`Move scene ${index + 1} up`} disabled={!index} onClick={() => onMove(-1)}><ArrowUp size={16} /></button>
      <button type="button" className="icon-button" aria-label={`Move scene ${index + 1} down`} disabled={index === video.scenes.length - 1} onClick={() => onMove(1)}><ArrowDown size={16} /></button>
      <button type="button" className="icon-button" aria-label={`Delete scene ${index + 1}`} disabled={video.scenes.length === 1} onClick={onRemove}><Trash2 size={16} /></button>
    </div>
  </li>;
}
