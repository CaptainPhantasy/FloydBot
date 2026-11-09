# Zapier integration acceptance — 2026-11-08

Implemented Streamable HTTP MCP transport, Keychain storage, tool discovery, per-bot assignment, runtime dispatch and session cleanup. Ten isolated tests pass, exercising real HTTP and the model/tool loop. The pre-existing 36 tests also passed with the integration present.

The running Preview shows Connected apps, its connection form, and per-bot app choices in Chrome over Tailscale. Existing model selection is unchanged.

Live connection verified: with the owner's explicit authorization, a connection key was created for the existing Zapier server and saved through FloydBot's Connected apps screen. The key is stored in macOS Keychain, and the connection appears as **FloydBot · My Zapier apps — Connected · 42 available tools**. The public state response includes credential availability, not the credential itself.

A real conversation with Floyd, using the owner's existing Ollama / `deepseek-v4.1-flash:cloud` selection, successfully called `zapier_inspect_zapier_actions_25c4befd5498` through FloydBot's own runtime. It returned 29 enabled apps, including Gmail, Google Sheets, Google Calendar, HubSpot, and GitHub. The run completed and the result was observed in Chrome over Tailscale. This establishes live authentication, discovery, and a read-only Zapier tool call; it does not establish every app action or the health of every downstream app account.

The test sent no external messages and changed no external records. Floyd also read its local agent files and updated its own local durable memory. The sanitized [live verification record](../evidence/zapier-live.json) records the model, run, actual remote tool call, enabled app names, and local memory path. Credentials and connected-account details are excluded.

Setup: Connected apps → Connect Zapier → paste the server token → Connect & save. The check discovers tools without executing app actions. Bot profiles select connections. Refresh tools updates the catalog; Disconnect retains settings and stops future calls. A dispatched remote action may still finish. External coding programs retain their own tool configuration. Zapier usage is separate from model spending. Not every app action has been tested.

References:
- https://docs.zapier.com/mcp/get-started/connect/other
- https://docs.zapier.com/mcp/overview/how-connections-work
- https://docs.zapier.com/mcp/overview/usage
