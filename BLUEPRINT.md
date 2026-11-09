# GROKBOT → FLOYDBOT rebuild blueprint

Inspected on November 7, 2026. Target: a personal application running on the owner's Mac Mini, usable from an iPhone over the owner's existing Tailscale network. Model credentials and the default coding platform belong to the owner. No Cursor subscription or Cursor-hosted computer is required by FLOYDBOT.

This document separates **observed GROKBOT behavior and contracts**, **implemented FLOYDBOT MVP behavior**, and **future full-platform equivalents**. The installed desktop bundle is available; the original private source repository and hosted backend are not. Server database internals are therefore not presented as recovered facts. The replacement data structures below are explicit implementation decisions, not guesses about the original database.

## 1) PLATFORM OVERVIEW

### Evidence and architecture

The inspected application is `/Applications/Grok Bot.app`, version **0.79.3**, bundle identifier `com.anysphere.sand`. Its package describes an Electron desktop agent named `sand`, built November 6, 2026. The ASAR archive contains **922 files**. The package includes React, StyleX, TipTap, TanStack Query, Connect RPC, Protocol Buffers, local execution services, browser runtime packages, and native Mac helpers.

Source records are in:

- `evidence/source-index.json`: archive SHA-256, paths and sizes.
- `evidence/grokbot-package.json`: observed package and dependency manifest.
- `evidence/original-rpc-inventory.json`: **464 GrokBotService methods** and **55 SandBoxService methods**, including client names, original method names, stream kinds and compiled input/output symbols.
- `evidence/original-message-descriptors.json`: **1,239 message descriptors**, field numbers, scalar types, optional/repeated markers and referenced compiled symbols.
- `evidence/original-style-tokens.json`: extracted original tokens.
- `tools/inspect_grokbot.py`: repeatable read-only descriptor/token extraction.

The original `dist/electron-main/main-app.cjs` selects `https://api2.cursor.sh` as a default backend; the preload bundle includes the same host. Computer endpoint checks mention `*.cursorvm.com`. The local settings inspected in `~/.grokbot/settings.json` contain Cursor-hosted computer addresses, local-tool preferences, messaging preferences, MCP configuration and theme state. No account tokens or saved secrets were imported.

Original conceptual flow: desktop renderer → Electron bridge → account-authenticated hosted services → hosted agent/computer → optional local execution daemon and native Mac helper. The client contains hosted storage, transcript sync, permissions, teams, commerce, messaging, connector and voice surfaces.

FLOYDBOT flow: iPhone or desktop browser → Tailscale HTTPS forwarding (or localhost) → Python server on the Mac Mini → selected model API or selected coding process → local files and tools → SQLite history → browser updates. The app does not call the original backend. A remote model still incurs its own provider costs; local app execution does not make remote inference local or free.

### Delivery stages

1. **Proof of concept:** real provider request, real tool call, actual file creation, read-back, persistent transcript. Preserve the exact run and file result before claiming the stage is reached.
2. **MVP:** usable desktop/phone interface; provider setup; selectable coding platform; conversations; custom bots and reference material; local file tools; scheduled tasks; direct file browser/editor/upload/download; persistent service and private mesh access; tested persistence and failure reporting.
3. **Full-platform expansion:** the hosted/enterprise capabilities in the catalog remain explicitly mapped. They are not implied by an MVP label. Integrating them requires implementing their real service behavior rather than presenting decorative buttons.

## 2) FEATURE CATALOG

