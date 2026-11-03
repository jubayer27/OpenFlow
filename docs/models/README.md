# OpenAI provider selection — CF-004, 2026-10-07

Owner selected OpenAI. Proposed served pair: GPT-6 Luna (`gpt-6-luna`) for lower-cost requests and GPT-6.1 Sol (`gpt-6.1-sol`) as the stronger candidate. These roles follow official model positioning; no measured task-quality advantage is claimed. GPT-6 Astra is documented as an alternate flagship, not selected for this cost-sensitive first pair. Model-pair approval, settings and study freeze remain pending.

Official docs fetched on 2026-10-07: [models](https://developers.openai.com/api/docs/models), [pricing](https://developers.openai.com/api/docs/pricing), [Luna](https://developers.openai.com/api/docs/models/gpt-6-luna), [Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol) and [Astra](https://developers.openai.com/api/docs/models/gpt-6-astra). Public Markdown copies and hashes are retained in Git-ignored `experiments/model-snapshots/openai-2026-10-07`; `OPENAI_SELECTION_DRAFT.json` records the proposal and evidence.

| Candidate | Standard short-context input USD / 1M tokens | Output USD / 1M tokens |
|---|---:|---:|
| GPT-6 Luna | 0.10 | 0.50 |
| GPT-6.1 Sol | 2.00 | 10.00 |

These are the documented base rates, not a total pilot quotation. Cached input, cache writes, reasoning/output usage, long context, region, processing tier and any embeddings/tools/verifiers require explicit accounting. Capture/update prices before the reviewed freeze. Official pages list the named IDs without dated immutable snapshot IDs; preserve documentation and returned provider model identity, and do not claim a dated weight/version pin that the provider does not publish.

Both model pages list text Chat Completions support. Sol does not support `none` or `minimal` reasoning; Luna does support `none`. Current app provides buffered Chat Completions only. No live request/schema/access/billing compatibility has been verified; a future adapter needs offline tests and approved capped live checks. No configuration, API credentials or live study protocol was installed by this selection.

Account access/rate limits, provider terms, credentials, model pair, reasoning settings, output allowances, complete accounting and baseline checkpoint/embedding adaptation remain pending. RouteLLM's historical scoring model pair is distinct from this proposed served pair; transfer/adaptation must be explicit and validated. Keep its embedding calls reservation-backed or separately authorized/accounted as development expense; do not call them during offline preparation.

Next: establish whether the owner already has an OpenAI API project/key. Store credentials locally through the application's private provider connection, never in chat, Notion or exported protocol files. Finish offline adapter/accounting preparation before requesting a concrete pilot spend cap. Provider selection does not authorize any spending. All provider calls in this step: zero.
