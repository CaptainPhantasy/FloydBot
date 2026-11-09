# FloydBot contributor instructions

The owner chooses every bot provider and model. Preserve those choices.
Keep repairs scoped to the assigned task. Do not merge, force-push, or change main.
Test whether each repaired feature works for the human user and the stated use case.
The owner forbids adding access gates, login requirements, approval walls, or command restrictions without their explicit approval. A review suggestion is not approval.

## PR #1 review repair assignment

These are the exact review findings for Preview at 08e6ea37854fa64aecf675f4084edaa5b3b74e94. Repair the three functional defects with focused regression coverage. The owner has now explicitly approved the browser request check ("Allow the browser request check"). Validate browser commands against this instance's local and actual Tailscale origins before dispatch. Do not add a login, bot approvals, or local-user authentication; those remain outside this approval.

### floydbot/agent.py:175

Source: https://github.com/CaptainPhantasy/FloydBot/pull/1#discussion_r4511017937

**<sub><sub>![P2 Badge](https://img.shields.io/badge/P2-yellow?style=flat)</sub></sub>  Copy the fallback tool list before adding connection tools**

When Safari tool discovery fails, `available_tools` aliases the module-level `TOOLS` list, so these in-place additions permanently append the current bot’s Zapier and MCP definitions to the shared base tools. With Safari unavailable, two sequential runs with one assigned MCP action already send that action twice on the second request. Subsequent bots also receive stale definitions for connections they are not assigned, despite having no corresponding runtime routes, leading to unusable tool calls and continually growing request payloads. Copy the fallback list before appending per-run tools.

Useful? React with 👍 / 👎.

<!-- codex-code-review-finding:v1 -->

### floydbot/context.py:188

Source: https://github.com/CaptainPhantasy/FloydBot/pull/1#discussion_r4511017942

**<sub><sub>![P2 Badge](https://img.shields.io/badge/P2-yellow?style=flat)</sub></sub>  Preserve bootstrap resets made during an active run**

If the owner saves `BOOTSTRAP.md` while a run is active, `save_layers()` resets `bootstrapped` to false so the edited setup instructions will run again. However, completion of the already-active run unconditionally overwrites that reset with true, even though that run never received the edited file. This reproducibly leaves the new bootstrap instructions out of the next conversation and subsequent runs, contrary to the editor’s promised restart behavior. Only mark bootstrap complete if the run consumed the current bootstrap version and no newer reset occurred.

Useful? React with 👍 / 👎.

<!-- codex-code-review-finding:v1 -->

### floydbot/agent.py:207

Source: https://github.com/CaptainPhantasy/FloydBot/pull/1#discussion_r4511017948

**<sub><sub>![P2 Badge](https://img.shields.io/badge/P2-yellow?style=flat)</sub></sub>  Retain reservations when cancellation leaves usage incomplete**

If an Anthropic run is stopped after text has streamed but before the final output-usage event, `providers.stream()` returns the initial `message_start` counters, which can still report zero output tokens. This unconditional settlement treats those partial counters as final, marks the usage record complete, and releases the entire reservation even though generated output remains unaccounted for. A reproduced cancelled stream containing an answer was charged only for its input, with no unsettled reservation remaining. Track whether final usage was received and retain an uncertain reservation when cancellation interrupts accounting.

Useful? React with 👍 / 👎.

<!-- codex-code-review-finding:v1 -->

### floydbot/mcp_connections.py:247

Source: https://github.com/CaptainPhantasy/FloydBot/pull/1#discussion_r4511026430

<!-- codex-security-review-finding:v1 -->

### 🛡️ Codex Security Review · _Automatically triggered_

**<sub><sub>![P2 Badge](https://img.shields.io/badge/P2-yellow?style=flat)</sub></sub> Security: Require same-origin auth before launching MCP programs**

On a deployed instance, a lower-privileged local user—or a malicious page whose browser permits a simple cross-origin POST to loopback—can submit `transport: "stdio"`, `command: "/bin/sh"`, and attacker-chosen arguments. The handler accepts JSON carried as CORS-safelisted `text/plain` without authentication, Origin validation, or a CSRF token; this route then constructs `Connection` and requests discovery, launching the program before bot assignment. Require an authenticated per-install session plus Origin/CSRF and `application/json` checks before allowing local MCP execution.

Useful? React with 👍 / 👎.

## GitGuardian finding

Incident 39805053 flags evidence/live-autonomy/466eae9620634ced92a0d897d6131b3b.json in historical commit 266e78f67c2a6543e88c42f15079ecf4b67ec8cd. Investigate the source: tests/live_autonomy.py creates token = uuid.uuid4().hex at line 39, uses it for the output filename and verifies the same marker through file creation and durable memory across two check-ins. It is a test verification marker, not an access credential. Do not rotate unrelated credentials, fabricate secrets, suppress the scanner broadly, or rewrite history. Record the evidence and any narrow remediation that is actually justified.

## Repair recovery status

The functional repair candidate was recovered from FATCHIN job `job_20261109T090618Z_2152ba9e`. That run reached its 80-iteration limit and is FAILED, not successful. Its five application-file edits are now applied here. Its regression tests were corrected to exercise the actual failures: two consecutive assigned-tool requests plus an unassigned bot; one startup edit during an active run followed by another run; cancellation immediately after answer text and before final provider usage. All three scenarios were demonstrated to fail on the reviewed commit.

For the next repair pass, inspect the existing fixes and run the configured checks. Only change code if an actual defect remains. The configured Python check creates an isolated environment inside FATCHIN's excluded dependency folder, so MCP fixture child processes can import the installed SDK without changing the app's environment or weakening any checks. Do not try to install packages repeatedly through the agent command tool.

The browser request component is now approved. Verify legitimate local/Tailscale writes and reject unrelated-page writes and MCP setup before dispatch. Leave the broader security finding open and accurately explain that local-user authentication has not been authorized. The GitGuardian investigation is recorded at https://github.com/CaptainPhantasy/FloydBot/pull/1#issuecomment-6736421631 . Its historical test marker is not a credential. Do not alter unrelated app settings or attempt to make that historical warning disappear by changing current test data.

The owner also reported a rotated Google Maps key requiring remote cleanup. Treat that as a separate report; do not assume the previously investigated test marker explains it. Locate the exact affected repository and history before changing or claiming to clear that report. Never copy a key into comments, logs, evidence, or test fixtures.
