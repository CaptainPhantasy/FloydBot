# FloydBot

A personal assistant that runs on your Mac and can be used from your iPhone over Tailscale. Bring your own model connection and choose your coding platform. Chats and files stay under your control; requests to a cloud model still go to that model's provider.

The MVP includes streamed conversations, local file and command tools, a provider/model library, per-bot model assignments, native Safari browser tools, selectable coding programs, custom bots with PNG/JPEG avatars and specialist instructions, parallel orchestrator teams, scheduled tasks, activity history, and a mobile file browser/editor with upload and download.

## Open it

On the configured Mac: **http://127.0.0.1:8795/**

On a device connected to the existing Tailscale network: **https://mac-mini.tail58d565.ts.net:8446/**

The Mac must be running and its drives mounted. The installed user service starts at login. The current model connection uses the owner's existing Ollama service and its DeepSeek **cloud** model. Choose your coding platform in **Settings & connections**; no coding default is forced.

## Run from source

Requires Python 3.9 or newer. There are no Python dependencies or frontend build steps.

```sh
python3 -m floydbot.server
```

Optional: `--port 8795 --data-dir /your/data/folder`. The default data directory is `~/.floydbot`; source control does not contain chats or credentials. On this Mac, `Start FLOYDBOT.command` opens the app. `tools/install_service.py` installs a persistent macOS user service if one does not already exist.

## Set it up

1. Open **Models & providers** and add an OpenAI-compatible, Anthropic-compatible or Ollama connection. Supply its API address and key, then enter model names or use **Discover models**. Save any number of models per provider. API keys are stored in macOS Keychain; an environment-variable name can be used instead. Click **Use as default** on the model you want as your default.
2. Choose a coding platform: built-in agent, Codex, Claude Code or a custom command. External coding programs use their own installed settings and account. Their arguments are editable.
3. Set a working directory. **Files & drives** can browse other directories and mounted drives as well.
4. In **My bots**, choose each bot’s provider and model, or explicitly use your default. Start a conversation, or use **Coding platform** mode to run your selected program. External coding programs retain their own provider configuration.

The built-in bot runtime uses exactly the assigned provider and model. Discovery, adding providers, and changing the default do not alter an explicitly assigned bot. Connection failures appear as errors; there is no model ranking or automatic provider/model fallback.

File and command tools execute directly. There is no additional FLOYDBOT approval wall, account login or folder allowlist. Access follows the existing mesh and Mac account permissions. Saving an existing file preserves a timestamped copy of its old contents. The phone can upload files to the Mac and download files from it.

## Build your bot teams

Open **My bots → Edit bot** to set a name, upload a PNG or JPEG avatar, choose its provider and model, and write its specialty instructions. Those choices belong to you; the bots cannot reassign models or change the team structure through their tools.

Turn on **Make this bot an orchestrator** for any bot that should manage work. That bot then appears in the **Reports to** dropdown of other bot editors. Assign specialists there; an orchestrator can also report to a higher orchestrator. The team view nests bots beneath their selected manager. Removing an orchestrator role makes its assigned specialists independent, as explained in the editor.

**Report only to the selected orchestrator** sends every completed, failed, or stopped work report to that manager, including tasks you give the specialist directly. You can still talk to the specialist and inspect its conversation. With the setting off, direct conversations stay independent; work delegated by its manager reports back to the manager. Choose **Independent · no orchestrator** to remove a bot from a team at any time.

Talk to an orchestrator to request a deliverable. It can list its specialists and assign multiple tasks together; those tasks run in parallel using each specialist's own model and instructions. The orchestrator receives their reports and has file, command, and browser tools to inspect the actual work, run checks, and send corrections back before its final handoff. Reports are visible in **My bots → Work reports**, with links to inspect each conversation. **Stop** on an orchestrator also stops its active delegated work.

The software supplies the team routing, parallel execution, report delivery, and verification tools. The quality and completeness of reasoning still depend on the models you select; a report of success is not itself a successful check.

## Safari for agent browsing

The built-in bots use Apple’s native `/usr/bin/safaridriver --mcp` connection and its separate automation session. They do not attach to the owner’s ordinary Safari profiles or use personal AutoFill passwords. This Mac has Safari 27.3 with 17 native tools for tabs, page inspection, interactions, JavaScript, screenshots, console and network inspection. Chrome remains separate. No browser extension or Python/Node browser library is required. **Settings & connections → Check Safari connection** checks the installed driver. Safari’s own remote-automation setting must be enabled; it was already usable on this Mac.

Screenshots are captured in Safari’s temporary directory and copied by FLOYDBOT to the requested Mac or external-drive location. Browser screenshots are saved files; this version does not automatically send images to the model. Browser control is separate from native Mac app automation. A connection starts only when a browser tool is used; it is reused throughout that run and shut down gracefully afterward so its automation app and helpers do not remain running.

## Choose browser logins

Open **Settings & connections → Choose browser logins**. Add a website, username and password, then explicitly turn on **Allow bots to use this login**. New entries start disabled. Only enabled entries are offered to bots, and filling is limited to the exact saved website address. Passwords are stored separately in this Mac's Keychain; the app does not import the personal Safari password collection or return password values in tool results.

Standard username/password forms are supported. Optional field selectors handle different page layouts; additional sign-in steps such as two-factor authentication may still need the owner. Disabling an entry prevents future filling; existing website sessions can remain signed in until closed or signed out. Browser sessions here close when a run ends.

## Project layout

| Path | Purpose |
|---|---|
| `floydbot/` | Server, SQLite storage, provider adapters, local tools and coding runner |
| `web/` | Responsive browser interface |
| `tests/` | Provider/runtime checks and actual browser workflows |
| `tools/` | Source inspection and persistent-service setup |
| `BLUEPRINT.md` | Ten-part source-backed reconstruction plan and builder prompt |
| `evidence/` | Proof-of-concept and MVP records, source inventories and screenshots |

## Verification

```sh
python3 -m unittest discover -s tests -v
python3 tests/safari_workflows.py
python3 tests/test_hierarchy.py
python3 tests/safari_hierarchy.py
```

`python3 tests/safari_logins.py` tests owner-selected logins with disposable credentials and a local form. The Safari acceptance workflow uses isolated app data and local protocol fixtures to create providers, assign distinct bots, run conversations, and verify the failure path. It requires a Mac with Safari’s native MCP support. `tests/safari_live.py` exercises the installed live app with the owner's approved Ollama cloud model and creates a clearly named verification bot/chat and local form result. Earlier Playwright scripts preserve the original MVP/file-workflow tests; they use isolated headless Chrome processes, not the owner's browsing session.

`tests/safari_orchestration_live.py` sends a real task through Safari to an isolated team using the already selected Ollama connection. It checks overlapping specialist runs, independently checked file contents, report routing, and the final handoff. It uses the configured cloud model and its normal provider usage.

See `evidence/proof-of-concept.json`, `evidence/browser-results.json`, `evidence/file-workflows.json`, and `evidence/mvp-verification.json` for the actual checks and limits.

## Scope

This is the local MVP. It does not yet reproduce GROKBOT's hosted marketplace, multi-user account administration, native desktop-control interface, messaging connectors, voice calls, payments or cloud-computer service. The blueprint inventories those surfaces and separates observed original contracts from proposed replacements.

Schedules run while the Mac service is running. A missed interval is not replayed repeatedly. Text editing supports UTF-8; binary files support upload and download. Provider protocol checks cover three formats, while the live model test uses the configured Ollama connection. A custom coding program is exercised end to end; authenticated Codex and Claude model sessions are not claimed by that test.
