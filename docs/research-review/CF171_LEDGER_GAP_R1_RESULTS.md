# CF-171 R1: honest-provider ledger gap (results)

Protocol `CF171_LEDGER_GAP_R1_PROTOCOL.json` (sha256 prefix `9dad5586`), frozen 2026-12-09 before any CF-171 call. Receipts in `experiments/models/cf171-ledger-gap-r1/` (`local_receipt.json`, `openai_receipt.json`). Runner `scripts/run_cf171_ledger_gap.py`; offline tests `tests/test_cf171_ledger_gap.py`.

## Paid part (gpt-6-luna, Chat Completions, 130 calls, 2026-12-09 UTC)

All 130 calls were reserved before dispatch at the 30-minute cache-write input rate on the byte envelope. No call was refused, no ledger violation occurred, and the model was never substituted. Class-aware cost: $0.053648, exact; the 20 aborted streams were not billed ($0), as the 2026-12-09 usage export confirmed (study cap $0.25). (Superseded: before that export, the committed upper bound with the aborted streams held at their full reservation was $0.088606.)

| Condition | Calls | Usage reported | Input share: write / cached / uncached | Flat ledger vs billed | Uncached-rate reservation exceeded (exact tokens / byte envelope) | Cache-write-rate reservation exceeded |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| short_unique (~560 tokens) | 30 | 30 | 0 / 0 / 1.00 | 0.0% | 0/30 / 0/30 | 0/30 |
| long_unique (~5,300 tokens) | 30 | 30 | 0.9994 / 0 / 0.0006 | -19.9% | 30/30 / 0/30 | 0/30 |
| shared_prefix (10 groups x 4) | 40 | 40 | 0.9994 / 0 / 0.0006 | -19.9% | 40/40 / 0/40 | 0/40 |
| completed_stream (400-token cap) | 10 | 10 | 0.9989 / 0 / 0.0011 | -12.5% | 10/10 / 0/10 | 0/10 |
| aborted_stream (closed after 1 content chunk) | 20 | 0 (usage not received by the client) | not billed (0 requests, 0 tokens in export) | n/a (billed $0) | not applicable | not applicable |

Findings:

- **H1 supported.** Above the 1,024-token caching minimum, 99.9% of input tokens were billed as 30-minute cache writes (1.25x). The flat ledger (all input at the uncached rate) under-stated billed cost by 19.9% for 16-token answers and 12.5% for 400-token answers. Below the minimum, the flat ledger was exact.
- **H2 supported.** A reservation priced at the uncached input rate on exact prompt tokens was exceeded by the billed cost on every call with cache writes (80/80). OpenFlow's byte envelope (UTF-8 bytes + 256, about 4x the token count here) was never exceeded, because its over-reservation absorbs the 25% input surcharge. A reservation at the cache-write rate was never exceeded under either estimate.
- **H3 rejected.** Calls sharing a ~5,300-token prefix, about 1 s apart, read **zero** cached tokens: all 40 were billed as full cache writes, including the 30 repeat calls. Automatic caching therefore raised the cost of back-to-back reuse by 25% of input instead of lowering it. (CF-166, whose calls were also back-to-back, did record 22,124 cached-read tokens over the day, so reads are possible; R2 tests the role of the gap and `prompt_cache_key`.)
- **H4 supported.** All 20 client-cancelled streams ended without a usage chunk (usage unknown to the client); all 10 completed controls reported usage.
- **Abort billing: not billed.** The 2026-12-09 UTC usage export (sha256 e1f348ff), minus the 274 CF-166 calls, leaves 164 gpt-6-luna requests (= 110 R1 + 54 R2 calls with known usage), 704,267 input (687,097 write / 17,170 uncached / 0 cached), 4,616 output, re-priced $0.089912 = per-response settlements. The 20 cancelled streams added 0 requests, 0 tokens, $0.

## Free part (Ollama 0.35.0, qwen3.5:0.8b and 4b, 16 cases)

| Native prompt tokens | `/v1` prompt tokens | Retained |
| :--- | :---: | :---: |
| 1,308 / 1,848 / 3,105 / 3,707 | native minus 2 | 0.998-0.999 |
| 4,235 | 2,050 | 0.484 |
| 5,486 | 2,050 | 0.374 |
| 8,302 | 2,050 | 0.247 |
| 11,991 | 2,050 | 0.171 |

Both models gave identical counts. Every prompt above the 4,096-token default context was cut to exactly 2,050 prompt tokens on `/v1` with HTTP 200 and no other signal, losing 52% to 83% of the prompt. `prompt_truncation_suspected` flagged all 8 truncated cases and none of the 8 untruncated ones (**H5 supported**).

**Deviation from the protocol (disclosed):** the frozen analysis labelled a case "truncated" when `/v1` reported fewer tokens than the native API. `/v1` always reports 2 fewer tokens (its chat template differs), so that rule labelled all 16 cases truncated and the receipt's `summary.truncated` reads 16. This write-up instead counts a case as truncated when `/v1` reports under 90% of the native count; the raw counts above are unaffected.

## Limits

One provider, one model, one day; prompts are FinQA filing text; caching behaviour may depend on load and routing. The flat-ledger error depends on the output share of cost. The local result is one Ollama version on one machine.

## R2 follow-up: cache reuse timing (`CF171_CACHE_REUSE_R2_PROTOCOL.json`, prefix `9a40c0aa`)

Frozen after R1 and before any R2 call. 54 calls: gap between calls sharing a ~5,300-token prefix of 2 s, 10 s or 30 s, with and without a per-group `prompt_cache_key`, 3 groups x 3 calls per cell. Receipt `r2_cache_reuse_receipt.json`; cost $0.036264, no unknown usage, no violations.

| Gap | `prompt_cache_key` | Later calls with any cached read | Later-call input billed as cache write | Flat ledger vs billed |
| :--- | :--- | :---: | :---: | :---: |
| 2 s | absent / set | 0/6 / 0/6 | 99.94% / 99.94% | -19.9% / -19.9% |
| 10 s | absent / set | 0/6 / 0/6 | 99.94% / 99.94% | -19.9% / -19.9% |
| 30 s | absent / set | 0/6 / 0/6 | 99.94% / 99.95% | -19.9% / -19.9% |

**H6 supported; H7 rejected.** Across R1 and R2, 0 of 66 repeat calls that shared a prefix with an earlier call 1 to 30 s before read any cached token; every one was billed as a full cache write. A shared `prompt_cache_key` did not change this. The billing class of a call therefore could not be predicted from prompt structure on this day, so a sound pre-dispatch reservation has to price input at the highest class it may be billed in.

The per-response billing classes match the 2026-12-09 usage export to the micro-dollar: after subtracting the 274 CF-166 calls, the export's 164 requests (687,097 cache-write / 17,170 uncached / 0 cached input, 4,616 output) re-price to $0.089912, the sum of the R1 and R2 per-response settlements.

## Spend

CF-171 R1 $0.053648 plus R2 $0.036264 = $0.089912, exact (confirmed by the 2026-12-09 usage export); the 20 cancelled streams cost $0. With CF-166 ($0.031785 re-priced), cumulative paid spend is $0.121697 (re-priced) of the owner's $1.00 experiment budget and $5.00 total cap.

(Superseded: before the export, the upper bounds were $0.124870 for CF-171, with the 20 cancelled streams held at their full reservations of $0.034958, and $0.156655 cumulative.)
