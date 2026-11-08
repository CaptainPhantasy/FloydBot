# FLOYDBOT harness design

Target: the application's built-in model runtime in floydbot/agent.py, not a new governing harness for Codex. Applied the Frontier Infra design-agent-harness guidance for observable state, recovery and adapter boundaries, alongside the four named owner skills. No Frontier SDK, approval policy or platform gate was installed. Frontier conformance is UNSCORED.

Action space: existing file, command, fetch, native Safari, selected-login and orchestrator tools. Observation: streamed text, tool events, persisted run states, per-model usage, saved conversation transcripts. Recovery: interrupted-run marking, persisted recurring claims, startup notes, owner Pause and conversation access. Context budget: stable system prefix, short skill/transcript catalogs, recent activity and owner-edited durable memory. External data is task context; owner model selection remains authoritative.

State locations: Preview code /Volumes/Storage/FLOYDBOT-Preview; data ~/.floydbot-preview; agent notes agents/<id>; launchd com.floyd.floydbot-preview. Main and Preview use separate ports and data. A Mac sleep, network loss or provider outage can delay work. Existing failures are visible; no hidden model fallback is attempted.

Acceptance evidence: ../preview-cards-mind-gui.json, ../preview-gui-review.json, ../preview-live-autonomy.json, tests/test_autonomy.py and tests/test_caching.py. Full regression execution is recorded by the task receipt ledger.
