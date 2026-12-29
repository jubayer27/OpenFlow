# Run OpenFlow on your computer

OpenFlow is a single-user workspace. The dashboard, API, conversation database, and credential vault run on your computer. Connect a local model, an API with a free quota, or a paid API account.

## Install and start

Use macOS or Linux, including a Linux environment under WSL. The launcher uses Python 3.12+, uv, and Node.js 24 LTS or a compatible newer LTS with npm. An automated check runs this install, a restart and a stop on macOS and Ubuntu. For WSL, run local inference runtimes where their loopback API is reachable from the same Linux environment.

From the OpenFlow source directory:

```sh
./openflow --install
```

This installs dependencies from the repository locks, builds the dashboard, and opens the workspace at `http://127.0.0.1:3000`. On later starts, run `./openflow`. Press Ctrl+C in the terminal to stop both services. Answers that are still being written get up to 20 seconds to finish, so that their real cost is recorded. After updating source, run with `--install` to update the dependencies and the dashboard. Use `--no-browser` when the browser cannot open automatically.

For alternate ports or a private data directory on a local drive:

```sh
./openflow --data-dir "$HOME/OpenFlow data" --port 13000 --api-port 18000
```

The launcher creates a new data directory with owner-only permissions and holds a lock while it uses that database. For a fresh install, the default is `~/Library/Application Support/OpenFlow` on macOS and `$XDG_DATA_HOME/OpenFlow` or `~/.local/share/OpenFlow` on Linux. The launcher keeps using an existing project-local `computeflow.db` and `.computeflow/provider.key` if present. To use explicit SQLite and vault environment settings, set both `COMPUTEFLOW_DATABASE_URL` and `COMPUTEFLOW_VAULT_PATH` and omit `--data-dir`.

## Set up your models

The first visit opens **Quick setup**, which covers local models, an optional cloud provider and a monthly limit for all paid calls. Reopen it from **Settings**. The details below explain each choice.