| Capability | Original evidence | FLOYDBOT MVP | Full-platform equivalent |
|---|---|---|---|
| Personal assistants | Create/Update/ListGrokBotAgent; bot-manage/configure chunks | Named bots with instructions and knowledge | Avatars, duplication, templates and versioned bot definitions |
| Chat and transcripts | SendGrokBotUserMessage; Commit/List/Watch/SearchGrokBotTranscripts | Persistent chats, streaming output, search by title, archive/restore, Markdown export | Full-text search, forks, rollback and reactions |
| Local actions | local-exec-daemon/main.cjs; user-computer request methods | List/read/write files, shell execution, HTTP GET | Native screen interaction and connected device operations |
| Coding | Cursor/agent dependency families and hosted computer transport | Built-in provider agent, Codex, Claude Code or custom executable with editable arguments | Additional tested presets; coding-session resume and structured diffs |
| Provider choice | Original default backend observed; no portable-key claim inferred | OpenAI-compatible, Anthropic and Ollama formats; custom address, model, key or environment variable | Additional protocol adapters where a provider lacks these formats |
| File library and attachments | multipart attachment APIs, bot-store-files-library, PDF/XLSX packages | Text chat attachments; file browser; text editor; arbitrary binary upload/download | PDF/office parsing, attachment indexing and rendered document previews |
| Knowledge and memory | bot-manage-knowledge; ListGrokBotUserBotMemories; skills APIs | User-written instructions/reference text per bot | Searchable knowledge index, versioned skills and owner-editable memories |
| Automations | ListGrokBotAgentAutomations/Routines; automation-detail-panel | One-time or interval tasks, pause/enable, durable result chats | Calendar/cron schedules, event/webhook triggers, delivery deduplication |
| Connectors and MCP | Get/SetGrokBotUserMcpSettings; agent custom MCP and plugin methods | Custom coding command and shell tools can invoke installed programs; no native MCP manager claimed | MCP stdio/HTTP sessions, discovery, tool schemas, credentials and per-bot connections |
| Browser/computer control | Playwright runtime, computer-screen-preview, native CUGrokBotService | HTTP page retrieval; installed tools accessible through command execution | Live desktop preview, browser sessions, click/type/screenshot tools |
| Email/messages | inbox, message-thread, phone-link APIs; Mac messages worker | No outbound communication connector shipped | Owner-selected mail/SMS/iMessage accounts, inbox UI and actual delivery receipts |
| Voice/meetings | voice-call methods, meeting records, voice memo components | No voice or meeting integration shipped | Provider-selected speech input/output, meeting transcripts and recording storage |
| Teams/shared bots | access principals, invites, Slack/Teams install APIs | Personal instance shared through owner's mesh; no tenant accounts | Explicit membership/roles, sharing, audit history and separate data ownership |
| Marketplace/templates | public listings, templates, internal creator APIs | No commercial marketplace | Import/export local bot bundles, optional registry and version history |
| Commerce/vault | shopping, cart, virtual cards, passkeys, 1Password and payment methods | API secrets stored in macOS Keychain; no payments | Owner-requested commerce integrations with their actual upstream contracts |
| Account/billing/admin | account migration, email limits, box hibernation, prepaid packages | No FLOYDBOT account, platform billing, hosted boxes or commercial admin plane | Not needed for this personal deployment; document separately if scope later changes |

This catalog preserves distinctions: a method name proves a client contract exists, not that its service was exercised or that all fields are known. Full method coverage is in the inventory rather than a hand-selected list.

## 3) DOMAIN MODEL & DATA SCHEMA

### Recovered original contracts

Examples from `dist/electron-main/proto.cjs` are retained verbatim as structured descriptors in the evidence file:

- `CreateGrokBotAgentRequest`: legacy_agent_id, name, description, title, avatar_shape, avatar_color, optional avatar_data_url, agent_id, harness, optional kickstart_requested/introduction_suppressed/purpose/origin/language, create_intent, create_caller, optional created_automatically/visibility/team_id/bot_builder_requested.
- `SendGrokBotUserMessageRequest`: agent_id, message_id, text, sent_at_ms, optional rich_text/reply_to_id/reply_quote, is_fork, attachment_paths/names, optional traceparent/timing values, source, optional mcp_config_json, session_id, optional machine_id/task_id/language, initiator, send_source, optional form-rendering capability and repeated rendered_card_kinds.
- `GrokBotAgentAutomation`: automation_id, record_json, viewer_permissions. The opaque record JSON means the actual scheduling schema is not inferred from the wrapper.
- `GrokBotAgentDefinitionIdentity`: id, agent_id, legacy_agent_id, auth_id, user_id, name, description, title, role, avatar fields, harness, kind, visibility, optional team_id, created/updated/deleted timestamps, Slack reference.

Descriptor scalar codes use Protocol Buffers conventions (9 string, 8 boolean, 5 int32, 3 int64); `?` is optional, `*` repeated, `#N` refers to the Nth listed compiled symbol. Preserve field numbers when writing an importer. Do not treat minified symbols as stable public type names.

### Implemented local schema

SQLite lives at `~/.floydbot/floydbot.sqlite3`, uses WAL journaling, and has three tables:

