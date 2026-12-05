# Results

Two non-synthetic gate-policy reports (`run-2026-11-07` and `run-2026-11-07b`)
are committed as JSON and Markdown. Both are invalid (`valid_evidence: false`)
because of adapter errors. They are not evidence of routing performance. No valid
evaluation report is committed, so the routing/quota claim remains unvalidated.
The harness does not exercise the OpenCode plugin or delegation setup. Put future
real runs here (`--executor command`), including the Markdown report, JSON report,
and the `pins.json` that produced them.

Synthetic (`--executor stub`) reports are rejected here by `run_eval.py`; they test the harness,
not the router.