1. **Start on your computer.** Run Ollama or LM Studio with a downloaded model. Quick setup and **Connections** list the models they find, and you choose which to connect. Discovery checks metadata and does not send prompts. Inference stays local when the runtime itself serves a downloaded model locally. Models that Ollama reports as embedding-only are left out, because they cannot answer a message. When you download another model later, **Connections** offers to add it. Ollama cloud-tagged models are excluded from local discovery and registration. For offline use, disable Ollama's cloud features and use local endpoints you control. [Ollama local-only setup](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)
2. **Add a cloud account.** Under **Connections**, choose OpenAI API, Google Gemini, Anthropic, OpenRouter, Groq, NVIDIA NIM, or an administrator-approved custom endpoint. Use an API key for the provider project you intend to use. OpenAI here uses the Chat Completions API. Paste the key, choose a model from the list, then confirm its limits and the rates that apply to your API project. Use **Manual setup** for several models, cache prices or a custom endpoint. **Test connection** checks advertised model IDs without running inference. [OpenAI API reference](https://developers.openai.com/api/reference/resources/chat) · [Gemini API billing](https://ai.google.dev/gemini-api/docs/billing)
3. **Choose the scope for the turn.** **On this computer** keeps OpenFlow dispatches inside configured local runtimes. **Local and free APIs** also allows enabled models with both configured input and output prices at zero. Confirm your account's free API quota and billing behavior before selecting it. **Local and cloud APIs** permits the mixed pool and requires a positive USD cap. Credentials are saved separately from chat content. [OpenAI account billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)
4. **Choose the policy.** **Daily · One call** selects by estimated reservation cost among feasible models and requests lower reasoning overhead from Ollama. **Verify & adapt** can make a second call when the policy allows it and the remaining budget fits. **Higher tier first** uses your assigned tiers. See the model and usage receipt under each reply.

Paid API usage follows the account tied to the key, including applicable credits or free allowances. ChatGPT and Gemini consumer app plans use separate API billing arrangements. OpenFlow applies the entered rates to its per-turn reservations. A provider may charge a timeout or bill past a reservation. OpenFlow keeps uncertain usage unresolved and stops further dispatch for that turn. It shows provider-reported amounts, estimates, and unresolved turns separately.

## Work on a saved task

Open **Tasks**, describe what you want done, and choose a model routing option. Open **Saved tasks** to pick up an earlier conversation. For an existing project, start with `./openflow --workspace-dir "/path/to/project"` and choose the files the task needs from **Workspace files**. The picker can attach source and plain text, extract text from Word `.docx` files, or send an image to a compatible vision model. Choose an existing text or source file under **File to edit** when you want a direct edit. Review the proposed diff and select **Apply this edit**. If the file changes after the proposal, run the task again. One edit can cover up to four files.

- **On this device** is the default. OpenFlow sends the task and selected files only to configured local models.
- **Local and zero-price APIs** uses configured zero rates. Confirm the provider account's quota and billing terms. **Local and paid APIs** requires a positive per-run cap. Both routes can send the current description and a limited amount of earlier cloud-eligible text. They require approval to send current file excerpts or images. A task's local-only and file-based exchanges stay out of later cloud prompts.
- **Cloud plan, local work** uses the USD cap for one short planning call. The planner receives the current task description. The local worker can use selected files, recent exchanges, and the plan.

Check the receipt next to each result for the model, tokens, and cost basis. **Spending** on Home shows provider-reported amounts, configured-price estimates, and results with unresolved usage. The dashboard excludes demo values from those figures. Local inference uses device resources even when the API cost is zero.

## Return a structured function sample

API clients that use `POST /v1/workflows` can request a structured function sample. Set `function_sample_bundle` to the function name. Optionally supply `function_sample_metadata` with the string fields `service`, `owner`, and `version` when those values are already available. The runner uses the caller's fields directly, validates the integer sample output, and serializes the complete JSON locally. This option is exposed through the workflow API.

## Keep and move local data

Each data directory holds a SQLite database and its matching vault key. The database contains conversation content and request receipts. OpenFlow encrypts provider credentials with the vault key. If you lose that key, saved credentials cannot be recovered. Use storage protected by your device's account and disk encryption. Keep both files together when moving the installation.

With the launcher stopped, create and restore the paired backup using the actual SQLite and vault paths:

```sh
.venv/bin/python -m computeflow.backup create "$HOME/OpenFlow-backup" \
  --database "$HOME/OpenFlow data/computeflow.db" \
  --vault "$HOME/OpenFlow data/provider.key" --services-stopped
.venv/bin/python -m computeflow.backup restore "$HOME/OpenFlow restored" \
  --source "$HOME/OpenFlow-backup" --services-stopped
./openflow --data-dir "$HOME/OpenFlow restored"
```

Use new destination directories. The backup includes the key in an owner-only folder. Keep that folder on private encrypted storage. Delete one conversation from **History and privacy** in Chat, or every chat, task, answer and workflow file at once from **Settings**. Costs, connections and settings remain, and older backups still contain previous content.

OpenFlow had a Videos page for a short time in December 2026. Videos made with it are still in the `Videos` folder of the data folder, beside the key, each as `video.mp4` in its own project folder. OpenFlow no longer reads that folder, does not back it up, and does not remove it with the other saved data. Its `engine`, `voice` and `browser` folders hold only downloaded tools, and `pexels.key` is your Pexels key if you saved one. Copy what you want to keep, then delete the folder yourself.

**Connections** can delete a provider together with its saved key. Its name and prices stay on record so that earlier costs remain explained.

When an update changes how data is stored, the launcher first saves a private copy in the `Backups` folder beside the vault key and keeps the newest three. If that copy fails, OpenFlow does not start and changes nothing. `--skip-backup` starts it anyway. An older OpenFlow refuses data that a newer version has used. To go back, restore the copy into a new data directory as shown above.

## Use the file companion

In Chat, switch **Chat experience** to **Local PC Companion**. The launcher creates an empty private Workspace folder beside the vault. Use `./openflow --workspace-dir "/path/to/a/project"` to make an existing local project folder available. The companion asks before reading selected files or creating an output by default. Approved output files go into `workspace-output/`. If a file of that name already exists, choose a new filename. When using the companion's cloud-capable modes, approved context may be sent to a configured provider.

## Local release boundary

The launcher binds both services to loopback and shares an API credential with the dashboard proxy. It serves one local user and does not start a public endpoint. Use the matching browser on the same machine. Collect startup output from the terminal if either service fails. Paid provider access depends on provider availability, key permissions, and regional account eligibility. Live paid invoice matching, broad platform acceptance, and measured savings or usability remain separate release checks.
