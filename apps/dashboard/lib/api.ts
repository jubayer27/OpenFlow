export type Provider = {
  id: string;
  name: string;
  synthetic: boolean;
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
  synthetic: boolean; provider_model_id?: string;
  output_limit: number; input_micro_usd_per_1k: number; output_micro_usd_per_1k: number;
  price_snapshot_id: string; supports_tools: boolean; supports_schema: boolean };
export type PolicyConfig = { name: string; routing_mode: string; small_threshold: number; large_threshold: number;
  max_steps: number; adaptive_tokens: boolean; verification_enabled: boolean; escalation_enabled: boolean };
export type Policy = { id: string; config: PolicyConfig; checksum: string; created_at: string };

export async function api<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const response = await fetch(`/api${path}`, { method: method || (body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
  return data as T;
}
export const usd = (micro: number | null | undefined) => micro == null ? "Unknown" : `$${(micro / 1e6).toFixed(6)}`;
export const shortId = (id: string) => id.slice(0, 8);
export const isTerminal = (status: string) => !["queued", "planning", "executing"].includes(status);
