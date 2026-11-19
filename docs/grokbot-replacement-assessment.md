# Replacing Grok Bot: assessment and refactor program

**Date:** 2026-11-18
**Preview revision:** `da329e9` (branch `Preview`)
**Reference:** installed Grok Bot 0.79.3 (`com.anysphere.sand`, 58 MB `app.asar`)
**Baseline:** 67 Python tests pass (`python -m unittest discover -s tests`)

This assessment reads the Preview source and its tests, and inspects the installed
Grok Bot bundle plus the evidence already captured in `evidence/`. No vendor code
was executed and no hosted Grok Bot service was called. Grok Bot capabilities are
therefore marked as **observed in the bundle**; a component or RPC name proves a
client surface exists, not that its hosted service works.

## Bottom line

Preview is not a smaller Grok Bot. It is a different architecture: a private,
local-first agent server that uses the owner's Mac, files, models, and coding
programs. That architecture is already better than Grok Bot on ownership, model
freedom, cost visibility, local file access, open extensions, and independence
from a credit gate.

It is not yet a replacement for the Grok Bot workflows that depend on:

- native desktop control and screen understanding;
- Mail, Messages, Calendar, Reminders, Contacts, Notes, Spotlight, Shortcuts;
- structured memory, searchable knowledge, and an artifact library;
- tasks, todos, subagents, and durable long-running work;
- image/PDF/audio input and rich output;
- a phone experience with notifications and no lost drafts.

The main risk is adding those surfaces on top of the current runtime without
first fixing the foundation. The current store, run loop, context assembly, and
client state were built for a verified MVP. They will not carry a daily driver:
long chats exceed provider context, a restart loses in-flight work, a hung
command hangs the run, and the browser has no routing, drafts, or durable
streaming.

**Recommendation:** refactor the foundation first (storage, run state, context,
tool registry, client transport). Then re-create the Grok Bot *user outcomes*
locally — not its hosted services. Do not clone the Electron app, marketplace,
commerce, or credit system.

## Capability comparison

| Area | Grok Bot (bundle surface) | Preview today | Verdict |
|---|---|---|---|
| Conversation | Threads, reactions, message actions, search, rollback/start-fresh, inline choice cards/forms, drafts and send approval | Streaming text, archive, Markdown, title search, export | **Large gap.** No threading, cards, drafts, rollback, or transcript search |
| Composer | Attach files, dictation, voice memo, window/region capture, "teach a task" | Text messages and text-file attachments | **Large gap.** No images, PDF, audio, dictation, capture, or teaching |
| Bots | Create/edit/duplicate/delete, avatar shape/color, voice, model, sharing, templates | Name, avatar, instructions, knowledge, model, prompt files, team role, presets | **Partial.** No duplicate/delete, voice, templates, or per-bot generation settings |
| Memory | Memory folders/facts, recall, team promotion, memories list | `MEMORY.md` plus JSONL activity logs; last five conversation paths | **Large gap.** No extraction, retrieval, provenance, review, or dedupe |
| Knowledge | Files + Skills page, user/bot stores, shared files | Free-text knowledge field; skills installed and assigned | **Large gap.** No ingestion, chunking, index, retrieval, or citations |
| Skills/plugins | Revisions, private/publish, variables, per-tool MCP permissions, OAuth grants | Install/toggle/assign, MCP registry, MCP OAuth, Zapier | **Partial.** No revisions/diff, per-tool controls, or plugin governance |
| Tasks/subagents | Tasks/todos with pinned/unread state, subagents, sessions, async work | Owner-assigned team delegation with parallel child runs and reports | **Partial.** No task board, ad-hoc subagents, session resume, or dependencies |
| Automations | Schedules, webhooks, routines, paused-while-away, team routines | One-shot/interval tasks and per-bot heartbeats | **Partial.** No cron/timezone, webhook/event triggers, or missed-run policy |
| Library/artifacts | Per-bot All/Pages/Media library, pins, document/media viewers | Filesystem browser; outputs only findable by browsing | **Large gap.** No run-linked artifacts, previews, or library |
| Media | Images, PDF, XLSX, DOCX, audio/video, OCR, image precaption | Text only; screenshots saved to disk but not sent to the model | **Large gap.** |
| Computer use | `computer_*` tools (click, type, key, scroll, screenshot, app resolution, permissions), screen preview, Spotlight/capture overlays | Safari MCP tools only | **Critical gap.** No native desktop control or screen understanding |
| Native Mac | Mail, Messages, Calendar, Reminders, Contacts, Notes/Obsidian, Spotlight, Shortcuts, clipboard, notifications | Shell and Safari | **Critical gap.** Shell is capability, not product integration |
| Voice/meetings | Voice chat, voice memos, outbound calls, meeting join/transcript/summary | None | **Gap.** Optional for replacement, high-value later |
| Sharing/teams | Hosted accounts, invites, roles, public links, Slack/Teams, marketplace, templates | Local team hierarchy, one owner, Tailscale access | **Intentional divergence.** Add local templates, not multi-tenancy |
| Mobile/notifications | Native mobile app, linked phones, notifications, needs-attention tray, Quick Chat | Responsive web; no PWA, push, badges, or background completion notice | **Large gap.** |
| Settings/security | Permissions, vault, usage/billing, updates | Keychain secrets, origin check, spending caps, local settings | **Different model.** Needs audit/backup/diagnostics, not a billing plane |
| Ownership/cost | Hosted credits; observed "buy credits or switch model" gate | Owner-selected provider/model; no fallback; cache and cost accounting | **Preview advantage.** Protect this |
| Extensibility | Closed connectors plus some MCP | Official MCP registry, Agent Skills, Zapier, Codex/Claude/custom CLI | **Preview advantage.** Protect this |
| Local execution | Optional local execution and a separate hosted bot computer | Runs directly on the owner's Mac and mounted drives | **Preview advantage.** Protect this |

