"use client";

import { useState } from "react";
import { Download, Play } from "lucide-react";
import { api } from "../lib/api";

type Config = { scenario: string; max_model_calls: number; max_total_tokens: number };
type Arm = { tasks: number; successes: number; coverage: number; escalations: number;
  rescues: number; harms: number; total_tokens: number | null; known_token_subtotal: number;
  unknown_actions: number; uncertain_reserved_tokens: number; reservation_violations: number };
type Report = { synthetic: true; provider_calls: number; notice: string; config: Config;
  artifact_sha256: string; source_signal: string; minimum_cell_tasks: number;
  arms: Record<string, Arm>; predictions: { model_id: string; rescue: number; harm: number;
    mean: number; lower: number; upper: number; supported: boolean;
    train_tasks: number; calibration_tasks: number }[];
  paired_comparisons: Record<string, { success_difference: number;
    success_difference_interval: number[]; token_difference_interval: number[] | null }> };
const scenarios = [
  ["rescue", "Another model can rescue the answer"],
  ["harm", "Changing models would harm the answer"],
  ["low_support", "Too little calibration evidence"],
  ["unknown_usage", "Source token usage is unknown"],
];
const armNames: Record<string, string> = { keep_source: "Keep first answer",
  conditional_success: "Existing conditional success", paired_mean: "Mean rescue − harm",
  paired_bound: "Conservative rescue − harm" };
const percent = (value: number) => `${(value * 100).toFixed(1)}%`;

export default function PairedGain() {
  const [config, setConfig] = useState<Config>({ scenario: "rescue", max_model_calls: 2, max_total_tokens: 256 });
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  function update(next: Config) { setConfig(next); setReport(null); setError(""); }
  async function run() {
    setBusy(true); setReport(null); setError("");
    try { setReport(await api<Report>("/v1/research/paired-gain/demo", config)); }
    catch (error) { setError((error as Error).message); }
    finally { setBusy(false); }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = "paired-gain-synthetic.json";
    link.click(); URL.revokeObjectURL(url);
  }
  return <div className="stack">
    <section className="card padded">
      <div className="section-heading"><h2>Rescue/harm policy lab</h2><span className="badge warning">Synthetic only · No provider calls</span></div>
      <p className="small-copy">Try the new policy on fixed example outcomes. It continues only when the estimated benefit of replacing the first answer clears its uncertainty and resource limits. Live provider routing stays separate.</p>
      <div className="form-grid">
        <label>Scenario<select value={config.scenario} disabled={busy} onChange={e => update({ ...config, scenario: e.target.value })}>
          {scenarios.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <label>Model call cap<select value={config.max_model_calls} disabled={busy} onChange={e => update({ ...config, max_model_calls: Number(e.target.value) })}>
          <option value={1}>1 — First answer only</option><option value={2}>2 — Allow one continuation</option>
        </select></label>
        <label>Total token cap<input type="number" min={0} max={512} step={1} value={config.max_total_tokens} disabled={busy}
          onChange={e => update({ ...config, max_total_tokens: Number(e.target.value) })} /></label>
      </div>
      <p className="small-copy">Each fixture action reserves 74 tokens and reports 50 when usage is known. The first answer counts toward the call and token caps. Unknown usage keeps its full reservation.</p>
      <button className="button primary" disabled={busy || !Number.isInteger(config.max_total_tokens) || config.max_total_tokens < 0 || config.max_total_tokens > 512} onClick={run}>
        <Play size={15} />{busy ? "Running replay…" : "Run synthetic replay"}
      </button>
    </section>
    {error && <div className="notice error" role="alert">{error}</div>}
    {busy && <p role="status" className="small-copy">Comparing four policies on the same twelve synthetic tasks…</p>}
    {!report && !busy && !error && <section className="card padded"><h2>Ready to compare</h2><p className="small-copy">Choose a scenario and run the replay to inspect policy decisions. No real model evaluation has run here.</p></section>}
    {report && <div aria-live="polite" className="stack">
      <section className="card padded">
        <div className="section-heading"><h2>Replay results</h2><button className="button secondary small" onClick={download}><Download size={14} /> Export replay JSON</button></div>
        <p className="small-copy">{scenarios.find(([id]) => id === report.config.scenario)?.[1]} · {report.provider_calls} provider calls · 12 synthetic tasks per policy</p>
        <div className="table-wrap"><table aria-label="Policy comparison"><thead><tr>
          <th>Policy</th><th>Successes</th><th>Visible final</th><th>Continuations</th><th>Rescues / harms</th><th>Total tokens</th><th>Unknown actions</th><th>Violations</th>
        </tr></thead><tbody>{Object.entries(report.arms).map(([id, arm]) => <tr key={id}>
          <td>{armNames[id]}</td><td>{arm.successes} / {arm.tasks}</td><td>{percent(arm.coverage)}</td><td>{arm.escalations}</td>
          <td>{arm.rescues} / {arm.harms}</td><td>{arm.total_tokens ?? "Unknown"}</td><td>{arm.unknown_actions}</td><td>{arm.reservation_violations}</td>
        </tr>)}</tbody></table></div>
        <p className="small-copy">These are designed fixture outcomes, not measured model accuracy or evidence that this policy improves quality.</p>
      </section>
      <section className="card padded">
        <h2>Why continue or stop?</h2>
        <p className="small-copy">Source signal: {report.source_signal}. Each cell needs at least {report.minimum_cell_tasks} independent training and calibration tasks. The conservative policy uses the lower gain bound and remaining budget.</p>
        <div className="table-wrap"><table aria-label="Gain estimates"><thead><tr><th>Alternative</th><th>Rescue</th><th>Harm</th><th>Mean gain</th><th>Gain interval</th><th>Evidence</th></tr></thead>
          <tbody>{report.predictions.map(p => <tr key={p.model_id}><td>{p.model_id}</td><td>{percent(p.rescue)}</td><td>{percent(p.harm)}</td><td>{p.mean.toFixed(3)}</td>
            <td>[{p.lower.toFixed(3)}, {p.upper.toFixed(3)}]</td><td>{p.supported ? "Supported" : "Insufficient support"} ({p.train_tasks} train / {p.calibration_tasks} calibration)</td></tr>)}</tbody>
        </table></div>
        {report.config.scenario === "unknown_usage" && <p className="small-copy">Unknown source usage blocks continuation, even when the fitted gain looks favorable.</p>}
        <p className="small-copy">Conservative policy: {report.arms.paired_bound.known_token_subtotal} known tokens; {report.arms.paired_bound.uncertain_reserved_tokens} tokens retained for uncertain actions.</p>
        <p className="small-copy">Success difference versus existing selector: {report.paired_comparisons.paired_bound.success_difference.toFixed(3)} · task bootstrap interval [{report.paired_comparisons.paired_bound.success_difference_interval.map(v => v.toFixed(3)).join(", ")}]. Fixture intervals do not establish population effects.</p>
        <details><summary>Artifact identity</summary><p className="small-copy mono" style={{ overflowWrap: "anywhere" }}>{report.artifact_sha256}</p></details>
      </section>
    </div>}
  </div>;
}
