# Edit a bot’s prompt files

Open **Prompt files** in the sidebar, choose a bot, choose a filename, edit, and press **Save changes**. The same editor is available in Visual and Text views, and from each bot’s card. On a phone, choosing a file brings its editor into view.

These are real UTF-8 Markdown files. The editor reads and writes the files used by the engine. It keeps a timestamped backup when replacing a file. Drafts survive switching files, bots, or interface views within the page; save before reloading the browser.

| Location | Files | When used |
|---|---|---|
| Shared by every bot | `global/RULES.md`, `global/USER.md`, `global/TOOLS.md` | Captured when a conversation first runs |
| This bot | `AGENT.md`, `AGENTS.md`, `IDENTITY.md`, `SOUL.md`, `USER.md`, `TOOLS.md` | Captured when a conversation first runs |
| This bot | `BOOTSTRAP.md` | Until the first successful run; editing this file starts setup again |
| This bot | `BOOT.md` | The bot’s first successful run after the service starts |
| This bot | `MEMORY.md` | Read into working context for each new turn |
| This bot | `HEARTBEAT.md` | The task used by recurring check-ins and **Routines → Check now** |

Always-loaded instructions stay unchanged for that conversation to preserve the prompt cache. Start **New conversation** to use saved changes to these instructions. Memory and lifecycle files follow the timing above. A heartbeat starts a new conversation and therefore picks up current saved instructions.

`AGENT.md` holds a bot’s mission and operating notes. `AGENTS.md` is the same content exposed by its Instructions tab. Existing identity, soul and other OpenClaw-style files remain active. No existing owner text is discarded or silently merged. All existing bots and newly created bots use the same architecture, regardless of their role, provider, or model.

The shared folder is under the app’s data directory. Each bot has its own `agents/<bot-id>/` folder. **File on this Mac** shows the exact path. Models and reporting relationships remain choices made in the bot’s GUI; writing YAML in a Markdown file does not change those settings.

**Instructions for a new conversation** shows the combined saved instructions. After a run, **Instructions used by the last run** shows the actual recorded system instructions, working context, and task. The editor compares file hashes with that run, and states whether that version was included, an older version ran, or its lifecycle timing excluded it. This records what the engine supplied; it does not guarantee a model will obey every instruction.

Skill folders accept flat Markdown files and `skill-name/SKILL.md` directories. The engine lists names, descriptions, and paths; full skill bodies are read through file tools when needed. Files & drives can edit those skill files.

## Supplied architecture mapping

The supplied v1.1 package’s shared `RULES.md` / `USER.md` / `TOOLS.md`, per-bot `AGENT.md` / `MEMORY.md`, skill manifest, and frozen instruction prefix are represented here. The separately editable OpenClaw lifecycle files are preserved. MEMORY.md remains fresh working context rather than being frozen into the session prefix.

This change verifies prompt-file editing and execution wiring. The reference package’s separate nightly compactor and full-text recall engine are not part of this change. Its example fixed memory ceiling and restriction policies are not installed.

## Verification

`python3 -m unittest discover -s tests -v` runs the application tests. `tests/test_prompt_files.py` exercises exact HTTP/disk round trips, restart persistence, cross-bot isolation, shared inheritance, stale-profile preservation, session freezing, fresh conversations, and the actual engine-to-provider boundary. `tests/test_autonomy.py` also checks restart, scheduling and real tool effects.

Current live UI/model evidence is in [the prompt-file verification record](../evidence/prompt-files/README.md).