## Refactor programs

Sizes are relative for one experienced developer: **S** under a week, **M** one to
three weeks, **L** three to six weeks. They are not calendar promises.

### P0 — Foundation (must land before parity features)

#### R1. Versioned storage and query layer — M
`floydbot/store.py:20` defines three tables: a JSON `documents` blob table,
`messages`, and `events`. Every `all(kind)` deserializes every row; `/api/state`
returns all chats, 100 full run records, reports, backgrounds, and inline base64
avatars (`floydbot/server.py:129-132`). `context.finish` rewrites the entire
conversation JSON after every run (`floydbot/context.py:186`).

**Refactor:** add `schema_version` and a migration runner; introduce typed tables
for chats, messages/message parts, runs, run steps, tool calls, artifacts,
memories, knowledge documents/chunks, tasks, notifications, drafts, audit log,
and usage aggregates. Add SQLite FTS5 for messages and artifacts. Keep the
existing document API for non-core records during migration, then retire it
per kind. Paginate every list endpoint. Move avatars, backgrounds, attachments,
and artifacts to file storage with URLs/thumbnails. Add retention for events
and usage.

**Done when:** current data migrates with a backup; 10,000 messages and 1,000
chats stay responsive; transcript and artifact search work; `/api/state` is a
small bootstrap payload.

#### R2. Durable run engine and tool platform — L
`floydbot/agent.py:201-240` is a single in-memory loop. Tool definitions are a
fixed module list (`agent.py:14-20`), dispatch is string-prefix branching
(`agent.py:230-235`), calls run sequentially, and there is no step, time, token,
or output limit. `run_command` has no timeout (`agent.py:43-57`); `read_file`
and `fetch_url` read whole bodies; tool output is stored inline in history.
A restart marks runs `interrupted` (`store.py:35-38`) with no resume.

