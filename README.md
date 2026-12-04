# OpenFlow v3.1 review bundle

Requirements: Python 3.10 or later. The checker uses only the standard library.

Extract this archive into a new directory and run:

    python3 -I audit_paper_panel.py

The checker verifies the file manifest, recomputes the paired contrasts in
Table 8, and checks the distinction between the procedure and strict cloud
results. It uses reduced outcomes derived from the reports identified in
source-receipts.json. Numeric pair identifiers are local to each study.

The archive contains recorded outcomes. It does not run live provider calls,
re-score raw model outputs, or validate provider invoices. It omits credentials,
source prompts, raw replies, hidden tests, and provider request identifiers.
The Markdown is supplied for review and editing. It is formatted as shown in
the included PDF. The workflow diagram is also available as a vector PDF.
