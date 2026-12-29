"use client";

import { useState } from "react";
import { ArrowDown, ArrowRight, ArrowUp, BarChart3, Columns2, Hash, Image as Picture, List, ListOrdered, PartyPopper, Plus, Quote, Shapes, Sparkles, Trash2, Type, Wand2 } from "lucide-react";
import { type Graphic, type Item, type Kind, KINDS, type Scene } from "../lib/videos";
import { Thumb } from "./video-script";
import { type StepProps, WriterChoice, writerBody } from "./videos";

const newScene = (): Scene => ({ id: "s" + crypto.randomUUID().replaceAll("-", "").slice(0, 12), narration: "", heading: "", visual: "graphic",
  graphic: null, search: "", asset_id: null, prompt: "", clip_start: 0, clip_sound: false, animate: false, added: true, take: 1 });

const SYMBOLS = { title: Type, object: Shapes, points: List, steps: ListOrdered, number: Hash, bars: BarChart3, compare: Columns2, quote: Quote, closing: PartyPopper };
/** How many rows each kind needs. The others have none. */
const ROWS: Partial<Record<Kind, [number, number]>> = { points: [2, 5], steps: [2, 5], bars: [2, 5], compare: [2, 2] };
const row = (): Item => ({ text: "", icon: "", value: "" });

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
      <p className="small-copy">{planned ? "Edit any scene below, or ask for a new plan. A new plan replaces your scene edits." : "The model reviews your script, chooses a graphic, photo or file for every line, and adds scenes where they help."}</p>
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
  const Symbol = scene.visual === "stock" ? Picture : scene.graphic ? SYMBOLS[scene.graphic.kind] : Wand2;
  const ownSound = scene.clip_sound && asset?.kind === "video" && asset.has_sound;
  function show(visual: Scene["visual"]) {
    const choices = visual === "presenter" ? faces : files;
    const keep = choices.some(a => a.id === scene.asset_id) ? scene.asset_id : choices[0]?.id ?? null;
    onChange({ visual, asset_id: visual === "asset" || visual === "presenter" ? keep : null, clip_sound: false, animate: false });
  }
  return <li className="card video-scene" aria-label={`Scene ${index + 1}`}>
    <div className="video-scene-picture"><b>{index + 1}</b>{scene.visual === "graphic" || scene.visual === "stock" ? <span className="video-blank"><Symbol size={18} aria-hidden="true" /></span> : <Thumb id={video.id} asset={asset} />}
      {scene.added && <small>Added</small>}</div>
    <div className="video-scene-fields">
      <label>Spoken words<textarea rows={2} maxLength={600} value={scene.narration} disabled={ownSound} placeholder="Nothing is said in this scene" onChange={e => onChange({ narration: e.target.value })} /></label>
      <div className="form-grid">
        <label>Picture<select value={scene.visual} onChange={e => show(e.target.value as Scene["visual"])}>
          <option value="graphic">Animated graphic</option><option value="stock">Free photo or film</option><option value="asset" disabled={!files.length}>One of my files</option>
          <option value="presenter" disabled={!faces.length}>Person speaks to the camera</option><option value="generate">New AI clip</option></select></label>
        {scene.visual === "asset" || scene.visual === "presenter" ? <label>File<select value={scene.asset_id || ""} onChange={e => onChange({ asset_id: e.target.value, clip_sound: false, animate: false, clip_start: 0 })}>
          {!asset && <option value="">Choose a file</option>}{(scene.visual === "presenter" ? faces : files).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
          : <label>Text on screen (optional)<input maxLength={90} value={scene.heading} onChange={e => onChange({ heading: e.target.value })} /></label>}
      </div>
      {scene.visual === "stock" && <label>Search words, in English<input maxLength={100} value={scene.search} placeholder="Taken from the spoken words" onChange={e => onChange({ search: e.target.value })} /></label>}
      {scene.visual === "graphic" && <GraphicFields graphic={scene.graphic} onChange={graphic => onChange({ graphic })} />}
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

/** What an animated graphic shows. Symbols are found by their plain names. */
function GraphicFields({ graphic, onChange }: { graphic: Graphic | null; onChange: (graphic: Graphic | null) => void }) {
  const [least, most] = (graphic && ROWS[graphic.kind]) || [0, 0];
  function choose(kind: Kind | "") {
    if (!kind) return onChange(null);
    const [few, many] = ROWS[kind] || [0, 0];
    const items = many ? [...(graphic?.items || []), row(), row()].slice(0, Math.min(many, Math.max(few, graphic?.items.length || 0))) : [];
    onChange({ kind, icon: graphic?.icon || "", value: kind === "number" ? graphic?.value || "" : "", items, better: null });
  }
  const set = (changes: Partial<Graphic>) => { if (graphic) onChange({ ...graphic, ...changes }); };
  const change = (index: number, changes: Partial<Item>) => set({ items: graphic!.items.map((item, i) => i === index ? { ...item, ...changes } : item) });
  return <>
    <div className="form-grid">
      <label>Design<select value={graphic?.kind || ""} onChange={e => choose(e.target.value as Kind | "")}><option value="">OpenFlow chooses</option>
        {Object.entries(KINDS).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}</select></label>
      {graphic?.kind === "number" && <label>Number<input maxLength={20} value={graphic.value} placeholder="For example: 64%" onChange={e => set({ value: e.target.value })} /></label>}
      {graphic && ["title", "object", "number", "closing"].includes(graphic.kind) && <label>Symbol (optional)<input maxLength={60} value={graphic.icon.replace(/^\w+:/, "")} placeholder="For example: rocket" onChange={e => set({ icon: e.target.value })} /></label>}
      {graphic?.kind === "compare" && <label>Which side is better?<select value={graphic.better ?? ""} onChange={e => set({ better: e.target.value === "" ? null : Number(e.target.value) as 0 | 1 })}>
        <option value="">Neither</option><option value={0}>The first</option><option value={1}>The second</option></select></label>}
    </div>
    {most > 0 && graphic && <div className="video-rows" role="group" aria-label="Rows">{graphic.items.map((item, i) => <div key={i}>
      <input aria-label={`Text ${i + 1}`} maxLength={80} value={item.text} placeholder="Text" onChange={e => change(i, { text: e.target.value })} />
      {graphic.kind === "bars" ? <input aria-label={`Value ${i + 1}`} maxLength={20} value={item.value} placeholder="Value" onChange={e => change(i, { value: e.target.value })} />
        : <input aria-label={`Symbol ${i + 1}`} maxLength={60} value={item.icon.replace(/^\w+:/, "")} placeholder="Symbol" onChange={e => change(i, { icon: e.target.value })} />}
      {graphic.items.length > least && <button type="button" className="icon-button" aria-label={`Delete row ${i + 1}`} onClick={() => set({ items: graphic.items.filter((_, n) => n !== i) })}><Trash2 size={15} /></button>}</div>)}
      {graphic.items.length < most && <button type="button" className="text-button" onClick={() => set({ items: [...graphic.items, row()] })}>Add a row</button>}</div>}
  </>;
}
