# Formative usability execution pack — draft v0.1

Prepared 2026-11-04. No participants recruited, sessions conducted, consent obtained, ethics clearance established or ratings collected. This pack supports `docs/USER_STUDY_PROTOCOL.md`; an institution/supervisor must decide applicable ethics requirements before recruitment.

## Before any session

Freeze the intended audience, recruitment/sample rationale, comparator (if any), task order/counterbalancing, permitted assistance, timeout and completion rules, ordinal questions, missing/withdrawal handling and retention period. Record the exact source commit plus working-tree patch hashes, model/settings snapshot, execution mode and resource receipt. Synthetic mode supports interface evaluation only; separate feedback on answer quality requires an approved live-provider study. Do not run a participant's own sensitive prompts or collect their provider key.

Use a fresh temporary local database/vault, one API worker and loopback services. Prefer facilitator-controlled synthetic configuration. If real-provider tasks are approved, the facilitator configures credentials outside observation/recording and records a finite aggregate/per-session/per-turn cap. Saving a connection or seeing a zero-dollar estimate does not prove free quota or known final billing.

Read the consent explanation, allow questions, and obtain the institution's required consent record. Assign a pseudonym; keep any identity/contact mapping separately. Do not put consent signatures into the observations file. Copy `SESSION_FORM_v0.1.json` to a private location for each session; keep the public blank template unchanged.

## Tasks and suggested completion criteria

| Task | Prompt to participant | Observable criterion to freeze |
| --- | --- | --- |
| configure | Find where a provider/model is configured and explain which mode makes external calls. | Distinguishes mock from live; does not expose a key. Use a facilitator-prepared fixture for any credential entry. |
| chat_context | Start a conversation, send a message, send a follow-up, then reopen history. | Finds both saved turns and understands that older context may be omitted. |
| budget_receipt | Set an output cap and explain the resulting model, token and cost receipt. | Identifies the cap, selected model and the difference between estimated cost and provider evidence. |
| format_vs_correctness | Inspect a structured-output example. | Explains that valid JSON does not establish factual correctness. |
| failure_cancel_unknown_usage | Inspect an injected failure and cancel a synthetic delayed request. | Finds the failure/stop cause and explains that cancellation or unknown usage does not prove zero billing. Never cause a real failure just for this task. |
| history_privacy | Locate the trace, then delete a disposable conversation. | Finds the saved request; understands that content deletion retains accounting and does not erase backups/provider copies. |

Record task start/end, unaided completion, assistance and errors using prespecified rules. Leave unknown fields null. Ask the two project-specific 1–5 questions exactly as labelled in the form; retain negative comments. These questions are not SUS or another validated scale. Collect no prompts, answers, audio/video, identifying details or credentials by default.

## After collection

Apply the recorded retention/withdrawal rules, verify that pseudonyms contain no identifying details, and seal original observations before analysis. Report recruited/analyzed/missing counts, task-specific denominators, completion/assistance, time distributions, ordinal rating distributions and limitations. A formative convenience sample cannot establish adoption, model accuracy, population satisfaction or compute savings. Do not insert invented participant values into the paper.
