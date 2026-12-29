# Local API provider connections

This feature supports the first product target: one trusted local user can connect multiple provider accounts and models in a locally hosted ComputeFlow installation. It is not a hosted multiuser credential service. No live smoke test or research evaluation has run; adapter tests use an in-memory HTTP transport.

## Connect and use

1. Download and run the repository locally using [LOCAL_HOSTING.md](LOCAL_HOSTING.md). Open **Providers → Add API provider**.
2. Choose OpenRouter, Groq, or a custom compatible HTTPS API. Add one connection per provider account/key; you may create multiple connections, including multiple accounts on the same provider. Enter a connection name and API key in the password field. Use provider-account credentials, not the dashboard's optional API bearer key.
3. Add one or more models with a local alias, exact provider model ID, context/output limits, a routing tier, token-cap parameter, current input/output USD prices per million tokens, source URL and checked date. These values remain user supplied and unverified. No guessed model IDs, prices or capability scores are installed.
4. Save. This performs no provider request. The API key is encrypted on the server and cleared from the form; public responses expose only credential status.
5. Optionally choose **Check metadata access**. This makes a GET `/models` request and reports accessible IDs; it does not run inference or establish model quality. The provider controls metadata availability and any associated account policy.
6. Open **Live Router**, select **Live API**, choose automatic routing across enabled live models or one model, and preview the plan. Preview does not dispatch.
7. Set the estimated cost, token, call and deadline caps. Authorize live calls in the form before executing. The submitted request and cap are recorded. The prompt leaves your machine for the selected provider; answers can contain prompt fragments and are retained locally.

Disable a connection to stop future admission, or use **Rotate credential** to replace its key. Use **Edit prices** when a provider changes its prices; previously saved request policy/model snapshots remain unchanged. In-flight calls cannot be recalled by disabling the connection.

## Adapter contract

The presets follow [OpenRouter's chat reference](https://openrouter.ai/docs/api_reference/overview) and [Groq's API reference](https://console.groq.com/docs/api-reference). Groq uses `max_completion_tokens`; OpenRouter uses `max_tokens`. Custom APIs can choose either parameter. Supported requests are one text user message, one nonstreaming answer and no tools. JSON expectation is a local parse check, not a provider schema guarantee. Gateway auto-routing/dynamic variants and Groq compound-tool models are rejected. Unsupported tools, model substitution or response forms fail conservatively.

Every outbound completion follows a durable reservation. The adapter sends one HTTP attempt, does not follow redirects, disables environment proxies, requests no plugins/tools, and disables OpenRouter provider fallback. Local cancellation/deadline stops waiting but does not prove remote cancellation or billing. Missing/malformed usage or transport failure retains an uncertain allowance and stops further live dispatch.

Live mode requires an explicit finite per-request USD cap and `best_effort` accounting. Admission relies on a local token heuristic and user prices; strict remote billing guarantees are unavailable. Reported prompt/completion token counts settle the ledger; reasoning counts are treated as an output subset. OpenRouter usage cost is converted from its [USD-denominated credits](https://openrouter.ai/support/) to integer micro-USD with upward rounding. Groq/custom costs use the user price snapshot and are labeled estimates. Neither includes a guaranteed invoice total, credit-purchase fees, independent BYOK billing or every possible provider charge. Overspend relative to reservation is recorded and prevents further dispatch.

## Vault and endpoints

Fernet encryption uses a local owner-only `0600` master key at `.computeflow/provider.key`, excluded from Git. Back up the database and key separately; losing the key prevents decryption of saved credentials. The local OS account can read both; encryption does not defend against compromise of that account. Administrators can inject `COMPUTEFLOW_VAULT_KEY` through their secret manager instead. Never commit or share either key.

Default outbound host allowlist: `api.openai.com,openrouter.ai,api.groq.com,integrate.api.nvidia.com,api.anthropic.com,generativelanguage.googleapis.com`. NVIDIA is configured as a custom compatible API with base URL `https://integrate.api.nvidia.com/v1`; no native-reasoning or live-account compatibility claim is implied. Custom endpoints require the server administrator to set `COMPUTEFLOW_PROVIDER_HOSTS`; endpoints must use HTTPS/443 with no userinfo, query or fragment. Do not enable a hostname you do not control/trust. This is an administrator trust boundary, not general arbitrary-URL support. Native Anthropic/Gemini protocols, insecure localhost inference, streaming tokens, full chat history, hosted accounts and secret deletion/retention workflows remain pending.

## NVIDIA exploratory configuration — 2026-10-13

The local form is prepared with Lightning 30B-A3B (small candidate) and Super 120B-A12B (large candidate), based on current official free-endpoint pages. See docs/models/NVIDIA_SELECTION_DRAFT_2026-10-13.json for exact IDs, source hashes, dates/licences and preview rationale. Both use max_tokens, a local 4096 output cap and conservative 1000000 context cap; these are runtime settings, not validated endpoint maxima. Zero prices provisionally describe the advertised trial cash price, not compute cost or verified account billing. NVIDIA trial credits/limits and internal-evaluation terms still apply. No NVIDIA credential was entered or inference dispatched.

The host addition admits only integrate.api.nvidia.com under the HTTPS/443 and URL rules. An explicit administrator COMPUTEFLOW_PROVIDER_HOSTS override still takes precedence; add this exact host there if an installation sets its own list. Never use a wildcard.

## Costs that limits depend on (CF-178, CF-179)

- **Price of 0.** A new cloud model with both prices at 0 needs `free_quota_confirmed: true` (a checkbox in the dashboard), because spending limits cannot see a charge that is recorded as 0. Models saved earlier are not changed.
- **Images.** A paid model with image support needs `max_tokens_per_image`, the most input tokens the provider bills for one image. Providers bill images differently by size and model, so there is no safe default. A paid model saved earlier without it does not accept images until you enter it in **Connections**.
- **Long prompts.** Some providers charge a higher rate for every token once a prompt passes a threshold. A model here has one price, so a prompt that could exceed 200,000 tokens is not sent to a paid cloud model. For Claude Haiku 5.5 the limit is 99,999 tokens, because its price goes up at 100,000.
- **Service tier.** Calls to `api.openai.com` ask for the `default` tier. If the answer names another tier, its cost is unknown and the full hold stays until you settle it.
- **Cache writes.** Some providers store the prompt for reuse and bill that input above the plain input price (OpenAI and Anthropic list 1.25 times). A new paid model therefore needs `cache_write_micro_usd_per_1k`. If the price page lists none, enter the input price. Gemini and Groq list no such charge and are not asked.
- **A charge without a price.** If an answer reports cache-write tokens and the model has no price for them, the cost of that call is unknown and its full hold stays until you settle it. A model saved earlier without the price keeps working; its holds assume 1.25 times the input price, and **Connections** asks for the real one. Cached reads without a price are booked at the input price, which is never too low.
- **Longer cache writes** (one hour or more) have their own optional price, `extended_cache_write_micro_usd_per_1k`. OpenFlow does not ask providers for them. If an answer reports them and the price is missing, the cost is unknown.
- **Changing prices.** **Edit prices** changes the saved prices of a connection and records the day you checked them. Calls that are already settled keep their cost.

## Keys (CF-179)

Spaces and line breaks in a pasted key are removed. "Key not accepted" means the provider does not know the key (401, or 400 from Gemini). "Key has no permission" means it knows the key but refuses the request (403); check the key's permissions and project on the provider's site.