**Refactor:** introduce a persisted run state machine
(`queued/running/waiting_for_tool/waiting_for_owner/complete/error/cancelled/
interrupted`), a step journal, and resumable checkpoints. Add a `ToolRegistry`
with JSON schema, timeout, output cap, concurrency class, availability, and
artifact offload. Add max steps/time/tokens, loop detection, parallel safe
tools, structured tool errors, and a cancellation reason. Add an owner-editable
verification pass that inspects results and records evidence; do not turn it
into an approval gate.

**Done when:** a killed service either resumes or records an honest interruption
with no duplicated side effect; a hung command is terminated; a 10 MB read is
truncated or refused with a clear result; duplicate identical tool calls are
detected; parallel reads run concurrently.

#### R3. Context compiler and multimodal model interface — L
Stable prompts are frozen per chat (`agent.py:86-91`), which is good for cache
identity, but the entire message history and every tool result are resent each
turn. Knowledge is concatenated wholesale (`context.py:126-132`). Messages are
OpenAI-shaped; attachments are flattened to text (`agent.py:196-199`). Providers
have no capability metadata, token counting, or context-window enforcement
(`floydbot/providers.py`).

**Refactor:** build a context compiler with a stable prefix (prompt files, tool
schemas), dynamic working context (current time/timezone, memory, retrieved
knowledge, queued tasks), a rolling summary, recent turns, and artifact
references. Enforce a per-model token budget with compaction. Replace the
message shape with message parts: text, reasoning, tool call/result, image,
file, citation, artifact. Add a model capability registry (tools, vision,
audio, context window, output limit, cache mode, prices) and normalized
streaming events (`text_delta`, `reasoning_delta`, `tool_args_delta`, `usage`,
`error`, `done`).

**Done when:** a 200-turn conversation stays inside the model window with facts
preserved by summary; an image/PDF reaches a vision model; the UI can show
reasoning and tool argument progress; unsupported capabilities produce a clear
configuration error rather than a provider failure.

#### R4. Client architecture, routing, and streaming — M
`web/app.js:42-57` toggles hidden sections; `openChat` never changes the URL
(`app.js:107-123`); there is no `popstate`, hash, or `beforeunload` handling.
Reload loses the open conversation and all drafts. `pollRun` repaints the whole
message every 350 ms (`app.js:135-158`) and finishing a run calls `openChat`,
which forcibly switches the page back to Chat (`app.js:152-154`). The live
region is the entire transcript (`index.html:20`), so screen readers re-read it.
`preview.js` monkey-patches core render functions (`preview.js:8,53-54,83,116,
119,133`), making load order semantic.

**Refactor:** add a small router (`#/chat/:id`, `#/bots/:id`, `#/library`,
`#/settings/...`) with History/hash support and restore-on-load. Persist drafts
and staged attachments per chat. Replace polling with SSE (fallback long-poll);
subscribe per run, survive reconnects, show background/unread state, and never
navigate on completion. Render incrementally, not by replacing the whole DOM.
Add sticky-scroll with jump-to-latest, Markdown/GFM/code/tables/copy, message
actions (retry, edit-and-resend, regenerate, fork, delete), and a dedicated
`aria-live` status node. Consolidate the monkey patches into modules.

**Done when:** reload restores the exact chat and draft; two chats can stream
without starving each other; finishing a run does not change the page; iPhone
keyboard does not clip the composer; screen readers announce only new text.

### P1 — Replacement parity

#### R5. Native Mac and computer-use pack — L
Grok Bot's local daemon exposes `computer_*` tools (apps, resolve, state,
check_permissions, screenshot, click, type, key, scroll, drag, move, set_value,
wait), `mac_read_mail`, `mac_draft_mail`, `mac_send_mail`, `mac_read_notes`,
`mac_write_notes`, `mac_read_obsidian`, `mac_write_obsidian`, reminders,
contacts, calendar, Spotlight, Shortcuts, notifications, and capture overlays.
Preview has only shell and Safari.

