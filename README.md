# FloydBot

A personal assistant that runs on your Mac and can be used from your iPhone over Tailscale. Bring your own model connection and choose your coding platform. Chats and files stay under your control; requests to a cloud model still go to that model's provider.

The MVP includes streamed conversations, local file and command tools, provider setup, selectable coding programs, custom bots and reference material, scheduled tasks, activity history, and a mobile file browser/editor with upload and download.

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

1. Add a provider: OpenAI-compatible, Anthropic or Ollama. Supply its API address and model name. API keys are stored in macOS Keychain; an environment-variable name can be used instead.
2. Choose a coding platform: built-in agent, Codex, Claude Code or a custom command. External coding programs use their own installed settings and account. Their arguments are editable.
3. Set a working directory. **Files & drives** can browse other directories and mounted drives as well.
4. Start a conversation, or use **Coding platform** mode to run your selected program.

File and command tools execute directly. There is no additional FLOYDBOT approval wall, account login or folder allowlist. Access follows the existing mesh and Mac account permissions. Saving an existing file preserves a timestamped copy of its old contents. The phone can upload files to the Mac and download files from it.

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
npm ci
node tests/browser.mjs
node tests/files-browser.mjs
```

Browser tests use the installed Google Chrome and this Mac's configured app. They create clearly named verification files. The first browser test can call the configured cloud model if no successful proof-of-concept run exists. The files test uses the private Tailscale address and the three configured external drives.

See `evidence/proof-of-concept.json`, `evidence/browser-results.json`, `evidence/file-workflows.json`, and `evidence/mvp-verification.json` for the actual checks and limits.

## Scope

This is the local MVP. It does not yet reproduce GROKBOT's hosted marketplace, team administration, native desktop-control interface, messaging connectors, voice calls, payments or cloud-computer service. The blueprint inventories those surfaces and separates observed original contracts from proposed replacements.

Schedules run while the Mac service is running. A missed interval is not replayed repeatedly. Text editing supports UTF-8; binary files support upload and download. Provider protocol checks cover three formats, while the live model test uses the configured Ollama connection. A custom coding program is exercised end to end; authenticated Codex and Claude model sessions are not claimed by that test.
