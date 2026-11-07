# FLOYDBOT capability assessment

This reconciles the self-report supplied by Floyd on 2026-11-07 with the built MVP, direct interface observations, and current runtime evidence. The report is useful evidence of what the chat agent believes; it is not a reliable inventory of the entire application.

## Main finding

The local build is a smaller assistant, not a complete GROKBOT replacement. The GUI controller, native Mac integrations, messaging/mail integrations, connector framework, voice/media understanding, and rich artifact experience are genuine missing product capabilities. Passing chat, file, provider, coding-process, and scheduling checks does not establish parity with the original.

The self-report also confuses three different things: GROKBOT's own settings, the tools exposed to the FLOYDBOT chat model, and features implemented by the surrounding FLOYDBOT application. In particular, original GROKBOT gate files do not switch FLOYDBOT features on or off. Missing integrations have not been implemented; they are not hidden behind those original switches.

## Claim-by-claim reconciliation

| Claim | Finding | Evidence and precise boundary |
|---|---|---|
| 1. No computer use | Confirmed product gap; wrong explanation | At the original audit baseline, browser control was absent. The subsequent owner-requested Safari integration now exposes native page interaction, DOM inspection and screenshot tools; it does not add arbitrary native-app control or image understanding. The original app's `local-computer-use-gate.json` does not control this separately running application. Original computer settings are shown in [reference screenshot](screenshots/grokbot-computer-settings.jpg). |
| 2. No Mac device tools | Confirmed product gap | No Calendar, Reminders, Contacts, Spotlight, or Finder tool integration is exposed. Shell access is not equivalent to a tested native integration. Original Mac gate files are not FLOYDBOT controls. |
| 3. No messaging tool | Confirmed integration gap | No iMessage/SMS conversation UI or messaging tool is implemented. Original messaging settings do not prove FLOYDBOT access or refusal. No message was read or sent as part of this assessment. |
| 4. No mail tool | Confirmed integration gap | No mailbox/composer/mail-sending integration is implemented. A shell may support other methods, but none was configured or exercised here. No email was sent. |
| 5. No MCP connector surface | Confirmed product gap | The provider library configures model connections. The subsequent Safari integration is one native MCP tool server, not a general-purpose MCP-server library or app connector catalog. GROKBOT's [app catalog](screenshots/grokbot-connect-apps.jpg) is a visible missing counterpart. Empty fields in one original settings file are not a reliable inventory of every hosted GROKBOT connector. |
| 6. Network limited to one GET | Overstates the restriction | The dedicated fetch tool is GET-oriented. The separately available shell is a general command runner, so GET is not a demonstrated system-wide network boundary. A Safari browser controller has since been added. A persistent proxy/tunnel manager and the original cloud-computer tunnel remain absent. Arbitrary network protocols were not tested. Tailscale access to the FLOYDBOT web UI is already independently proved in [remote evidence](../evidence/remote-access.json). |
| 7. No scheduling/background execution | Incorrect about the application; partly true about the model's direct tools | Scheduled tasks exist in the interface. The server is running as `com.floyd.floydbot` under launchd, with working directory `/Volumes/Storage/FLOYDBOT`, rather than being tied to this chat reply. The model has no dedicated schedule-management tool. Automatic self-updating is not implemented. A fresh live background check is recorded below. |
| 8. No account/auth context | Partly intentional architecture, partly a product gap | FLOYDBOT is a personal local application running as the owner, with provider credentials and independently selected coding programs. It does not implement GROKBOT's account switching, hosted account scopes, or WebAuthn forwarding. No new login wall has been added. |
| 9. No rich input understanding | Confirmed model-input gap; distinguish files from interpretation | File upload/download exists and was exercised in the earlier [file workflow proof](../evidence/file-workflows.json). The built-in model path handles text attachments; image understanding, PDF extraction/OCR, and audio transcription are not provided as product features. Uploading bytes is not proof that the model can interpret their contents. |
| 10. No product UX settings or sense of time | Mixed | FLOYDBOT exposes dark/light appearance, bot instructions/reference material, workspace, providers, and coding selection. It lacks GROKBOT's avatar colors/shapes and language/voice controls. A shell date check can read current local time; it is not inherently unknowable. Automatic clock/timezone context for the model is a separate concern. |

## Source of the confusion

The inspected settings screen showed the current workspace as `/Users/floyd/.grokbot`. That makes it easy for a model investigating its surroundings to inspect the original application's configuration and mistake that for its own configuration. This explains a likely route to the mistaken conclusions; it does not establish the model's internal reasoning. The FLOYDBOT launch service was directly observed running from `/Volumes/Storage/FLOYDBOT`.

The earlier MVP proof establishes specific working flows, not full original-product parity. In particular, the 13 passing browser checks do not cover computer use, mail, messaging, connector execution, media understanding, or physical iPhone interaction.

## Fresh background execution check

A one-time task was entered through the live Scheduled tasks UI for 10:21 AM EST. It asks the existing Ollama/DeepSeek connection to write and read one test file in the FLOYDBOT workspace. The test browser was closed at 10:20:01 AM EST, before the scheduled time. The check concerns execution with the test browser closed; it does not claim that every other browser on the owner's machines was closed.

The real Ollama/DeepSeek job completed at 10:21:02 AM EST. It wrote and read `/Volumes/Storage/FLOYDBOT/workspace/background-capability-check.txt`, containing `FLOYDBOT scheduled work completed without an open browser.` Run: `809669e32a1b43508be8e10b2954accd`.

Evidence: [ready form](screenshots/background-schedule-ready.png), [saved schedule](screenshots/background-schedule-saved.png), [completed conversation](screenshots/background-schedule-completed-chat.png), [run and file evidence](background-execution-proof.json).


## Subsequent owner-requested changes

**Models & providers** now stores multiple connections and model names. Each bot can use a different explicit provider/model pair. The owner chooses these assignments; discovery and failures never choose replacements. The selected bot's model is shown in the chat header. Existing Ollama cloud support and the file explorer remain available. See [library proof](../evidence/model-library.json), [routing proof](../evidence/bot-model-routing.json), and [owner-choice proof](../evidence/owner-model-selection.json).

Safari is the selected agent browser through Apple's native MCP connection. See [browser proof](../evidence/safari-browser.json) for the actual interaction and foreground/pointer observations. These additions do not establish the missing native Mac, mail, messaging, media understanding or general connector features.