**Refactor:** build a permission-aware native capability pack. Start with thin
wrappers (`mdfind`, `pbcopy`/`pbpaste`, `shortcuts run`, `screencapture`,
`osascript` for Mail/Messages/Notes) to reach parity quickly, then a Swift
helper using EventKit, Contacts, PDFKit, Vision, ScreenCaptureKit, Speech, and
Accessibility/CGEvent. Add a **Capabilities & Permissions** page showing OS
permission status, exactly what each capability can do, and buttons that open
System Settings. Log every external action. Provide an emergency-stop hotkey
and visible control indicator for computer use.

**Constraint:** OS permission prompts are unavoidable and are not an app-level
approval wall. Do not add per-action owner approvals without explicit request.

**Done when:** the owner can read/send Mail, read/send iMessage, create a
reminder/event, find a contact, open/write a note, run a Shortcut, use the
clipboard, take a screenshot, and drive a test app by click/type/screenshot —
with each action visible in Activity and stoppable.

#### R6. Media pipeline and artifact library — M
Attachments are text-only (`web/app.js:317`); binary files are opened with
`read_text()` (`server.py:162-164`); screenshots are saved but never sent to
the model. There is no artifact registry, preview, or run-to-output link.

**Refactor:** binary upload/download with streaming, limits, progress, and
cancel. Add extraction adapters for PDF, DOCX, XLSX, images (Vision OCR), and
audio (local transcription). Store an `artifacts` record for every file a run
writes, screenshot it produces, or attachment it receives, with MIME, hash,
run/chat/bot ids, and thumbnail. Add a per-bot Library with All/Pages/Media,
preview, download, reveal-in-Files, and chat artifact cards. Hide backup files
from normal listings; expose them as version history.

**Done when:** an iPhone user can attach an image/PDF and see it used; a
generated file appears in the Library and in-chat; previews and downloads work;
backup clutter is gone.

#### R7. Memory and knowledge — M/L
`MEMORY.md` is free text; activity is append-only JSONL; fresh runs see the last
five conversation *paths*, not searchable recall. Knowledge is a single string.

**Refactor:** structured memories with scope (bot/team/global), source
(run/chat/file), confidence, status (proposed/accepted/rejected), timestamps,
and FTS (optionally local embeddings via Ollama or a provider). Let the model
propose memories through a tool; let the owner review, edit, delete, and promote
to a team. Deduplicate and flag conflicts. Ingest knowledge from files, folders,
and URLs; chunk, index, cite, and version. Retrieve only relevant snippets into
the context compiler.

**Done when:** a later conversation recalls a specific earlier fact with
provenance; the owner can correct it; answers cite the knowledge source; stale
or rejected memories are not presented as fact.

#### R8. Tasks, subagents, and durable orchestration — M
`orchestration.py:54-79` launches children and busy-waits; reports are
ephemeral; there is no task board, dependency model, ad-hoc subagent, session
resume, or workspace isolation. All children share one workspace.

**Refactor:** persist tasks (assignee, status, dependencies, budget, artifacts,
reports). Add a task board and per-task detail. Add `spawn_subagent` for
ad-hoc work with isolated context and a report. Replace the busy-wait with
events/conditions. Add optional git worktrees or APFS clones for coding tasks,
a verification record, retries with explicit policy, and completion
notifications. Keep the owner's model and team assignments immutable to bots.

**Done when:** a multi-hour task survives restart; an orchestrator can inspect,
reassign, and verify work; subagent reports link to artifacts; parallel workers
do not corrupt each other's files.

#### R9. Mobile/PWA and notifications — M
`web/index.html:2` has no manifest, service worker, safe-area, or install
metadata. The provider CTA is hidden below 1100 px (`interface.css:84-86`);
`body{height:100dvh}` (`style.css:2`) has no visual-viewport handling; touch
targets are below 44 px. There is no background completion signal.

**Refactor:** add a manifest, icons, `viewport-fit=cover`, safe-area padding,
visualViewport keyboard handling, standalone display, share target, and a
service worker for the app shell and static-cache policy. Add an in-app
notification center with unread badges, macOS notifications, and optional
iMessage/email completion alerts (using the native pack, not a vendor push
service). Restore the connection CTA on phone. Raise touch targets to 44 px.