```sql
documents(kind TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(kind,id));
messages(id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
events(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, type TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX messages_chat ON messages(chat_id,created);
CREATE INDEX events_run ON events(run_id,seq);
```

All JSON documents carry `id`. UUID hex strings identify local entities; timestamps are Unix seconds, shown in the viewing device's timezone.

| Document kind | Fields and semantics |
|---|---|
| settings / main | provider_id, coding object, workspace absolute path, theme dark/light. Empty coding object means owner has not selected a platform. |
| providers | id, name, kind=openai/anthropic/ollama, base_url, model, key_env, has_key, timeout, max_tokens. The actual key is absent. |
| bots | id, name, instructions, knowledge, color. `floyd` is the initial personal assistant. |
| chats | id, title, bot_id, provider_id override or empty, workspace override or empty, archived, created, updated. |
| runs | id, chat_id, mode=chat/code, status=running/complete/error/cancelled/interrupted, started, finished, provider, model, coding, workspace, usage, optional error. |
| schedules | id, name, prompt, bot_id, workspace, provider_id, mode, enabled, next_run, interval_minutes, optional last_run_id/last_error. Zero interval means once. |

Messages contain role, content, optional OpenAI-shaped tool_calls, tool_call_id/name, attachments `{name,text}`, run_id and partial flag. The local history retains tool outputs. Events contain delta `{text}`, tool_start `{name,arguments}`, tool_result `{name,result}`, error `{message}`, and done `{run}`. Consumers advance by monotonically increasing `seq`.

Future schema extensions are separate documents: connections `{id,transport,command,args,url,key_ref}`, skills `{id,bot_id,name,body,version}`, files `{id,path,mime,hash,bot_id}`, memories `{id,bot_id,text,source,updated}`, templates `{id,name,version,bot_snapshot}`, meetings `{id,connection_id,started,transcript_path}`, and messages delivered externally `{id,connection_id,recipient,body,status,upstream_id}`. These are proposed replacement records, not recovered backend tables. Do not expose extension UI until its persistence and operations exist.

## 4) API SURFACE & CONTRACTS

### Original API

The bundled client uses named Connect RPC/Protocol Buffer methods. `original-rpc-inventory.json` is the complete observed inventory, with each method's unary/streaming kind and input/output symbols. `original-message-descriptors.json` supplies the named fields recoverable from the client. The private server implementation, database constraints and server-only validation are unavailable in this bundle. FLOYDBOT uses its own contracts rather than forwarding original account credentials or pretending to implement the vendor's remote API.

### FLOYDBOT HTTP API

JSON responses use 200 for successful operations, 400 with `{error:string}` for invalid inputs/runtime configuration, and 404 for missing paths/chats. Application errors remain visible in Activity and the relevant conversation. The initial browser document loads without a sign-in screen.

| Method/path | Input | Response |
|---|---|---|
| GET /api/state | none | settings, providers (no keys), bots, chats, schedules, last 100 runs, coding_platforms |
| POST /api/settings | changed provider_id/workspace/theme/coding fields | persisted settings |
| POST /api/providers | provider fields; optional api_key; optional id for update | provider without key; has_key indicates saved secret |
| POST /api/models | saved provider id, or unsaved connection fields | models array `{id,remote?}` |
| POST /api/bots | id?, name, instructions, knowledge, color | saved bot |
| POST /api/chats | title?, bot_id?, workspace?, provider_id? | new chat |
| GET /api/chats/:id | none | chat, ordered messages, associated runs |
| POST /api/chat-update | id and title/archived/provider_id/workspace/bot_id changes | saved chat |
| POST /api/run | chat_id, prompt, mode, optional attachments | running record; execution continues on the Mac |
| GET /api/events/:run?after=N | last observed sequence | events and latest run record |
| POST /api/stop | id of run | stopping id; model/process cancellation requested |
| POST /api/schedules | id?, name, prompt, next_run, interval_minutes, enabled, optional bot/workspace/provider/mode | saved schedule |
| GET /api/files?path=... | absolute or home-relative directory | canonical path, parent, entries and mounted drive shortcuts |
| GET /api/file?path=... | UTF-8 text file | path, content, bytes |
| GET /api/file-download?path=... | any readable file | attachment bytes and filename |
| POST /api/file-save | path, content | written canonical path, bytes, optional backup path |
| POST /api/file-upload | path, base64 | written path, bytes, optional backup path |
| POST /api/folder | path | created canonical path |

