# Functional review — Preview

This review exercised FloydBot through one shared Safari tab on the running Mac, using the owner's existing Ollama DeepSeek cloud connection. Source/API checks supplement the human workflows; they do not replace them. The app's main branch and original service were left alone.

## Ordinary tasks exercised

| Task | Observed result |
| --- | --- |
| Read a pantry note and make a shopping list | Installed a public filesystem server from the official MCP Registry through Connected apps, assigned it to Weekend planner, and requested an ordinary shopping list. The bot read the pantry note and wrote the five missing items, grouped by store section. The resulting file was opened in Files & drives. |
| Run an editable routine with the page closed | Created Claire from the optional staff preset, edited HEARTBEAT.md in the UI, enabled a two-minute check-in, and closed this task's app tab. The service created and read back dinner-check-in.md without an open app page. Reopened one replacement tab and paused the routine. |
| Make a printable Word checklist | Installed Anthropic's public docx skill through the app and assigned it only to Claire. Requested a one-page checklist from the dinner notes. The bot read the actual installed SKILL.md, created dinner-checklist.docx, rendered and revised it. Independently opened the document in the Mac's Quick Look and checked the readable one-page output. |
| Manage two helpers | Temporarily made Claire an orchestrator and assigned Weekend planner and Project partner to report only to Claire. Requested a shopping review and a 6 pm cooking timeline together. Their actual runs overlapped by 4.907909 seconds. Both reports went to Claire, which read their files and assembled the plan. |
| Review the actual deliverable | Human review found incorrect pasta timing and a false arithmetic statement in the first handoff. Sent a normal correction request. The bot corrected and read back the saved plan and timeline. The final files use package cooking times and the original shopping quantities. This does not establish that a model's first success claim is reliable. |
| Import an on-disk local model | Used the Mac file picker to import the public 1.2 MB stories260K GGUF into Ollama as floydbot-local-demo. A real 12-token generation worked; the model was then unloaded. No owner's bot or default was switched. This tiny model is a demonstration of import, not a coding recommendation. |
| Choose a coding program | Selected an actual executable through the app's file picker and ran a literal task through Coding platform mode. The program received the task unchanged and completed. Restored the original unselected coding default. Authenticated Codex/Claude account sessions are outside that proof. |

The seven dinner files in `dinner/` are copies of the actual generated artifacts. `acceptance.json` records run identities, times, prompt hashes, output hashes and restored state. `word-checklist-preview.png` and `shopping-list-text.png` preserve rendered review evidence.

## Controls and implementation repaired

- Both Visual and Text views expose the same navigation, settings, per-bot models, hierarchy, prompt files, routines, connections, skills, files and activity. The interface selector remains visible. Appearance and sidebar controls remain owner-adjustable.
- Typography uses a narrower size range, ordinary word wrapping, readable card widths, contained metadata and reading surfaces. Earlier rendered checks covered desktop, mobile-width reflow and enlarged text. Arbitrarily low owner-selected opacity can still reduce contrast; no opacity wall was added.
- Model catalogs import automatically when providers are saved and can be refreshed. Discovery does not choose a provider or model for the owner. Local-service discovery and folder/file selection now feed real model import jobs.
- All six current bots expose thirteen editable Markdown files: three shared files and ten bot files. Runtime records identify their inclusion and hashes. The edited heartbeat text matched both the scheduled task and its persisted chat message. Stable identity/instruction/personality files matched the actual system prompt; startup/bootstrap and durable memory are separate working context.
- Connected apps can browse the official MCP Registry, configure remote services or local packages, import MCP bundles or standard configuration, assign bots, refresh discovery and pause a connection. Standard Agent Skills can be installed from public collections, a GitHub folder or a Mac folder, with supporting files retained, per-bot assignment, update and recoverable removal.
- The official MCP Python SDK negotiates current and older protocols. Tests exercised current 2026-07-28 tools/resources/prompts and real stdio, HTTP and SSE server processes, including shared sessions and process cleanup. The public filesystem publisher used its older 2025-06-18 protocol successfully. Existing Zapier connections remain available through their adapter.
- Remote service sign-in uses SDK discovery, PKCE, state/issuer validation, Keychain storage and refresh. These flows were tested against a controlled service; no new third-party account was authorized during this review. Registry packages still depend on the publisher's service and installed runtime; Cargo, NuGet and Docker packages were not individually run on this Mac.
- Startup downloads scripts in dependency order, retries interrupted downloads, and presents a visible recovery action if opening fails. Preview initialization waits until every supporting script is loaded. The server reads response bodies before sending their headers and uses a larger request queue.

## Verification and remaining limits

The final Python suite passed **60 tests**. Additional JavaScript syntax, Markdown, readability, whitespace, served-file identity and private-remote checks are recorded with the execution evidence. The UI was reloaded after restarting the existing Preview service to exercise the installed result.

The demo routine is paused, the public filesystem connection is paused and unassigned, the temporary hierarchy is restored, and original provider/model assignments and the coding default are retained. The docx skill remains assigned only to the clearly named Claire demo bot. The small imported model stays available without being selected or loaded.

This is a tested Preview repair and functional audit, not a claim that every Grok Bot capability or every registry package is equivalent. There was no 24-hour soak or hands-on physical iPhone test. Browser screenshots are saved files; automatic image/PDF/audio understanding and native Calendar/Mail/Messages integrations are not established by these dinner workflows. Model reasoning still requires checking the actual work. Cache savings remain unknown when a provider does not report cache counters or model prices have not been supplied.
