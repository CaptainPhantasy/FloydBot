# Visual and Text views

The selector at the top of every page switches presentation without navigating, reloading, or rebuilding the current form. The browser remembers the choice. Both modes use the same application state and action handlers; Text is not a second app or an older feature set.

Visual keeps the owner's backgrounds, compact bot cards, and image controls. Text uses plain surfaces, bot lists, and short labels. Card customization and an expandable preview remain available in Text. Both expose all current feature areas through the same navigation and profile tabs.

| Feature | Entry point in both views |
| --- | --- |
| Conversations, text attachments, local tools, coding program, export and archive | Conversations |
| File browsing, editing, upload, download, new files and folders | Files & drives |
| Providers, model library, default assignment, caching, prices and spending cap | Models & costs |
| Custom bots, avatars, personalities and optional presets | My bots |
| Per-bot model, orchestrator hierarchy and reporting | Profile → Model & reporting |
| Instructions and reference material | Profile → Instructions |
| Identity, soul, bootstrap, startup, memory, skills and continuous routines | Profile → Memory & routines |
| Zapier connection management and bot assignment | Connected apps; Profile → Connected apps |
| Selected website credentials | Browser logins |
| One-time and repeating jobs | Scheduled tasks |
| Run status, errors, usage and results | Activity |
| Coding program, default folder and Safari check | Settings & connections |
| Images, opacity, text, light/dark and collapsible sidebars | Appearance; menu and Team controls |

## Observed acceptance

Tested the running Preview in Chrome through its Tailscale address. Eight shared feature pages and all eight functional bot-profile tabs exposed identical fields and actions in both modes. Home, bot lists/cards, creation, custom card preview, appearance, and Help were also exercised. Unsent chat text and unsaved bot instructions survived switching. Both choices survived reload. The current page emitted no browser console errors.

At a 390 × 844 browser viewport, both modes fit without horizontal overflow. Navigation, all six profile tabs, and memory/routine controls remained reachable. This was a Chrome viewport check, not a physical iPhone Safari test. UI checks did not repeat external actions or make extra model requests.

Evidence: [browser observations](../evidence/interface-views/browser-checks.json), [Text desktop](../evidence/interface-views/text-desktop.jpg), [Visual desktop](../evidence/interface-views/visual-desktop.jpg), [Text phone layout](../evidence/interface-views/text-phone.jpg), [Visual phone layout](../evidence/interface-views/visual-phone.jpg).