Provider adapters: OpenAI-compatible uses `/chat/completions` with streamed `data:` events and `/models`; Anthropic uses `/messages`, `x-api-key`, version header, text/tool event conversion and `/models`; Ollama uses `/api/chat` newline-delimited JSON and `/api/tags`. Calls never require one specific vendor hostname. OpenAI Responses-only or unrelated proprietary protocols need an adapter; an arbitrary key does not make an unrelated wire protocol compatible.

Coding runner interface: `{id,label,command,args}`. Each argument is a separate string; `{prompt}` substitution does not invoke a shell. Codex preset uses `exec --json --skip-git-repo-check`; Claude preset uses `--print --output-format stream-json --verbose`. The installed programs' help output was checked. Their own configuration/authentication remains theirs. No added flags disable their permissions. The owner may edit command arguments. The built-in option uses the selected provider and FLOYDBOT tools.

## 5) CSS / STYLING SYSTEM BLUEPRINT

Observed GROKBOT styling uses layered CSS (`reset`, AnySphere tokens/SCSS/StyleX, glass layers, overrides), tokenized sans/mono fonts, SF Pro references, mix-based fills, dark/light palettes, semantic accent/danger/success colors, and dense rounded controls. The shipped CSS is approximately 800 KB. Extracted tokens preserve the observed values; examples include accent `#599ce7`, brand `#f54e00`, danger `#e34671`, and durations from 50 ms to one second. These are source observations, not a claim that every token appears on a particular screen.

FLOYDBOT uses a smaller independent stylesheet with these implemented tokens:

| Token | Dark value | Use |
|---|---|---|
| bg | #171918 | Main work area |
| panel | #1e211f | Cards and settings |
| rail | #121513 | Sidebar |
| line | #303630 | Dividers and borders |
| text | #e7eae4 | Primary text |
| muted | #939d92 | Secondary descriptions |
| accent | #c4eb86 | Brand, send action, success emphasis |
| radius | 12 px | Cards and panels |

Use system sans-serif for controls and content, Georgia for the home headline, and monospace for code/files. Desktop: 264 px sidebar, 77 px header, message width up to 800 px, composer up to 872 px. At ≤1,000 px, home suggestion cards stack. At ≤700 px, the sidebar becomes a toggleable overlay, header shrinks to 61 px, file-editor/input text uses 16 px to support phone editing. Respect reduced-motion preference. Avoid fixed content widths, and wrap long filenames and provider labels. Light mode is an actual alternate token palette.

Acceptance sizes are 1440×900 and 390×844. Check overflow, keyboard focus, scrollable code, open/close sidebar, settings forms, file saving, downloads, and long paths. Screenshots document the actual result rather than substituting a design mockup.

## 6) UI / SCREEN INVENTORY

| Screen | Visible content and actions | Empty/loading/error behavior |
|---|---|---|
| Home/conversation | Bot selector, workspace, recent chat list/search, starter requests, message composer, file attachment, chat/code mode, stop, export, archive | Home suggestions when empty; working indicator during run; inline error and saved partial output on failure |
| Settings | Provider cards, add/edit provider, find/select models, default provider, coding platform/command/arguments, workspace, dark/light | No coding default selected automatically; actual missing executable/provider errors explained in place |
| My bots | Bot name/instructions/knowledge, create/edit, start conversation | Initial Floyd bot always available; form requires a name |
| Scheduled tasks | Next run, recurrence, prompt, pause/enable/edit, last error | Clear note that Mac service must be running; one-shot becomes finished |
| Activity | Recent runs, completions, reported tokens, duration, provider/program, chat link | No fabricated prices or token counts; external coding process exit appears independently |
| Files & drives | Mounted volumes, directory path, parent navigation, files/sizes, new file/folder, upload, workspace selection, download | Real OS errors shown; no application-imposed workspace allowlist |
| File editor | Full target path, editable text, save, download, saved-byte/path result | Existing file gets timestamped backup; binary files can be uploaded/downloaded even if not text-editable |
| Bot/provider/task dialogs | Labelled fields, Save/Cancel, persistence | Failures leave form open and show error; background task continues without phone page remaining open |

Original additional surfaces are identified by bundle names: bot sharing/invites, team setup/vault/service accounts, cloud desktop, connector cards, marketplace, file previews, voice memos, shopping/cart/try-on, virtual cards, automations, meetings, and usage/top-up. They belong to the expansion catalog and are not fabricated in the MVP.

