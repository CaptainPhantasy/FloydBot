# FloydBot

A personal assistant that runs on your Mac and can be used from your iPhone over Tailscale. Bring your own model connection and choose your coding platform. Chats and files stay under your control; requests to a cloud model still go to that model's provider.

The MVP includes streamed conversations, local file and command tools, a provider/model library, per-bot model assignments, native Safari browser tools, selectable coding programs, custom bots with PNG/JPEG avatars and specialist instructions, parallel orchestrator teams, scheduled tasks, activity history, and a mobile file browser/editor with upload and download.

## Open it

FLOYDBOT on the configured Mac: **http://127.0.0.1:8815/**

FLOYDBOT on your Tailscale devices: open the HTTPS address you configured for this Mac's tailnet service.

The Mac must be running and its drives mounted. The installed user service starts at login. The current model connection uses the owner's existing Ollama service and its DeepSeek **cloud** model. Choose your coding platform in **Settings & connections**; no coding default is forced.

## Layout

One repository, one parent folder: `platform/` (the server and web app), `installer/` (service install and the Start command), `tests/`, and `data/` (each install's users and their bots, never committed).

## Run from source

Requires Python 3.10 or newer. The pinned Python dependencies provide the official MCP client and standard skill metadata parsing. No frontend build step is needed.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
PYTHONPATH=platform .venv/bin/python -m floydbot.server
```

Manage the installed user service from this checkout:

```
.venv/bin/python installer/install_service.py status
.venv/bin/python installer/install_service.py restart
.venv/bin/python installer/install_service.py stop
.venv/bin/python installer/install_service.py uninstall --yes
```

`uninstall` removes the launch agent and leaves your data directory in place.

Optional overrides: `--port` (or `FLOYDBOT_PORT`) and `--data-dir` (or `FLOYDBOT_DATA`). The default port is `8815` and the default data directory is `data/` in this checkout; source control does not contain chats or credentials. A second checkout or branch on the same Mac needs its own `FLOYDBOT_PORT` and `FLOYDBOT_DATA`; without them, `Start FLOYDBOT.command` attaches to the instance already answering on the default port. On this Mac, `Start FLOYDBOT.command` opens the app. `installer/install_service.py` installs a persistent macOS user service if one does not already exist, then opens the app. Either one refuses a data folder that still holds an old single-profile install and prints the command to [migrate it](#users-profiles-and-your-data-folder).

## Users, profiles and your data folder

One install serves several people. Each user has one or more profiles, and each profile is its own world: bots, chats, schedules, files and settings never mix with another profile's. Everything lives under the data folder (`data/` in this checkout unless `FLOYDBOT_DATA` says otherwise):

```
data/instance/instance.sqlite3                 users, profiles, sign-in sessions, model connections
data/users/<user>/profiles/<profile>/          one profile: its database, agents/, artifacts/, workspace/, kits/ ...
```

- **First run.** On a fresh data folder the app opens a short setup: your name, a profile, a model connection and, optionally, phone access. With one user, one profile and no passcode you are signed in automatically; a passcode is optional and can be added later.
- **Add users and profiles.** The account menu has **Switch profile**, **Add a profile for an existing user**, **Add a new user** and **Sign out**. Every profile's schedules keep running whoever is signed in.
- **Share model connections.** A connection belongs to the user who added it. In **Models & costs** an owner shares it with chosen users, or turns on sharing for all of their connections. Others use it for their own bots and never see its key.
- **Run setup again.** Account menu → **Run setup again** (or **Settings → Setup & phone access**) revisits your model connections and phone access. Nothing is deleted.
- **Phone access.** Setup detects [Tailscale](https://tailscale.com/), turns on a tailnet-only `tailscale serve` address (never Funnel) when you ask, and shows the address with a QR code. Only devices signed in to your Tailscale account can open it; on an iPhone use Share → Add to Home Screen.
- **Headless setup.** `PYTHONPATH=platform .venv/bin/python -m floydbot.server --data-dir data --create-profile "Your Name/Main"` creates a user and profile without opening the app.

### Migrating an old install

An old single-profile install (a folder with `floydbot.sqlite3` in it, such as `~/.floydbot` or a drive folder holding `instance/`) moves into the new layout with `installer/migrate.py`. Preview first; nothing is written:

```sh
.venv/bin/python installer/migrate.py --from /Volumes/Storage/FLOYDBOT-data --to data --user-name "Douglas" --dry-run
.venv/bin/python installer/migrate.py --from /Volumes/Storage/FLOYDBOT-data --to data --user-name "Douglas"
```

`--from` is the folder that holds `instance/` (the old Store), or the old Store folder itself, in which case only that Store is migrated. `--to` is the new data folder and must not be inside the old one. Optional: `--user-id`, and `--profile-name` (default `Main`), for instance to add the old data as a second profile of a user who already exists.

- The old folder is only read, never changed, and the old server may keep running: the database is copied with SQLite's online backup, so writes still in its `-wal` file are included. Anything written after the copy started is not.
- It becomes one profile: the old Store folder is the profile folder, `workspace/` becomes `<profile>/workspace`, every other folder (a "lead kit", say) becomes `<profile>/kits/<name>`, and loose files go to `<profile>/kits/_old-root/`.
- Absolute paths to the old folders are rewritten to the new ones in every text value of the database (bot instructions, schedules, chats, runs, settings, full-text indexes) and in copied `.md .txt .py .json .yaml .yml .toml .sh .csv .tsv` files and extensionless text files, and in absolute symlinks. Binary files, logs and database backups under `backups/` are copied unchanged, so a restored backup still has the old paths.
- It builds the profile in a staging folder, checks it (row counts per table equal, `PRAGMA integrity_check`, full-text indexes, no old path left), then puts it in place, adopts the model connections into the instance and prints the command that starts FloydBot on the new data folder. A failed check leaves nothing behind. Running it again into a profile that already holds data is refused; use `--profile-name` or an empty folder. API keys stay in the Keychain under the same connection ids.
- Then stop the old FloydBot, which still owns port 8815 (`.venv/bin/python installer/install_service.py uninstall --yes` removes its launch agent and keeps your data), and install it on the new folder: `FLOYDBOT_DATA=data .venv/bin/python installer/install_service.py`. A FloydBot already running on the new folder needs a restart to open the new profile.

## Set it up

1. Open **Models & costs** and add an OpenAI-compatible, Anthropic-compatible or Ollama connection. Supply its API address and key. FloydBot imports its model catalog automatically; you can refresh or enter a model name manually if the service does not publish a catalog. API keys are stored in macOS Keychain; an environment-variable name can be used instead. Click **Use as default** on the model you want as your default.
2. Choose a coding platform: built-in agent, Codex, Claude Code or a custom command. External coding programs use their own installed settings and account. Their arguments are editable.
3. Set a working directory. **Files & drives** can browse other directories and mounted drives as well.
4. In **My bots**, choose each bot’s provider and model, or explicitly use your default. Start a conversation, or use **Coding platform** mode to run your selected program. External coding programs retain their own provider configuration.

The built-in bot runtime uses exactly the assigned provider and model. Discovery, adding providers, and changing the default do not alter an explicitly assigned bot. Connection failures appear as errors; there is no model ranking or automatic provider/model fallback.

File and command tools execute directly. There is no additional FLOYDBOT approval wall, account login or folder allowlist. Access follows the existing mesh and Mac account permissions. Saving an existing file preserves a timestamped copy of its old contents. The phone can upload files to the Mac and download files from it.

**Find local models** discovers running local services and model files in a folder you choose. Browse the Mac and mounted drives, then import a GGUF file or an Ollama-compatible Safetensors model folder into Ollama. Importing adds the model to the library without selecting it for any bot. If Ollama does not support that model architecture, its import error appears with the saved import job.

## Add plugins and skills

Open **Connected apps → Browse plugins** to search the [official MCP Registry](https://registry.modelcontextprotocol.io/). Connect a publisher’s remote service or set up its npm, PyPI, OCI, NuGet, Cargo, or MCP bundle package. Setup shows the publisher’s required settings. Packages use their installed runtime: Node/npx, uv/uvx, Docker, .NET/dnx, or Cargo. **Import plugin bundle** also opens a `.mcpb` file on your Mac. A missing runtime produces an actionable setup error and keeps existing connections intact.

**Add connection** accepts a remote address, a local program, or standard `mcpServers` JSON. A remote address is tried as Streamable HTTP first and, if the server only speaks the older SSE transport, saved as SSE. Remote services can use an access key or **Sign in with the service**. Service sign-in uses the official SDK’s discovery, PKCE, issuer/state checks, and refresh; credentials remain in this Mac’s Keychain. **Choose bots** explicitly assigns each general connection. Bots receive its tools, readable resources, and reusable prompts. Refresh updates discovery; Pause prevents new calls. One connection is shared during overlapping work and closes afterward, including any local server it started.

The MCP client negotiates the current core protocol (2026-07-28) and older servers using the official Python SDK. Stdio, Streamable HTTP, and older SSE are supported. Optional protocol extensions are not advertised as implemented. Registry entries are supplied by their publishers; availability, app accounts, package prerequisites, and any external service charges remain with them.

Open **Skills library** to install standard [Agent Skills](https://agentskills.io/specification) from Anthropic’s or OpenAI’s public collection, a GitHub folder, or a local folder containing `SKILL.md`. Supporting scripts, references, and assets are retained. Choose which bots use each skill. Bots see a stable description and read the full instructions when needed. Update preserves assignments. Remove disables the skill and retains its files for Restore. Your bots’ model choices remain yours throughout.

## Connect apps through Zapier

Open **Connected apps → Connect Zapier**. In your Zapier MCP server's **Settings**, generate a connection token and paste it into FloydBot. A full connection URL also works. FloydBot uses Zapier's Streamable HTTP endpoint; app sign-ins remain with Zapier, and the connection credential is saved in this Mac's Keychain. Connection checks discover tools without executing app actions. The saved credential is never returned to the browser, model, or app database.

Connected bots can inspect app actions, load Zapier skills, and run the tools provided by that server in ordinary conversations, delegated work, and recurring routines. Open **My bots → Profile → Connected apps** to choose each bot's servers. By default bots use all of your connected servers; clear that option to select individual connections or none. Provider, model, and hierarchy choices stay unchanged. External coding programs keep their own tool configuration.

Use **Refresh tools** after changing a server's tool catalog. A failed replacement keeps the previous working configuration. **Disconnect** stops new calls and retains settings for reconnection; an action already sent may still finish. Tool errors appear in the conversation. FloydBot does not automatically replay failed or timed-out actions because a remote action might already have taken effect. Each run reuses its connection and releases its session afterward, with no additional app or helper process.

Zapier tool definitions stay in a stable order for prompt caching. Agentic Zapier servers expose discovery tools rather than putting thousands of app actions into every model request. Actions use your existing Zapier plan's task allowance, separate from FloydBot's model-spending estimates. See [Zapier's connection guide](https://docs.zapier.com/mcp/get-started/connect/other).

## Build your bot teams

Open **My bots → Edit bot** to set a name, upload a PNG or JPEG avatar, choose its provider and model, and write its specialty instructions. Those choices belong to you; the bots cannot reassign models or change the team structure through their tools.

Turn on **Make this bot an orchestrator** for any bot that should manage work. That bot then appears in the **Reports to** dropdown of other bot editors. Assign specialists there; an orchestrator can also report to a higher orchestrator. The team view nests bots beneath their selected manager. Removing an orchestrator role makes its assigned specialists independent, as explained in the editor.

**Report only to the selected orchestrator** sends every completed, failed, or stopped work report to that manager, including tasks you give the specialist directly. You can still talk to the specialist and inspect its conversation. With the setting off, direct conversations stay independent; work delegated by its manager reports back to the manager. Choose **Independent · no orchestrator** to remove a bot from a team at any time.

Talk to an orchestrator to request a deliverable. It can list its specialists and assign multiple tasks together; those tasks run in parallel using each specialist's own model and instructions. The orchestrator receives their reports and has file, command, and browser tools to inspect the actual work, run checks, and send corrections back before its final handoff. Reports are visible in **My bots → Profile → Overview**, with links to inspect each conversation. **Stop** on an orchestrator also stops its active delegated work.

The software supplies the team routing, parallel execution, report delivery, and verification tools. The quality and completeness of reasoning still depend on the models you select; a report of success is not itself a successful check.

## Choose Visual or Text

Use the **Visual / Text** selector at the top of every page. Visual uses backgrounds and bot cards; Text uses a plain background and compact lists. Both expose the same features and use the same bots, conversations, files, connections, and settings. Switching preserves drafts and unfinished form entries. Each browser remembers its choice.

Use **Help** for a short guide with links to every feature area. **My bots → Profile** contains model and reporting choices, instructions, memory and routines, connected apps, and conversations. **Models & costs** contains providers, model caching, usage, and your spending cap. **Browser logins** is directly available in the menu.

Appearance controls work in both views. Background images are displayed in Visual; text settings apply to both. The menu and team sidebar collapse. On a phone, the menu button opens navigation and bot settings wrap into visible rows.

## Talk to a bot

Tap a bot's card on Home or in **My bots** and its conversation opens as its own full screen: just you and that bot. Its replies sit on the left beside its portrait and yours on the right, like Messages. **Bots** goes back to where you came from.

- **Header:** the bot's name and the model this conversation uses. Tap the model to switch to any saved model for just this conversation, or back to the bot's own. Tap the name for the bot's profile. **Chats** lists your conversations with this bot: search their titles and messages, pin, and rename in place. **New** starts a fresh one.
- **Replies:** stream in behind a typing bubble, and Send becomes **Stop** while they do. Code is syntax colored with a **Copy** button, unified diffs show as a diff with added and removed counts, and `$…$` or `$$…$$` math renders. Under each reply: its tokens, estimated cost, time and model.
- **Versions:** Retry and Edit never overwrite. The earlier turn is kept, and arrows on your message flip between versions, like branches. **Fork** copies the conversation up to a message into a new one.
- **Reply actions:** Copy, Retry, Fork, Share (copy as Markdown, or save as a self-contained web page; nothing is published), and thumbs up or down, saved with the reply.
- **Your messages:** Edit opens in the bubble with **Save & resend**. Pictures you attach show as thumbnails in the message box and in the thread.
- **Names:** after the first reply, the conversation's model names it in a few words. A name you give is never replaced. Turn this off in **Settings & connections**.
- **Errors:** a failed reply says so in the thread with **Try again** and a link to the bot's model settings.

### Command palette and shortcuts

Press **⌘ K** (Ctrl K) for the command palette: fuzzy search across conversations, bots, models, actions and pages. **⌘ /** lists every shortcut. **⌘ ⇧ O** starts a new conversation with this bot, **⌘ ⇧ F** searches conversations, **Esc** stops a streaming reply, **↑** in an empty message box edits your last message, and **⌘ ⇧ C** copies the last reply.

### Voice

FloydBot has no voice engine of its own. Connect a voice MCP server (stdio or HTTPS) in **Connected apps** and assign it to a bot. When that bot has a tool whose name looks like speech output (speak, tts, text to speech) a **Read aloud** button appears on replies, and when it has one that looks like speech input (transcribe, speech to text, dictate) a microphone appears in the message box. Tools are matched by whole words in their names, and tools that list, get, create, delete or send are never picked. Read aloud plays the audio the tool returns. Dictation records in the browser, saves the clip in FloydBot's own folder on the Mac, passes it to the tool (as a file path for a program on this Mac, or as base64 text for a remote server whose tool takes it), puts the text in the message box and then deletes the clip.

On a phone or tablet, Pin, Share, Export, Rename, Archive and Delete are under the options button.

## Make the workspace yours

**Appearance** selects an office image or your own uploaded background. Application opacity, background opacity, text opacity, text size, text color and blur are separate controls. Both sidebars collapse independently and restore your choices after reload. The staff view uses compact cards with Profile and Chat controls inside each card width.

Every new bot gets its own card from its name, role, avatar, mission and skills. The optional staff collection contains nine editable starting personalities adapted from the owner’s Drive sources: Floyd, Maya, Ethan, Sofia, Amir, Claire, Larry, Grace and Nia. Selecting a preset never selects a model or appoints an orchestrator. Source links and adaptation notes are in `web/staff-presets.json`.

## Give a bot memory and a routine

Open **My bots → Profile → Memory & routines**. Edit Identity, Soul, About you, Tool notes, First-run setup, Startup routine, Recurring work and Memory. The bot’s Instructions are saved separately as AGENTS.md. These are ordinary Markdown files under the app data directory’s `agents/<bot-id>/` folder. Local skills are listed by name and description and read on demand. Saved conversation transcripts let a new check-in inspect prior work without loading every conversation into every request.

Enable **Continuous work** and choose your interval and workspace to run check-ins with the page closed. **Pause** stops the recurring routine and its active check-in, including delegated work. **Check now** performs one check-in. A busy bot does not start an overlapping heartbeat. The routine survives a service restart and uses that bot’s owner-selected model. First-run setup ends after a successful run; startup notes are read again after restarting the service. Interrupted work is recorded honestly and the next check-in can inspect it before continuing.

The Mac must remain awake, connected and logged into the service account. FLOYDBOT runs as launchd service `com.floyd.floydbot` on port 8815 with its data folder (`data/` in the checkout unless `FLOYDBOT_DATA` is set). This is a persistent scheduler; the acceptance test proves two unattended live check-ins across a restart, not an elapsed 24-hour soak.

## Caching and spending

Open **Models & costs → Caching & model costs** to configure each model independently. Official Anthropic connections use cache breakpoints; official OpenAI connections use model-specific chat or Responses controls. Other compatible providers default to their native automatic behavior without extra cache fields. Overrides support compatible endpoints. Lifetime and output allowance are editable per model. Stable identity, instructions and tool definitions precede changing working context; historical turn context stays unchanged. FLOYDBOT makes no paid cache-warming calls.

Enter your model’s USD prices per million tokens to see estimated costs. Reported cache reads and writes are accounted for separately, including different short/long write prices. Missing prices or unreported cache counters remain unknown. Ollama’s current cloud response reports input/output tokens but does not report cache hits, so FLOYDBOT does not invent a savings figure.

The cap is yours: any nonnegative USD amount, or blank for unlimited; daily, monthly, total tracked spending or per task including its team. When a cap is on, requests reserve a conservative input/output estimate under one shared lock before dispatch, then settle against reported usage. Uncertain requests keep their reservation. The maximum output allowance defaults to 8192 only when estimating a capped request and is owner-editable. This is an estimate for requests made through FLOYDBOT, not a provider billing guarantee; subscriptions, provider-hidden charges, outside applications and external tool costs are separate.

## Safari for agent browsing

The built-in bots use Apple’s native `/usr/bin/safaridriver --mcp` connection and its separate automation session. They do not attach to the owner’s ordinary Safari profiles or use personal AutoFill passwords. This Mac has Safari 27.3 with 17 native tools for tabs, page inspection, interactions, JavaScript, screenshots, console and network inspection. Chrome remains separate. No browser extension or Python/Node browser library is required. **Settings & connections → Check Safari connection** checks the installed driver. Safari’s own remote-automation setting must be enabled; it was already usable on this Mac.

Screenshots are captured in Safari’s temporary directory and copied by FLOYDBOT to the requested Mac or external-drive location. Browser screenshots are saved files; this version does not automatically send images to the model. Browser control is separate from native Mac app automation. A connection starts only when a browser tool is used; it is reused throughout that run and shut down gracefully afterward so its automation app and helpers do not remain running.

## Choose browser logins

Open **Settings & connections → Choose browser logins**. Add a website, username and password, then explicitly turn on **Allow bots to use this login**. New entries start disabled. Only enabled entries are offered to bots, and filling is limited to the exact saved website address. Passwords are stored separately in this Mac's Keychain; the app does not import the personal Safari password collection or return password values in tool results.

Standard username/password forms are supported. Optional field selectors handle different page layouts; additional sign-in steps such as two-factor authentication may still need the owner. Disabling an entry prevents future filling; existing website sessions can remain signed in until closed or signed out. Browser sessions here close when a run ends.

## Project layout

| Path | Purpose |
|---|---|
| `floydbot/` | Server, versioned SQLite storage, durable run engine, provider adapters, tools, native bridge and coding runner |
| `floydbot/native_helper.swift` | Compiled on demand for Accessibility/CGEvent, EventKit, Contacts, Vision OCR, PDF text, ScreenCaptureKit and Apple Speech |
| `web/core.js` | Routing, drafts, SSE, message actions, library, tasks and notifications |
| `web/` | Responsive browser interface |
| `installer/install_service.py` | Persistent macOS user service setup |

## Testing

`npm test` runs the Python suite. `npm run test:chat` drives the conversation screen end to end against fixture models at phone, tablet and desktop widths without a browser: thread, versions, model switch, palette, shortcuts, search, pins, sharing, code, math, diffs, thumbnails and the voice hooks. `node tests/test_markdown_rich.cjs` checks code colors, diffs and math. `npm run test:chat-visual` checks the same thread in Chrome on the Mac and saves screenshots to `evidence/chat-thread/`.

## Runtime status

FLOYDBOT now uses a versioned schema (`PRAGMA user_version`), typed run/step/artifact/memory/task tables, FTS5 search, pagination, file-backed media, event retention and pre-migration backups. Runs are a persisted state machine with checkpoints, resume, step/time/token limits, loop detection, parallel-safe tools, per-tool timeouts and output caps, and artifact offload. The context compiler enforces a model token budget, keeps the cached system prefix byte-stable, rolls older turns into a saved summary, retrieves accepted memories and knowledge chunks, and carries image/file parts through the provider adapters.

The browser has URL routes and deep links, per-chat drafts, SSE with polling fallback, background/unread state, sticky scrolling, retry/edit/fork, a dedicated live region, full-text search, a PWA manifest/service worker, safe-area and keyboard handling, a notification center, per-bot Library, durable Tasks, and owner-reviewed Memory & knowledge. Native tools cover Spotlight, clipboard, Shortcuts, screenshots, notifications, Mail, Messages, Calendar, Reminders, Contacts, Notes, speech, local transcription, OCR, PDF text and Accessibility/CGEvent computer control behind a Capabilities & permissions page with an audit log and stop switch. Completion alerts can use macOS notifications, iMessage or Mail.

A per-install API token is **not implemented** because it restricts local API access and needs the owner's explicit approval. The existing same-origin browser check remains in force.

## Scope

This is the local personal build. It does not reproduce GROKBOT's hosted marketplace, multi-user account administration, payments, virtual cards, travel/commerce, cloud-computer sandboxes or telephony. Those remain explicitly out of scope rather than simulated. Voice chat, meeting recording, public sharing and multi-tenant teams are also not claimed.

Restart the FLOYDBOT launchd service after upgrading so the new schema and runtime load. The migration backs up the database first. On first native use, `swiftc` compiles the helper into `~/Library/Application Support/FloydBOT/FloydBotNative.app`; macOS permission prompts are the only gate and are shown on the Capabilities page.

Schedules run while the Mac service is running. A missed interval is not replayed repeatedly. Text editing supports UTF-8; binary files support upload and download. Authenticated Codex and Claude model sessions are not claimed.
