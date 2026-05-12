# Architecture Decision Records — Monster AI Bot

## Purpose
Every significant architectural decision is recorded here.
This file prevents re-debating settled questions.
New decisions are added at the bottom. Old ones are never deleted.

## Format
```
ADR-XXX: [Title]
Status:  Accepted | Superseded by ADR-XXX | Deprecated
Date:    Phase X, Session Y
Problem: What problem were we solving?
Decision: What did we decide?
Reason:  Why this over alternatives?
Consequences: What does this enable or prevent?
```

---

## ADR-001: Event-Driven Architecture
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Modules needed to communicate without tight coupling.

**Decision:** All communication between modules flows through the Event Bus.
No module calls another module's methods directly.

**Reason:** Decoupling, scalability, testability, future replay support.

**Consequences:**
- Any module can be replaced without touching others
- Testing is simpler (inject fake events)
- Adding new modules = subscribe to events, no existing code changes
- Debugging requires trace_id discipline

---

## ADR-002: Adapter Pattern for All External Tools
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Direct integration with Freqtrade, Ollama, exchanges would create tight coupling.

**Decision:** Every external tool sits behind an interface.
Core never imports concrete adapter classes.

**Reason:** Swap Freqtrade for Jesse in one file. Replace Ollama with OpenAI in one file. Core never changes.

**Consequences:**
- More files, more abstractions
- Zero coupling between core and external tools
- Easy to mock in tests

---

## ADR-003: Modular Monolith (not Microservices)
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** How to structure the system for scalability without premature complexity.

**Decision:** Single repo, single process, single database.
Microservices only if the monolith earns it.

**Reason:** Microservices at Phase 0 = complexity without benefit.
Network calls, distributed tracing, service discovery — all premature.

**Consequences:**
- Simple deployment (single process)
- Easy debugging (no network between modules)
- Architecture is still modular — migration to microservices is possible later
- Must enforce import boundaries manually (no network enforces them)

---

## ADR-004: Risk Engine is a Core Module, not an Agent
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Should Risk be autonomous (AI-reasoning) or deterministic?

**Decision:** Risk Engine is a Core System Module — deterministic, rule-based, strict.

**Reason:** Risk must be predictable. AI reasoning introduces uncertainty into the one place that must be certain.
Agents reason. Risk enforces.

**Consequences:**
- Risk Engine cannot be "convinced" by LLM output
- Rules are explicit and auditable
- Changing risk rules requires code change + review (not prompt tuning)

---

## ADR-005: LLMs are Advisory Only
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Should LLMs be allowed to trigger trade execution directly?

**Decision:** LLMs analyze, explain, suggest, summarize. They never execute.
All LLM output passes through: `LLM → Orchestrator → Agent → Event Bus → Decision Engine → Risk Engine → Execution Engine`.

**Reason:** LLMs hallucinate. Confidence is not calibrated. No LLM output should bypass risk management.

**Consequences:**
- LLMs are useful but sandboxed
- Any "confident" LLM trade suggestion still goes through the full pipeline
- Adding a new LLM = add an adapter. Core never changes.

---

## ADR-006: Decision Engine Proposes Intent, Risk Engine Transforms It
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Original design gave Decision Engine "final decision" authority.
This was wrong — Risk Engine was reduced to a firewall (approve/reject only).

**Decision:** Decision Engine proposes `ExecutableIntent`.
Risk Engine transforms intent into `ExecutableTrade` (adjusting size, leverage, stop-loss) or rejects.

**Reason:** Risk Engine is a co-pilot, not a doorman.
It should modify trades, not just block them.

**Consequences:**
- Two-stage validation: intent (confidence-based) → trade (rule-based)
- Risk Engine has full transform power
- Execution Engine only touches `ExecutableTrade` — never raw intent

---

## ADR-007: Single SystemClock Interface
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** `datetime.now()` scattered across modules makes testing non-deterministic and replay impossible.

**Decision:** All modules receive a `SystemClock` via Dependency Injection.
`datetime.now()` is forbidden in module code.

**Reason:** Deterministic testing. Replay mode. Debugging past events with exact timestamps.

**Consequences:**
- All unit tests use `ReplayClock` — fully deterministic
- Replay mode works by injecting a `ReplayClock` with historical start time
- One extra constructor argument per module (small cost, large benefit)

---

## ADR-008: MVP = One Trading Agent, One Strategy
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Temptation to build multi-agent, multi-strategy from the start.

**Decision:** Phase 0 has one Trading Agent with one deterministic strategy (EMA cross).
No LLM reasoning. No ML. No hybrid.

**Reason:** Validate the pipeline first. One working flow beats ten broken ones.
Narrow + measurable + debuggable.

**Consequences:**
- Phase 0 is intentionally "dumb"
- Pipeline validation is the goal, not signal quality
- Adding agents later requires only: new agent file + subscribe to events

---

## ADR-009: PaperTradingAdapter First (not Freqtrade)
**Status:** Accepted
**Date:** Phase 0, Session 2

**Problem:** Freqtrade integration requires network, configuration, and running process.
Too complex for Phase 0.

**Decision:** Phase 0 uses `PaperTradingAdapter` — simulates execution in memory.

**Reason:** Pipeline validation doesn't need real execution.
Freqtrade complexity deferred until pipeline is proven stable.

**Consequences:**
- Phase 0 tests run with zero external dependencies
- Freqtrade adapter = implement `TradingAdapterInterface`, swap in container
- Paper orders are stored in memory (inspectable in tests)

---

## ADR-010: Events Must Be JSON-Serializable from Day 1
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Future migration from in-memory AsyncIO bus to Redis Streams / NATS requires serializable events.

**Decision:** `MonsterEvent.payload` must contain only JSON-safe types.
No Python objects, no datetime instances, no UUIDs — only `str`, `int`, `float`, `bool`, `dict`, `list`.

**Reason:** If events are not serializable from day 1, migration will require rewriting every event publisher.

**Consequences:**
- UUIDs are serialized as strings (`str(uuid)`)
- datetimes are serialized as ISO 8601 strings (`.isoformat()`)
- Deserializers (e.g., `_intent_from_dict`) required in each consumer module

---

## ADR-011: trace_id Propagates Through Entire Pipeline
**Status:** Accepted
**Date:** Phase 0, Session 2

**Problem:** Async event-driven systems are hard to debug without correlation.

**Decision:** `trace_id` is generated once at the first event in a pipeline chain.
Every downstream event copies the same `trace_id`.

**Reason:** Full pipeline traceability. One `trace_id` = one market opportunity, all the way from tick to execution.

**Consequences:**
- Every log entry includes `trace_id`
- Filtering logs by `trace_id` shows the complete lifecycle of any signal
- `trace_id` is in `MonsterEvent` — automatically available to all handlers

---

## ADR-012: Skeleton First, Intelligence Later
**Status:** Accepted
**Date:** Phase 0, Session 1

**Problem:** Risk of building AI features before the pipeline architecture is stable.

**Decision:** Build the full module skeleton and communication flow first.
Add intelligence (LLMs, ML, advanced strategies) only after pipeline is proven.

**Reason:** Intelligence built on unstable architecture requires rewriting the architecture.
Architecture built without intelligence is easy to enhance.

**Consequences:**
- Phase 0 strategy is intentionally simple (moving average)
- LLM calls are placeholders until pipeline is stable
- Architecture decisions are not influenced by AI feature requirements
