# Dogfood report: FLOYDBOT compared with GROKBOT

| Field | Value |
|---|---|
| Date | 2026-11-07 |
| FLOYDBOT | https://mac-mini.tail58d565.ts.net:8446/ |
| Reference | Installed Grok Bot 0.79.3, existing signed-in desktop session |
| Session | floydbot-dogfood |
| Scope | Human-style desktop and mobile web flows; visual and interaction comparison with the installed original |

This audit uses the visible interfaces, accessibility snapshots, and browser console. No application source was read during this dogfood phase. The mobile checks use a 390 × 844 browser viewport; they are not physical iPhone testing. GROKBOT was inspected without sending a model prompt or changing its settings. Existing private conversation text appears in reference screenshots; this report belongs in the private repository.

## Summary

FLOYDBOT has a working local core, but it is not at GROKBOT UI/UX parity. The original organizes work around a bot, its conversation, connected apps, and a side-panel artifact library. FLOYDBOT organizes work around separate functional pages. It provides the requested local filesystem and provider/coding choices, while several familiar original interactions are absent.

| Severity | Count |
|---|---:|
| Critical | 1 |
| High | 0 |
| Medium | 3 |
| Low | 1 |
| **Total** | **5** |

The critical finding is loss of an unsaved file draft when its editor closes; saved disk contents were not damaged. Three behavioral findings have videos and step screenshots. Two static presentation findings have annotated screenshots. No application code or access policy was changed during this audit.

## UI/UX comparison

| Area | GROKBOT observed | FLOYDBOT observed | Human consequence |
|---|---|---|---|
| Main layout | Bot rail, conversation, right Activity/Library panel | Labeled navigation, conversation list, full-page tools | FLOYDBOT is easier to scan by function but changes the bot-centered workflow |
| Appearance | Near-black neutral palette, rounded gray chat bubbles, compact composer | Green/lime palette, serif welcome headline, large starter cards | Independent design, visibly not a close visual clone |
| Bot creation | Name plus 13 character shapes and 11 colors | Bot selector and My bots page | Personality customization is not at parity |
| Connected apps | Searchable catalog, categories, connected badges, custom connector | Provider connection control in top bar; Settings & connections | Model connectivity and app connectivity are different concepts |
| Output library | Per-bot Library with All / Pages / Media and saved artifacts | Files & drives filesystem view | Disk access is explicit; conversation artifacts lack the original library presentation |
| Composer | Attach files, Teach a task, dictation, voice chat | Message, attachment plus, Chat & tools / Coding platform, send | Keyboard/file workflows exist; voice and teaching affordances are absent |
| Computer model | Local execution setting plus a separate bot computer and device list | Runs on the Mac; browser interface over Tailscale | Matches the requested local execution architecture, not the original cloud-computer UX |

| Coding choice | No global coding-platform selector was exposed in the inspected General/Computer settings; the existing thread references Cursor | Explicit Codex, Claude Code, custom command, and built-in choices | FLOYDBOT meets the requested selectable-platform direction, though choosing it still requires a settings form |
| Setup burden | Account-based application; named settings sections | Connection name, API format, base URL, model, key/environment variable, and JSON command arguments | FLOYDBOT exposes more configuration detail to the owner |
| Bot identity in messages | Named bot and avatar; message placeholder names the bot | Bot dropdown; assistant label remains FLOYDBOT in observed replies | Weaker visual distinction between custom bots |
| Conversation presentation | User bubbles right, assistant bubbles left; compact bottom composer | Both roles in a central column; larger composer; prompt-derived titles in sidebar | Different rhythm and use of space |
| Sharing | Share control visible | Export and Archive controls visible | Export exists; the original sharing UI is absent |
| Activity | Contextual right-side Activity tab and computer status | Separate page of run status, timing, tokens, and conversation links | Better direct exposure of execution metadata, but it takes the person out of the chat view |
| Mobile access | Account menu offers Get Grok Bot for mobile; device list shows iPhone/iPad | Responsive browser over the user's Tailscale mesh | FLOYDBOT uses a web interface rather than the original mobile-app entry point |