**Done when:** Add to Home Screen yields a standalone app; the keyboard never
covers the composer at 390×844; a completed background run produces a
notification and unread badge; static assets are cached.

#### R10. Security, recoverability, and operations — M
Origin checks and Keychain storage are good. But uploads are base64 JSON with no
size limit (`server.py:240-248`), tool output is not redacted, there is no audit
log, backup/restore, migration path, log rotation, or per-install API credential.
The MCP stdio launch finding remains open.

**Refactor:** stream uploads with size caps; redact known secret values from
stored events/transcripts; add an audit log for commands, file writes/deletes,
mail/messages, MCP/Zapier actions, and setting changes. Add full-instance
backup/export/restore and a pre-migration backup. Rotate logs and expose a
diagnostics/health page. Add plugin provenance (publisher, version, checksum,
install log). If the owner approves, add a per-install API token injected into
the page (not a user login) to close the local-user/cross-site gap.

**Done when:** a restore reproduces chats, bots, settings, and memories; no
provider/MCP/login secret appears in the database or logs; every external side
effect is auditable; origin tests still pass.

#### R11. Coding platform adapter — M
`coding.py:32-70` flattens the conversation into one prompt, parses stdout
line-by-line, and captures no session id, diff, or artifact.

**Refactor:** define a coding adapter interface (`prepare`, `run`, `events`,
`cancel`, `resume`, `artifacts`). Keep Codex/Claude/custom presets. Normalize
structured events, capture the diff and changed files, link them as artifacts,
and optionally run in a worktree. Keep each program's own auth and permissions
unchanged.

**Done when:** a coding run shows structured progress and a reviewable diff; a
supported session can resume; cancel leaves no orphan; a custom command still
receives its prompt literally.

### P2 — Improvements that beat Grok Bot

- **Voice:** local STT (Apple Speech or whisper.cpp) and TTS; dictation in the
  composer; optional voice conversation mode. Do not route audio through a
  vendor service.
- **Meetings:** local recording, transcription, summary, and action-item
  extraction; no bot joining external calls in v1.
- **Teach/workflows:** record an owner demonstration into a repeatable workflow
  with explicit inputs/outputs and a reviewable step list.
- **Templates and bot bundles:** export/import a bot plus prompt files, skills,
  avatar, and settings; local starter gallery; no marketplace.
- **Cost and cache intelligence:** per-chat/bot/task cost, cache-hit and
  savings, budget forecast, export; the owner's provider invoice remains the
  source of truth.
- **Context/prompt inspector:** exact system prompt, tool schemas, token
  counts, cache prefix, retrieved memories, and a diff against the last run.
- **Observability:** structured logs, per-tool latency, provider errors, run
  traces, local diagnostics; no third-party telemetry.
- **Portability:** one-click export of all chats, bots, artifacts, memories, and
  settings as a human-readable archive; restore into a fresh data directory.

## Quick wins (small, high leverage)

1. Add current date, time, and timezone to working context.
2. Add run step/time/token limits; add command timeout and output caps.
3. Add hash routing and restore the last chat on load.
4. Persist per-chat drafts and attachments; clear them on New conversation.
5. Stop run completion from changing the page; add unread badges.
6. Move to SSE (or long-poll) and handle `error`, `usage`, and `done` events.
7. Open binaries as preview/download instead of `read_text()`.
8. Move backups into a version history and hide them from folder listings.
9. Resize avatars and serve thumbnails from their own endpoint.
10. Restore the connection CTA on phone; add safe-area and visualViewport.
11. Add a manifest and service worker (installable PWA).
12. Add an `ask_owner` tool with persisted choice cards/forms.
13. Add thin native tools: `mdfind`, `pbcopy/pbpaste`, `shortcuts`,
    `screencapture`, `osascript` (Mail/Messages/Notes).
