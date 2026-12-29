export type Provider = {
  id: string;
  name: string;
  synthetic: boolean;
  local?: boolean;
  kind?: string;
  enabled?: boolean;
  health: string;
  credential_status: string;
  models: string[];
  base_url?: string;
  model_config?: Array<{
    alias: string;
    provider_model_id: string;
    tier: string;
    context_limit: number;
    output_limit: number;
    input_micro_usd_per_1k: number;
    output_micro_usd_per_1k: number;
    price_source: string;
    price_checked_on: string;
    token_parameter: string;
    input_token_overhead?: number;
    supports_tools?: boolean;
    supports_vision?: boolean;
    max_tokens_per_image?: number | null;
  }>;
};

export type Plan = {
  revision: number; model_id: string; tier: string; max_output_tokens: number;
  reserved_tokens: number; reserved_micro_usd: number; reason: string;
  routing_priority: "balanced" | "cost" | "speed" | "quality"; selection_basis: string;
  observed_latency_ms?: number | null; latency_observation_count?: number | null;
};
export type TraceEvent = {
  sequence: number; event_type: string; payload: Record<string, unknown>; created_at: string;
};
export type Result = {
  provider_error?: string | null;
  synthetic?: boolean; cost_basis?: string;
  request_id: string; trace_id: string; status: string; answer: string | null; stop_reason: string;
  profile: { family: string; difficulty: number; context_tokens: number; uncertainty: number };
  initial_plan: Plan | null; final_plan: Plan | null; plans?: Plan[];
  usage: { input_tokens: number; output_tokens: number } | null;
  cost_micro_usd: number | null; elapsed_ms?: number;
  budget: { model_calls: number; verification_calls?: number; consumed_tokens: number | null;
    consumed_micro_usd: number | null; reserved_tokens: number; reserved_micro_usd: number; usage_status: string };
  evaluations?: { validity: string; signal: string; correctness: string }[];
  violations?: string[];
};
export type RequestRecord = { request_id: string; status: string; result: Result | null; created_at: string };
export type Model = { id: string; provider: string; tier: string; enabled: boolean; context_limit: number;
  synthetic: boolean; local?: boolean; provider_model_id?: string;
  output_limit: number; input_micro_usd_per_1k: number; output_micro_usd_per_1k: number;
  price_snapshot_id: string; supports_tools: boolean; supports_schema: boolean; supports_vision?: boolean };
export type PolicyConfig = { name: string; routing_mode: string; small_threshold: number; large_threshold: number;
  max_steps: number; adaptive_tokens: boolean; verification_enabled: boolean; escalation_enabled: boolean };
export type Policy = { id: string; config: PolicyConfig; checksum: string; created_at: string };

/** Prefer a typed denial's plain-language message (CF-161/162) over raw JSON. */
export function errorText(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string")
    return (detail as { message: string }).message;
  return JSON.stringify(detail);
}

export async function api<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const response = await fetch(`/api${path}`, { method: method || (body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  const data = await response.json();
  if (!response.ok) {
    if (Array.isArray(data.detail)) {
      const msg = data.detail
        .map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc || []).slice(-1)[0] || "field"}: ${d.msg || "invalid"}`)
        .join("; ");
      throw new Error(msg || "Validation failed");
    }
    throw new Error(errorText(data.detail));
  }
  return data as T;
}
/** USD per million tokens to the ledger unit; rounds up without floating-point overshoot. */
export const microPer1k = (usdPerMillion: string) => Math.ceil(Number((Number(usdPerMillion) * 1000).toFixed(6)));
export const usd = (micro: number | null | undefined, digits = 6) => micro == null ? "Unknown" : `$${(micro / 1e6).toFixed(digits)}`;
export function costLabel(result: Result): string {
  if (result.synthetic) return `Demo ${usd(result.cost_micro_usd)}`;
  if (!result.budget.model_calls) return "No model call";
  if (result.budget.usage_status !== "known" || result.cost_micro_usd == null) return "Usage unresolved";
  if (result.cost_basis === "provider_reported") return `Provider reported ${usd(result.cost_micro_usd)}`;
  if (["user_price_estimate", "owner_attested_free_quota_invoice_not_verified", "local_zero_or_user_unverified"].includes(result.cost_basis ?? "")) return `Price estimate ${usd(result.cost_micro_usd)}`;
  return "Cost basis unknown";
}
export const shortId = (id: string) => id.slice(0, 8);
export const isTerminal = (status: string) => !["queued", "planning", "executing"].includes(status);

export type StartingRoute = { scope: "local" | "zero_price" | "cloud_and_local"; cap: string };
/** Where a new message goes before the user chooses: local models first, and a cloud provider only
 *  when it is all that is connected. Paid models get a small cap, and only if a monthly limit is set. */
export async function startingRoute(models: Model[]): Promise<StartingRoute | null> {
  const usable = models.filter(m => m.enabled && !m.synthetic);
  if (!usable.length) return null;
  if (usable.some(m => m.local)) return { scope: "local", cap: "0" };
  if (usable.every(m => m.input_micro_usd_per_1k === 0 && m.output_micro_usd_per_1k === 0)) return { scope: "zero_price", cap: "0" };
  const limit = await api<{ configured: boolean; month: { remaining_micro_usd: number } | null }>("/v1/allowance").catch(() => null);
  return { scope: "cloud_and_local", cap: limit?.configured && (limit.month?.remaining_micro_usd ?? 0) > 0 ? "0.10" : "0" };
}