## 7) WORKFLOWS, AUTOMATIONS & BACKGROUND JOBS

**Chat:** save user message → snapshot provider/workspace/coding choice → start run on Mac → stream text and assemble tool arguments → execute requested tools → append tool messages → request next assistant turn → persist result/status/usage. Different chats can execute independently; one chat's message sequence has one active run at a time. A reconnect reloads saved history and events. Phone disconnection does not kill the server task.

**Coding:** select the coding program in Settings → switch composer to Coding platform → run program in workspace with bot instructions and conversation context → show output → record exit or error. The custom command test actually creates a local file. That establishes the command selection path; it is not evidence of an authenticated Codex or Claude model session.

**Files:** choose mounted drive or type path → list actual directory → open UTF-8 file or create path → edit and save → write actual Mac file and preserve prior bytes → download to browser. Upload creates the file on the Mac, not on the web server of a third party. Absolute paths can reach any location the running Mac account can access.

**Schedules:** persist an enabled job with absolute next-run timestamp → poll once per second → claim by updating next_run/enabled before dispatch → create result chat → execute using selected defaults/overrides → record last run or dispatch error. Intervals are minutes measured from dispatch, not calendar cron. Overdue jobs run once after restart, rather than replaying every missed interval. A crash after claiming but before dispatch is not exactly-once delivery; a future durable job queue can close that window.

**Restart:** mark previously running records interrupted; preserve all completed/partial messages. Launch agent restarts the service. API edits and chat history live outside the repository. The app does not silently retry an external mutation after an uncertain result.

**Expansion workflows:** for MCP, keep connection process/session, discover tools, translate names/schemas, execute and persist tool results; for mail/messaging, retain upstream delivery IDs; for template imports, create new bot IDs and version references; for meetings, persist recording and transcript references; for multi-device sync, this MVP already uses one Mac database serving all clients, avoiding divergent phone storage.

## 8) SECURITY, PERMISSIONS & MULTI-TENANCY MODEL

The owner explicitly rejected unilateral gates, approval walls, artificial spending limits, and tool restrictions. Do not add them. A proposed browser-origin check was discussed and left out. There is no FLOYDBOT sign-in screen, tool approval queue, paid tier, workspace-only path restriction, or cloud account gate. Existing OS, Tailscale and selected coding-program permissions still apply; the application cannot turn a read-only system volume into a writable disk.

The deployed service listens on Mac loopback; Tailscale Serve provides its private HTTPS address. No public Funnel endpoint was added. Existing unrelated Serve/Funnel mappings are preserved. The mesh's existing access rules govern which connected devices can reach it; this is not a separate tenant system. All clients share the owner's instance and files.

Keys entered through setup go to macOS Keychain under service `FLOYDBOT`, account equal to provider ID. An optional environment variable takes precedence. Secrets are not stored in SQLite, localStorage, app exports, UI state responses or Git. Provider errors redact the active key. Credentials are not forwarded through provider redirects; an endpoint redirect is reported so the address can be corrected. This is transport behavior, not an added command-approval policy.

Assistant output is rendered as escaped text/code; uploaded documents are treated as reference data. File edits retain a prior-content backup. The browser uses only local assets. These do not require the owner to approve each action. Adding any future restriction requires the owner's specific approval.

## 9) INFRASTRUCTURE & CONFIGURATION NOTES

Repository: `/Volumes/Storage/FLOYDBOT`. Runtime: Python standard library, no Python package installation or frontend build needed. UI: static HTML/CSS/JavaScript. Development checks use Playwright and the installed Google Chrome. Python 3.9+ is required; the persistent deployment uses `/opt/homebrew/bin/python3`.

Default local address: `http://127.0.0.1:8795/`. Private mesh address: `https://mac-mini.tail58d565.ts.net:8446/`. Data: `~/.floydbot/`. User-selected workspace: initially `/Volumes/Storage/FLOYDBOT/workspace`, freely editable. Source and runtime data remain separate.

Run directly with `python3 -m floydbot.server`. Optional `--port` and `--data-dir` or `FLOYDBOT_DATA` control deployment. `tools/install_service.py` installs a user launch agent, with log paths under `~/.floydbot`; it does not rewrite an existing agent without inspection. The persistent Tailscale mapping uses a dedicated unused HTTPS port rather than replacing another application.

