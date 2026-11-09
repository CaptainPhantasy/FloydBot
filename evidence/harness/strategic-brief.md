# Harness implementation brief

The owner requested persistent per-bot prompting and skills, unattended work, model-specific caching, and owner-controlled spending. This brief records engineering decisions and observable evidence, not a private reasoning transcript.

1. Durable per-bot context and recurring work: editable Markdown layers, SQLite scheduling claims, one active heartbeat per bot, owner Pause. Restart loads persisted work; it does not guarantee exactly-once external effects.
2. Provider-specific caching: stable prefix plus immutable historical working context, per-model adapters and TTL overrides, actual reported cache counters. This avoids unnecessary prefix invalidation while retaining current working notes.
3. Shared budget estimates: reserve under a lock before dispatch; settle from provider counters and owner prices. Unknown usage remains visible and retains reservations. No fixed USD ceiling or model substitution.

Structural analogies: scheduling claims resemble durable job queues; prompt assembly resembles stable compiler inputs followed by changing execution inputs; budget reservations resemble inventory allocations. These are engineering analogies, not measured performance claims. Performance favors short catalogs; usability favors editable layers behind Profile; recovery requires preserving task history and uncertain costs. Browser tests and real file effects decide acceptance.

The available strategy tool returned generic advice. No measured 10x improvement or autonomous capability score is claimed. Owner instructions override workflow suggestions that would add approval gates. The existing Python/SQLite app remains the runtime.