Reference screenshots: [bot creation](screenshots/grokbot-create-bot.jpg), [connect apps](screenshots/grokbot-connect-apps.jpg), [library](screenshots/grokbot-library.jpg), [composer](screenshots/grokbot-composer.jpg), [computer settings](screenshots/grokbot-computer-settings.jpg), [expanded navigation](screenshots/grokbot-expanded-navigation.jpg). FLOYDBOT starting point: [home](screenshots/floydbot-home.png).

## Issues

### ISSUE-001: Closing the file editor silently loses the unsaved draft

| Field | Value |
|---|---|
| Severity | critical |
| Category | functional / ux |
| URL | https://mac-mini.tail58d565.ts.net:8446/ — Files & drives |
| Repro Video | [Recording](videos/issue-001-repro.webm) |

**Observed:** A text edit exists only until the editor is closed. Reopening restores the saved disk content and the draft is gone. Reproduced twice before recording. No saved file was altered. Critical applies to loss of typed work, not corruption of the saved file.

1. Open `floydbot-live-check.txt`. [Before](screenshots/issue-001-step-1.png)
2. Type a new sentence. [Draft](screenshots/issue-001-step-2.png)
3. Close the editor. [Closed](screenshots/issue-001-step-3.png)
4. Reopen the same file: the sentence is gone. [Result](screenshots/issue-001-result.png)

**UX delta:** Local editing is a FLOYDBOT-specific workflow, so this is an independent defect rather than an asserted GROKBOT regression. The defect is the loss of recoverable work. No confirmation gate or behavior change was implemented during this audit.

### ISSUE-002: Refresh loses the current conversation location

| Field | Value |
|---|---|
| Severity | medium |
| Category | ux / navigation |
| URL | https://mac-mini.tail58d565.ts.net:8446/ |
| Repro Video | [Recording](videos/issue-002-repro.webm) |

**Observed:** Opening a saved conversation does not give it a distinct URL. Refresh returns to the welcome view. The saved messages survive, but the person must find and reopen their conversation. Reproduced twice before recording. This also prevents bookmarking the current conversation for a phone handoff.

1. Start on the home view. [Before](screenshots/issue-002-step-1.png)
2. Open the saved file-tool conversation. [Conversation](screenshots/issue-002-step-2.png)
3. Refresh. The welcome view replaces the open conversation. [Result](screenshots/issue-002-result.png)

**UX delta:** GROKBOT keeps the bot identity prominent and provides section-link copying in settings. FLOYDBOT does not preserve the open conversation as a browser location. Native GROKBOT refresh persistence was not tested, so no equivalence is assumed.

### ISSUE-003: Answers expose Markdown syntax instead of readable structure

| Field | Value |
|---|---|
| Severity | medium |
| Category | visual / content / accessibility |
| URL | https://mac-mini.tail58d565.ts.net:8446/ — saved UI reading conversation |
| Repro Video | N/A — static rendered-content defect |

**Observed:** A real DeepSeek response contains a heading, bold text, a link, and a table. FLOYDBOT displays `##`, `**`, `[Example](https://example.com)`, and pipe-delimited table syntax literally. The link is not a clickable link in the accessible interface. Reopening the saved conversation reproduced the same display.

**Repro:** Open the conversation beginning “For a UI reading check.” [Annotated result](screenshots/issue-003.png). The prompt and completed response are both visible. This was a live provider call, not injected test content.

**Impact:** Ordinary plans and comparisons become harder to scan, and links require copying into a browser. GROKBOT visibly uses richer message presentation, embedded cards, and artifact rows; exact table rendering in GROKBOT was not exercised in this audit.

### ISSUE-004: A completed reply forcibly changes the current page

| Field | Value |
|---|---|
| Severity | medium |
| Category | functional / ux |
| URL | https://mac-mini.tail58d565.ts.net:8446/ — conversation to Scheduled tasks |
| Repro Video | [Recording](videos/issue-004-long-repro.webm) |

**Observed:** Start a model reply, then visit Scheduled tasks while it runs. When the reply finishes, the app switches back to its conversation without a navigation action. Reproduced on two separate prompts before the recorded longer example. The earlier short recording is also retained; the longer example makes the intermediate page easier to see.