The verified model is `deepseek-v4.1-flash:cloud` through the existing Ollama service at port 11434. It is a **cloud model**, not downloaded local inference. The owner authorized its use for the live check. The coding default is left unselected for setup. No existing GROKBOT login, account token, daemon credential or cookie is reused.

Preserve backups and unrelated files. A browser tab, successful HTTP status or compile check alone does not prove useful work. Evidence must include real model output, actual tool-created files, saved/reloaded history, direct browser interactions, and remote network access. Physical-iPhone testing must be distinguished from a 390×844 browser with touch input.

## 10) READY-TO-USE RECREATION PROMPT FOR AN AUTOMATED BUILDER

> Build and maintain FLOYDBOT as a personal Mac-hosted assistant, using this entire blueprint and its evidence files. The owner uses an iPhone on the existing Tailscale mesh to control the Mac Mini and any connected external drives. Do not turn it into a hosted commercial service or require Cursor.
>
> First reproduce the proof of concept: connect an owner-authorized real provider, accept a human request, have the model call a real file-write tool, read the resulting file back, and save the transcript and file evidence. Then complete the MVP and verify its actual browser workflows before marking it done.
>
> Preserve independent provider and coding-platform selection. Implement OpenAI-compatible, Anthropic and Ollama adapters with streaming text and tool calls, arbitrary compatible API base addresses, model discovery/manual model entry, macOS Keychain credentials, and environment-variable credentials. Do not imply every proprietary API uses the same protocol. Leave the default coding platform for the owner to select. Support the built-in provider agent, Codex, Claude Code, and an editable custom executable/argument list. Use actual child processes and real exit status. Do not add flags to bypass the selected program's own permissions.
>
> Implement the local schema and HTTP contracts in sections 3–4, screens in section 6, workflows in section 7, and responsive style in section 5. Include persistent chats, streaming output, direct file/shell/HTTP tools, custom bots/knowledge, text attachments, scheduled tasks, activity, archive/export, and a mobile file browser/editor with upload/download. Files live on the Mac; the phone is the interface. Support absolute paths and mounted volumes without inventing an app-level folder restriction. Preserve prior file contents when saving over a file.
>
> Do not add approval gates, sign-in screens, tool allowlists, spending limits, or browser-origin restrictions without asking the owner and receiving specific approval. Respect existing OS and Tailscale permissions. Do not add a public internet endpoint. Keep the service reachable through the existing private mesh and persistent after the development terminal closes; preserve every unrelated service mapping.
>
> Use the complete original method inventory and message descriptors to understand the larger GROKBOT platform. Treat unimplemented cloud, team, marketplace, commerce, voice, native computer-control and connector features as explicitly documented future work. Do not label placeholders as integrations or claim full GROKBOT parity for the MVP. If expanding those features, implement the real state, API, background job and human interaction rather than inventing success responses.
>
> Verify 1440×900 desktop and 390×844 mobile layouts, provider setup, a real model/tool loop, reload persistence, coding selection through an actual subprocess, stop behavior, scheduled execution, file creation/editing/upload/download on real external drives, and the Tailscale address from another mesh machine. Save screenshots and exact result files. Distinguish physical-device testing from browser emulation. Keep API keys and runtime data out of Git.
>
> Save and commit the source, blueprint, tests and useful evidence to a private GitHub repository named FloydBot. Verify its privacy and that the pushed commit matches the local commit. Report the usable address, stage reached, real verification results, and material limits plainly.


## Implemented owner-directed additions — 2026-11-07

The owner requested a reusable provider/model library and independent bot assignments. Provider records retain a `models` list and the existing `model` field for migration. Bot records can explicitly contain `provider_id` and `model`, or follow the owner's default. Settings store `provider_id` and `model`. Routing resolves an explicit conversation assignment, then a bot assignment, then the owner default; it never ranks models or selects an alternative after failure. `/api/default-model` records the owner's default. Model discovery is read-only until the owner saves names and never changes routing.

The owner selected Safari for agent work. The built-in Python loop discovers Apple's 17 native tools through `/usr/bin/safaridriver --mcp` and exposes them as `safari_*`. Safari 27.3 is installed and directly exercised on the target Mac. This is browser control, not general native-app control. No Chrome preference or macOS default browser is changed. The native driver writes screenshots to its own temporary location; FLOYDBOT copies them to the requested output path using the Mac account's filesystem access. `/api/browser-status` reports the native connection and tool count.

