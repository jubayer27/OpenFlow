# ADR-008 — Local encrypted provider connections and explicit live mode

Date: 2026-10-05. Tasks: CF-008/020/021/029/044.

Owner requested adding provider APIs for everyday users. Implement a local single-user configuration path before hosted account/credential management. OpenRouter/Groq presets and administrator-allowlisted compatible HTTPS endpoints share a one-attempt nonstreaming text adapter. API keys are write-only in public contracts, Fernet-encrypted at rest using a local owner-only key or administrator-injected master key. Do not infer model IDs, capability rankings or prices from a credential.

Separate mock/live pools; defaults remain mock. Live execution requires a recorded finite request cost cap and explicit best-effort accounting. Strict admission cannot promise remote spend because token estimation, supplied prices, provider usage and independent fees are uncertain. Unknown live usage retains the allowance and stops further dispatch. Provider-reported inference costs and user-price estimates are labeled separately.

Disable gateway fallback/implicit auto-router variants and compound-tool models. Test the transport entirely offline before any capped real smoke. Preserve synthetic experiments as mock-only, with hidden scoring outside the controller. Revisit for provider tokenizers, verified fee/cache usage contracts, native APIs, streaming/history, key deletion and hosted user isolation. No research effectiveness or adoption claim follows from this feature.
