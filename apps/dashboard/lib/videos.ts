export type Role = "person" | "logo" | "product" | "footage" | "music" | "other";
export type Format = "portrait" | "landscape" | "square";
export type Asset = { id: string; name: string; kind: "image" | "video" | "audio"; role: Role; note: string;
  width: number; height: number; seconds: number; has_sound: boolean };
export type Kind = "title" | "object" | "points" | "steps" | "number" | "bars" | "compare" | "quote" | "closing";
export type Item = { text: string; icon: string; value: string };
export type Graphic = { kind: Kind; icon: string; value: string; items: Item[]; better: 0 | 1 | null };
export type Scene = { id: string; narration: string; heading: string; visual: "generate" | "asset" | "presenter" | "graphic" | "stock";
  /** Without one, OpenFlow chooses a graphic from the spoken words. */
  graphic: Graphic | null; search: string;
  asset_id: string | null; prompt: string; clip_start: number; clip_sound: boolean; animate: boolean; added: boolean; take: number };
export type Brief = { topic: string; audience: string; tone: string; seconds: number; format: Format; language: string };
export type Style = { accent: string; look: string; voice: string; captions: boolean; show_logo: boolean;
  theme: "midnight" | "clean" | "vivid"; transition: "auto" | "fade" | "slide" | "cut";
  music: "auto" | "none" | "upbeat" | "calm" | "inspiring" | "serious" | "energetic"; music_volume: number; effects_volume: number };
export type Job = { status: "running" | "done" | "failed" | "cancelled"; percent: number; message: string };
export type Result = { id: string; created_at: string; seconds: number; width: number; height: number; bytes: number; current: boolean;
  checks: { ok: boolean; text: string }[]; credits?: string[]; scenes: { id: string; start: number; seconds: number; how: string; tries?: number }[] };
export type Video = { id: string; revision: number; brief: Brief; script: string; script_source: "none" | "ai" | "user"; review: string[];
  assets: Asset[]; scenes: Scene[]; style: Style; job: Job | null; video: Result | null };
export type Edits = Partial<Pick<Video, "brief" | "script" | "scenes" | "style">>;
export type VideoSummary = { id: string; topic: string; updated_at: string; scenes: number; ready: boolean; running: boolean };
export type Ability = { ready: boolean; missing: { folder: string; file: string; url: string }[] };
export type Quality = "pictures" | "standard" | "high";
export type Setup = {
  computer: { kind: "nvidia" | "apple" | "other"; name: string; graphics_gb: number; memory_gb: number };
  possible: boolean; installs_engine: boolean; disk_free_gb: number; recommended: Quality | null;
  choices: { id: Quality; fits: boolean; ready: boolean; download_gb: number }[]; speech: { fits: boolean; download_gb: number };
  job: { status: "running" | "failed" | "cancelled"; percent: number; message: string } | null };
export type Tools = {
  engine_url: string; quality: Quality; managed: boolean; setup: Setup;
  /** Whether free photo libraries may be asked, and whether a Pexels key is saved. */
  stock: boolean; pexels: boolean; graphics: { installed: boolean; download_mb: number };
  engine: { connected: boolean; this_computer: boolean; apple?: boolean; version?: string; device?: string; memory_gb?: number;
    abilities: Partial<Record<"standard" | "high" | "picture" | "speech", Ability>> };
  voice: { supported: boolean; installed: boolean; download_mb: number; job: { status: "running" | "failed"; percent: number; message: string } | null };
  voices: { id: string; name: string; language: string }[];
};

export const ROLES: Record<Role, string> = { person: "Me or another person", logo: "Logo", product: "Product",
  footage: "My video clip", music: "Music", other: "Something else" };
export const FORMATS: Record<Format, string> = { portrait: "Portrait, for Shorts, Reels and TikTok",
  landscape: "Landscape, for YouTube", square: "Square, for feeds" };
export const KINDS: Record<Kind, string> = { title: "Large heading", object: "One illustrated object", points: "List of points", steps: "Numbered steps",
  number: "Big number", bars: "Bar chart", compare: "Two sides compared", quote: "Sentence, word by word", closing: "Closing scene" };
export const THEMES: Record<Style["theme"], string> = { midnight: "Midnight, dark with a glow", clean: "Clean, light and calm", vivid: "Vivid, full of your color" };
export const MUSIC: Record<Style["music"], string> = { auto: "Chosen to fit the script", upbeat: "Upbeat", calm: "Calm", inspiring: "Inspiring", serious: "Serious", energetic: "Energetic", none: "No music" };
export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;

/** The kind of AI pictures that this installation makes now. */
export const making = ({ engine: { abilities }, quality }: Tools): Quality | null => {
  if (quality === "pictures" && abilities.picture?.ready) return "pictures";
  if (abilities[quality === "high" ? "high" : "standard"]?.ready) return quality === "high" ? "high" : "standard";
  return abilities.standard?.ready ? "standard" : abilities.high?.ready ? "high" : abilities.picture?.ready ? "pictures" : null;
};

/** The roles that fit a file. A film cannot be a logo, and a picture cannot be music. */
export const rolesFor = (kind: string) => (Object.keys(ROLES) as Role[]).filter(role => kind.startsWith("audio") ? role === "music"
  : kind.startsWith("video") ? !["logo", "music"].includes(role) : !["footage", "music"].includes(role));

/** A first guess from the file itself. The owner can change it on the next line. */
export function guessRole(file: File): Role {
  if (file.type.startsWith("audio/")) return "music";
  if (file.type.startsWith("video/")) return "footage";
  if (/logo/i.test(file.name)) return "logo";
  if (/(^|[^a-z])(me|face|selfie|portrait|headshot)([^a-z]|$)/i.test(file.name)) return "person";
  return "other";
}

/** Send one file and report how much of it has arrived. `fetch` cannot report upload progress. */
export function sendFile(id: string, file: File, onProgress: (percent: number) => void, role = guessRole(file)): Promise<Video> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `/api/v1/videos/${id}/assets?name=${encodeURIComponent(file.name)}&role=${role}`);
    request.upload.onprogress = event => { if (event.lengthComputable) onProgress(Math.round(100 * event.loaded / event.total)); };
    request.onerror = () => reject(new Error("The file could not be sent. Check that OpenFlow is running."));
    request.onload = () => {
      let answer: { detail?: unknown } = {};
      try { answer = JSON.parse(request.responseText); } catch { /* The status below says enough. */ }
      if (request.status < 300) resolve(answer as Video);
      else reject(new Error(typeof answer.detail === "string" ? answer.detail : "This file cannot be used."));
    };
    request.send(file);
  });
}