UI additions: **Models & providers** navigation, provider cards with saved model lists and discovery, explicit default-model buttons, per-bot provider/model selectors, visible current connection labels, and Safari connection status in Settings. These preserve the local file explorer and selectable coding platform. The original GROKBOT UI/UX comparison remains a dated audit; subsequent implemented additions are identified separately.


### Owner-approved browser separation and logins

The owner subsequently selected Apple's separate automation session instead of the ordinary FLOYD Safari profile. Ordinary Safari profiles share password information; the native automation session excludes personal AutoFill data according to Apple's Safari MCP documentation. The integration does not attach to ordinary profiles.

A separate `browser_logins` collection holds only owner-entered metadata: id, name, exact origin, username, enabled, has_password and optional form selectors. Password values are in macOS Keychain under `FLOYDBOT Browser Logins`, never in SQLite or state responses. `/api/browser-logins` is the owner configuration endpoint. New records default disabled. The bot receives only enabled metadata through `safari_saved_logins`; `safari_use_login` verifies the current exact origin before retrieving the selected secret and rechecks it within the fill operation. It fills and submits privately, returning a submission receipt rather than the password. This is not an import or a per-password permission feature inside Apple Passwords.

The native tool catalog is loaded without launching a browser on normal chat turns. Actual browser work opens one connection for that run and reuses it across calls. Cleanup closes the driver's input and waits for Apple's graceful shutdown, which also closes its automation Safari and helpers. Terminating the driver first was observed to leave browser processes behind and has been replaced.


## Owner-requested bot hierarchy implementation

Each bot has its own name, PNG/JPEG avatar, provider/model assignment, instructions, knowledge, orchestrator role, selected parent orchestrator, and exclusive reporting setting. All settings persist in local SQLite. The owner may use a specialist directly or move it between teams; models do not choose providers/models or alter membership. Nested orchestrators form an acyclic hierarchy.

Orchestrators receive `list_team`, `delegate_tasks`, and `read_team_reports`. A delegation batch starts independent child runs before awaiting their reports, retaining each child's explicit provider/model and specialty instructions. The parent gets every success/error/cancellation report and can inspect real artifacts and run checks before the final deliverable. Owner Stop propagates to descendants. Direct work on an exclusive-reporting bot goes to its selected manager's report inbox while the owner retains conversation visibility. Ordinary direct conversations stay independent when exclusive reporting is off. Reporting destinations are fixed at run start; later team edits apply to new work.

Avatar images remain in the local bot records, not the Git repository. The team tree and individual editor work on desktop and phone-sized Safari. Runtime and browser evidence is in `evidence/bot-controls.json`, `bot-hierarchy.json`, `hierarchy-execution.json`, `parallel-orchestration.json`, and `hierarchy-live.json`. Deterministic tests explicitly include a dishonest success report, failed artifact verification, specialist correction, and a subsequent real passing check; live selected-model proof is recorded separately.


## Preview implementation update

The Preview branch now adds the owner-directed visual workspace: office backgrounds, separate opacity/text controls, independently collapsible sidebars, compact custom bot cards and nine optional Drive-sourced personalities. The application retains per-bot owner-selected providers/models and reporting hierarchy.

Per-bot Identity, Soul, User, Tools, Bootstrap, Boot, Heartbeat and Memory files are editable through Profile. Instructions remain in AGENTS.md, skills load on demand, and saved transcript references make earlier work available to fresh check-ins. Owner-enabled recurring work persists in SQLite under a dedicated Preview launchd service.

Model-specific caching adapters preserve stable prefixes and actual provider usage. The owner supplies prices and chooses any cap or unlimited; simultaneous requests share reservations. Missing usage/prices remain unknown. The provider invoice, external applications and tool charges are outside this estimate.

Current evidence: `evidence/preview-gui-review.json`, `evidence/preview-cards-mind-gui.json`, `evidence/preview-live-autonomy.json`, and the harness dossier. The live autonomy check used the existing Ollama cloud model twice across restart. OpenAI/Anthropic cache behavior was exercised against local protocol fixtures; no paid-provider cache-hit or24-hour endurance claim is made. Broader marketplace, messaging, native desktop-control and voice surfaces retain their original scope status.
