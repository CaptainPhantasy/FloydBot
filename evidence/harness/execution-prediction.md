# Observable cases and results

| Case | Expected observation | Actual verification |
|---|---|---|
| First successful run | Bootstrap read; success state persists | test_autonomy |
| Another turn | Prior messages and stable system prefix unchanged; updated memory appended | test_autonomy |
| Restart | Startup notes reappear; bootstrap remains complete; memory retained | test_autonomy and two real scheduled Ollama check-ins |
| Busy or recently claimed heartbeat | No second background dispatch | engine/thread tests |
| Owner Pause | Running heartbeat receives cancellation; no next dispatch | engine test and browser save/reload |
| Two requests under one cap | Shared reservation admits only affordable work | concurrent budget test |
| Missing usage/cache counters | Unknown, never invented zero-cost/cache savings | adapter/accounting tests and live Ollama result |
| Provider cache request | Correct model-specific payload and read/write accounting | local HTTP fixture tests |
| New UI module | Browser can open/save/reload its controls | actual browser tests found missing script tags, then verified the fix |

The hypothetical trace tool misread the scheduling predicate. Its prediction was not accepted as proof; actual execution tests were used. A regression exposed blank bot identity in legacy scheduled tasks, which was normalized to the existing saved default. A browser search redraw lost cache buttons; the draw path now reattaches them.

Limits: paid OpenAI/Anthropic endpoints were not exercised with owner credentials; cache hits and savings depend on the provider. Two live check-ins across restart are not an elapsed24-hour soak. Budget estimates do not certify the provider invoice.
