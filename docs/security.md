# Local prototype security boundaries

The API and dashboard bind to loopback. API bearer authentication is enabled when `COMPUTEFLOW_API_KEY` is set in both server environments. The current build is for a trusted local researcher, not an internet-facing service.

- Prompts are held transiently; hashes and nonsecret runtime configurations are stored. Returned model answers can contain prompt fragments. Review trace/result exports before sharing. Prompt hashing is not anonymization.
- User metadata is excluded from persisted request configuration. Policy and model capability snapshots do not include credentials. The current mock provider needs no credential.
- Policies are checksum-addressed immutable revisions. Input cannot change system caps or activate tools. Model disablement applies to future admission.
- Every model dispatch requires a database-atomic reservation. Missing, cancelled, or interrupted provider usage remains uncertain and retains its allowance. Provider-reported overspend is flagged. No universal promise about actual remote billing is made.
- The controller caps actions and steps. The queue caps at 32 pending/running requests with four active executions; two synthetic experiments may run concurrently.
- The API rejects untrusted Host headers; both API and dashboard proxy reject foreign browser origins and cross-site Fetch Metadata. Loopback hosts are allowed by default. Explicit deployment host/origin lists are available in `.env.example`; they are not substitutes for user authentication. The dashboard still has no user accounts and forwards its server API credential for every allowed local caller.
- Immediate queue cancellation and shutdown persist terminal results without dispatch. Unexpected worker errors retain uncertain outstanding reservations and do not expose exception messages. A database outage can still prevent terminal persistence; durable ownership/recovery remains a release gate.
- Generated code execution, tools, custom provider URLs, credential administration, account management, and remote deployment are disabled/pending.
- Process restart marks interrupted requests and unsettled reservations uncertain and does not resubmit them. Run one API process; multiworker ownership and recovery are not verified.
- Development SQLite permits automatic creation of missing tables. Use reviewed migrations for the research database. Existing prototype data must be backed up and explicitly migrated/stamped after schema inspection; do not run initial migration blindly on an existing store.

Still required before remote exposure: deployment-specific host/origin and CSRF review, rate limiting, authenticated user isolation, encrypted credential storage, request/answer retention and deletion controls, audit logging, and hardened isolated verification. Never expose the dashboard using only its server-side API key.