1. Type the weekend-guide request into the Weekend planner conversation and send. [Prompt](screenshots/issue-004-long-step-1.png)
2. Open Scheduled tasks while the response is running. [Selected page](screenshots/issue-004-long-step-2.png)
3. Wait without clicking. The conversation replaces Scheduled tasks. [Result](screenshots/issue-004-result.png)

**Impact:** A person cannot reliably stay in another section while a reply completes. Workaround: wait for completion before navigating. GROKBOT's separate Activity/Library pane suggests a more continuous workspace, but its concurrent-navigation behavior was not tested.

### ISSUE-005: Phone file browsing gives system volumes and backup copies equal prominence

| Field | Value |
|---|---|
| Severity | low |
| Category | ux / information hierarchy |
| URL | https://mac-mini.tail58d565.ts.net:8446/ — Files & drives at 390 × 844 |
| Repro Video | N/A — static information hierarchy |

**Observed:** The first phone screen contains Recovery, Preboot, `.timemachine`, `com.apple.TimeMachine.localsnapshots`, and other system volumes alongside Storage, SanDisk1Tb, and applebottom. In the inspected verification folder, five timestamped backup files appear as ordinary peers of one working document. Reopening the same folder preserves the clutter.

**Repro:** Open Files & drives and `/Volumes/Storage/FLOYDBOT-verification` at 390 × 844. [Annotated view](screenshots/issue-005.png), [recheck](screenshots/issue-005-recheck.png).

**Impact:** Reaching a working file requires scanning technical mount names and backup suffixes. This is a usability finding, not an access failure. GROKBOT's Library presents human-readable artifact cards and All / Pages / Media filters. The comparison concerns presentation and scanning, not restricting access to any drive.

## Coverage and limits

| Human workflow | Observed result |
|---|---|
| Live conversation | Real DeepSeek reply through the existing Ollama connection; completed answer and token/timing status visible |
| Saved conversation | Messages reopen successfully; refresh loses the current location (ISSUE-002) |
| Custom bot | Created Weekend planner with instructions and reference material, started a conversation, received responses |
| Provider discovery | Find models returned `deepseek-v4.1-flash:cloud`; provider form exposes three API formats and owner-supplied credentials |
| File reading | Opened the previously saved external-drive verification document from the mobile layout |
| File draft | Reproduced draft loss without saving over or altering the original file (ISSUE-001) |
| Scheduling | Opened the task form and inspected date/time, interval, bot, and prompt controls; cancelled it. Scheduler execution is covered by the earlier MVP runtime proof, not a new scheduled model run in this audit |
| Activity | Viewed completed runs, durations, token totals, and conversation links at phone width |
| Console | `agent-browser errors` and `console` returned no entries at the inspected checkpoints |
| Phone layout | 390 × 844 browser viewport over the HTTPS Tailscale URL; physical iPhone keyboard, Safari, and touch behavior were not exercised |
| Original reference | Existing desktop session, bot creation, app catalog, composer actions, Library, General settings, Computer settings, account menu, and navigation. No new paid original-model request or connector connection |

The report does not establish that FLOYDBOT is faster or cheaper than GROKBOT under a matched workload. Its local execution architecture and configurable providers remove the original product dependency; latency and model charges still depend on the selected provider and task.

The audit leaves the Weekend planner bot and its test conversations available for review. Saved files were preserved. Provider keys, account credentials, and original connector secrets were not captured. Some intermediate screenshots have provisional filenames or capture a transition; issue links above point to the evidence used for each finding.

Additional FLOYDBOT evidence: [bot form](screenshots/floydbot-create-bot.png), [provider form](screenshots/floydbot-provider-form.png), [model discovery](screenshots/floydbot-model-discovery.png), [schedule form](screenshots/floydbot-schedule-form.png), [mobile activity](screenshots/floydbot-mobile-activity.png), [mobile conversation](screenshots/floydbot-mobile-conversation.png), [settled mobile editor](screenshots/floydbot-mobile-editor-settled.png).


## Follow-up implementation and capability checks

After the baseline audit, the owner requested a provider/model library, independent per-bot assignments, and Safari as the agent browser. Those additions are recorded in the [capability assessment](capability-assessment.md), with linked live/background and UI evidence. The five baseline UX findings above remain historical observations; this follow-up does not claim that those findings were all repaired or that full GROKBOT parity was reached.
