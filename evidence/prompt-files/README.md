# Prompt-file verification — 2026-11-09 UTC

Target: private FloydBot **Preview**, served by the existing Mac service on port 8815 and the existing Tailscale endpoint on port 8448. Main was not changed.

- **48 automated tests passed**, including two new integration tests covering all 13 editable files, HTTP and disk persistence, separate bots, shared files, frozen conversation instructions, fresh memory, and heartbeat execution. These use a deterministic provider to inspect the exact input passed by the real engine.
- **Nine browser checks passed** in the existing Chrome tab. Visual and Text both expose the same files; SOUL.md and shared RULES.md were edited and saved through the UI, then reloaded. HEARTBEAT.md was edited through the UI and run with **Routines → Check now**. Draft switching, the direct heartbeat-editor link, a second existing bot, and 390×844 layouts were checked. Phone coverage is Chrome viewport emulation, not a physical iPhone.
- **Live selected model:** Ollama `deepseek-v4.1-flash:cloud` returned all twelve markers from the normal prompt layers. The task message contained filenames, but none of the marker values. The SOUL.md and shared RULES.md values had been saved through the visible editor. The response, exact prompt, and included-file hashes are retained in `live-layers.json`.
- **Live heartbeat:** the edited HEARTBEAT.md requested `HEARTBEAT_GUI_C73`; the model returned exactly that. Bootstrap and BOOT were excluded from this second run. Neither live run invoked tools.
- Original test-bot files, shared files, setup state, and routine settings were restored. Provider/model assignments, other bots, settings, Safari logins, and Zapier connections were compared with their initial values and remained unchanged. Two proof conversations remain available. No extra bot, app process, or browser tab was created.

Files:
- `browser-checks.json`: observed UI checks.
- `live-verification.json`: live run/chat identifiers and checked results.
- `live-layers.json`: actual prompt and model response for all twelve normal layers.
- `restoration.json`: cleanup and preservation checks.
- `text-editor.png`, `visual-editor.png`: editor during the live test.
- `mobile-editor.png`, `mobile-text-editor.png`: 390px editing layouts.
- `live-model.png`: the live model response.
- `final-editor.png`: the finished editor with the owner’s original text restored.

The evidence proves the specified editing and prompt delivery behavior. It is not a claim that every component described in the source whitepaper, every provider, or uninterrupted 24-hour operation was tested.
