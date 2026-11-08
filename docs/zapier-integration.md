# Zapier integration acceptance — 2026-11-08

Implemented Streamable HTTP MCP transport, Keychain storage, tool discovery, per-bot assignment, runtime dispatch and session cleanup. Ten isolated tests pass, exercising real HTTP and the model/tool loop. The pre-existing 36 tests also passed with the integration present.

The running Preview shows Connected apps, its connection form, and per-bot app choices in Chrome over Tailscale. Existing model selection is unchanged.

Live status at this checkpoint: the existing Zapier server is accessible in Chrome, but its Settings shows No API token. Direct confirmation is pending before creating that credential and storing it in FloydBot. The authenticated ChatGPT connector can list apps; that is not proof of FloydBot’s own live connection. No external record or message has been changed for testing.

Setup: Connected apps → Connect Zapier → paste the server token → Connect & save. The check discovers tools without executing app actions. Bot profiles select connections. Refresh tools updates the catalog; Disconnect retains settings and stops future calls. A dispatched remote action may still finish. External coding programs retain their own tool configuration. Zapier usage is separate from model spending. Not every app action has been tested.

References:
- https://docs.zapier.com/mcp/get-started/connect/other
- https://docs.zapier.com/mcp/overview/how-connections-work
- https://docs.zapier.com/mcp/overview/usage
