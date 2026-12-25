# Release readiness and research evidence

Updated 2026-12-24 (CF-179, version 0.3.2).

**Target:** one person runs OpenFlow on their own macOS or Linux computer, with local models and optional cloud accounts. A public or shared deployment is outside this target. Do not expose the dashboard to a network.

## Gates for local use

| Gate | Status | Evidence |
| --- | --- | --- |
| Offline reliability | Pass | Python tests, managed browser tests, Ruff, typecheck and production build. Counts are in `SESSION_LOG.md`. |
| Spending limits | Pass in simulated tests | One conditional database update settles each charge, tested with two callers at once. The monthly limit covers Chat, Tasks, the file companion, `/v1/execute`, `/v1/requests` and the workflow proxy. A charge without a saved price stays held as unknown. `tests/test_cf178_limits.py`, `tests/test_cf179_missing_prices.py`. Not compared with a provider's invoice |
| Install, start, restart, stop | Automated | `scripts/check_first_start.py` runs in CI on `ubuntu-latest` and `macos-latest` with an empty home directory |
| Real local models | Pass on Linux, small models | Version 0.3.0 with Ollama 0.40.25 with qwen3:1.7b, smollm2:360m and nomic-embed-text, 2026-12-24: setup, chat with a follow-up, a file edit that was reviewed and applied, a file question, Compound workflow and Agent. Not repeated on the owner's Mac |
| Real cloud providers | Partly checked | Earlier capped research calls covered OpenAI. The Anthropic and Gemini adapters are tested with recorded shapes only |
| Safe updates | Pass | Automatic copy before a data change, restore, and refusal of newer data are tested |
| Privacy | Pass | Delete one conversation, all saved content, or a provider and its key. A test searches the files on disk for the deleted text |
| Known package advisories | None on 2026-12-24 | `npm audit` and `pip-audit` on the locked dependencies |
| License | **Open, owner decision** | The repository has no license, so nobody else has permission to use or change the code |

## Known limits

- One API process and one user. Several processes on one database are not supported, and a lock on the SQLite file prevents it.
- SQLite only. PostgreSQL is used by some tests, but its money columns end at 2,147 USD, its ID columns are shorter than the IDs the proxy accepts, and nothing runs its migrations.
- The token bound behind every reservation holds for tokenizers that work on UTF-8 bytes, including those that normalize text first. Closed tokenizers (Claude, Gemini) cannot be checked, and text that a provider adds is covered only by the model's `input_token_overhead`.
- A call that the provider refused with 401 or 429 keeps its hold until the owner settles it.
- There is no automatic comparison with a provider's cost report, no metrics page and no container image.
- Costs of cloud calls use the prices the owner entered. A provider may bill differently.
- For a model saved before version 0.3.2 without a cache-write price, holds assume 1.25 times the input price. A provider that bills more than that for a cache write could exceed the hold until the real price is entered.
- LM Studio discovery is tested with recorded shapes only.
- Request history is kept until the owner deletes it. There is no automatic expiry.

## What the paper can claim

Use bounded statements tied to artifacts: “The offline prototype passed N specified checks on the recorded revision and environment.” Report which faults and workflows those checks cover. Synthetic fixture scores do not measure real-model accuracy or establish budget savings. The local trial above shows that the software runs; it does not measure answer quality.

Report measured quality, cost, latency, failure rates, uncertainty and the tested workload from the recorded studies only. Retain negative outcomes and limitations. No user study has run, so no satisfaction or adoption claim is supported.

The earlier version of this page, with the research gates as of November 2026, is in Git history. Open research work is tracked in `TASKS.md`.