14. Add `remember`/`recall` over FTS5.
15. Add `create_schedule`, `list_tasks`, and `notify` tools.
16. Add full-text message search.
17. Lock bot/model per conversation, or fork on switch; do not silently rewrite
    a chat's bot mid-history (`web/app.js:318`).
18. Add per-tool enable/disable for large MCP catalogs.

## Phased plan

| Phase | Scope | Exit criterion |
|---|---|---|
| A. Foundation | R1-R4 + quick wins 1-9, 16-17 | Reliable daily chat on Mac and phone; no lost drafts; long chats work; restart is honest; search works |
| B. Local agent | R5-R7, R9 | Mail/Messages/Calendar/Reminders/computer-use work; memory/knowledge recall with citations; artifacts/library; installable PWA with notifications |
| C. Agent work | R8, R10, R11 | Durable tasks/subagents; coding diffs/sessions; audit/backup/restore |
| D. Differentiate | P2 items | Voice, teach, templates, cost intelligence, prompt inspector, portability |

Phase B can begin in parallel with A only after R1 and R2 land. Do not build
native tools on the current in-memory run loop.

## Explicit non-goals

Do not rebuild the hosted platform: multi-tenant accounts, marketplace,
commerce/travel/virtual cards, payments, Slack/Teams installations, public share
links, cloud computer sandboxes, phone numbers/telephony, credit billing, or
37-language localization. Add local bot templates and optional sharing through
the owner's mesh instead.

Do not add a login, approval wall, or automatic model fallback. The owner's
explicit constraint is that models, tools, and files remain under their control.
Computer-use and native-tool OS permissions are the operating system's grants,
not an application gate.

## Verification to add

- 200-turn conversation remains inside the model window with summary recall.
- Restart mid-run resumes or records interruption without duplicate effects.
- Hung command and oversized read/fetch terminate with clear results.
- Two clients stream two runs independently; reload restores chat and draft.
- Binary upload/download round-trip; image/PDF reaches the model.
- Native permission-denied paths produce actionable errors.
- Memory recall has provenance; rejected memory is not used.
- Computer-use action log, emergency stop, and permission status.
- PWA install, keyboard, safe area, and notification delivery.
- Migration from the current schema with a pre-migration backup.
- Origin-check regression suite remains green.

## Implementation status — 2026-11-18

The P0 foundation and P1 replacement-parity items in this document are implemented on the Preview branch:

- **Storage:** schema version 6 with migrations, typed runs/steps/message-parts/artifacts/memories/knowledge/tasks/notifications/drafts/versions/media, FTS5, pagination, file-backed avatars and media, retention, and pre-migration backups.
- **Runtime:** durable run states with resume and synthetic uncertain-tool results, step/time/token limits, cross-turn loop detection, parallel-safe tools, per-tool timeouts and caps, artifact offload, and structured tool results. Orchestration waits on store events instead of busy-looping.
- **Context/models:** bounded context compiler with stable cached prefix, rolling summaries, memory/knowledge retrieval, artifact references, image/file parts, capability metadata, and reasoning/tool argument stream events.
- **Client:** hash routes/deep links, persisted drafts, SSE with polling fallback, background/unread state, sticky scroll, retry/edit/fork, dedicated live region, full-text search, PWA manifest/service worker, safe-area/keyboard handling, notification center, Library, Tasks, and Memory & knowledge review.
- **Native/media:** compiled Swift helper (Accessibility/CGEvent, EventKit, Contacts, Vision OCR, PDFKit, ScreenCaptureKit and Apple Speech) plus Mail/Messages/Notes/Shortcuts/clipboard/Spotlight/screenshot/speech wrappers; media extraction, transcription, thumbnails and artifact library; Capabilities page, audit log, stop switch and visible computer state.
- **Hardening:** streamed uploads with caps, exact-value secret scrubbing, audit records, instance backup/restore, version history, log rotation, diagnostics, and plugin provenance.

The per-install API token remains intentionally unimplemented because it restricts local API access and the owner has not approved that restriction. A restart of the Preview service is required to load the new runtime.
