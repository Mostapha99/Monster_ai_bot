# Monster AI Bot — System Overview

## What This Project Is

Monster AI Bot is **not** a trading bot.
It is an **AI Trading Intelligence System** — a central control hub capable of:

- Smart crypto trading
- Market and news analysis
- Informed decision-making
- Code review and repair
- Task and system management
- Gradual learning and expansion

The project is designed to be a **professional AI core, extensible for years**.

---

## Core Philosophy

| Principle | Meaning |
|---|---|
| **Event-Driven** | Every action, analysis, and decision flows through the Event Bus |
| **Adapter Pattern** | All external tools (Freqtrade, Ollama, exchanges) are adapters behind interfaces |
| **Skeleton First** | Structure and boundaries before intelligence |
| **MVP First** | One working flow before adding features |
| **Local AI First** | Runs on VPS or local machine before cloud |
| **Modular Monolith** | Single repo, single process, single DB — until it earns the right to scale |

---

## Module Roles

### `contracts/`
The foundation. Zero external dependencies.
Defines: events, models, enums, errors, clock interface.
**Nothing imports from outside this package.**

### `core/event_bus.py`
The heart of the system. Routes events between all modules.
Owns: routing only. Zero business logic.
Evolution: AsyncIO → Redis Streams → NATS

### `core/decision_engine.py`
Receives `trade_signal_generated_event` → proposes `ExecutableIntent`.
Owns: **intent only** — not the final trade.
Rejects signals below confidence threshold automatically.

### `core/risk_engine.py`
Receives `ExecutableIntent` → transforms into `ExecutableTrade` or rejects.
**Deterministic. Rule-based. No AI reasoning.**
Owns: transform + veto power. Can kill any trade.

### `core/execution_engine.py`
Executes only. Zero thinking. Zero decision.
Accepts events **from Risk Engine only**.
Retry logic: max 3 attempts with exponential backoff.

### `core/idempotency_service.py`
Prevents duplicate order execution.
Every `ExecutableTrade` must have a unique `idempotency_key`.

### `agents/trading_agent.py`
Phase 0: single strategy (EMA cross), deterministic.
Stateless between ticks. No direct DB access. No direct module calls.
Communicates only via Event Bus.

### `adapters/`
All external integrations. Always behind interfaces.
Phase 0: `PaperTradingAdapter` only.
Future: `FreqtradeAdapter`, `OllamaAdapter`, `OpenAIAdapter`.

### `memory/` *(planned — Phase 1)*
Single source of truth for all historical state and context.
No module writes to it directly — only via events tagged `memory: True`.

---

## What This System Is NOT

- Not a script
- Not a Freqtrade plugin
- Not a ChatBot wrapper
- Not a microservices cluster (yet)

Freqtrade is an **execution adapter**.
LLMs are **advisory only**.
The Event Bus is the **real brain**.

---

## Development Phases

| Phase | Focus |
|---|---|
| **Phase 0** ✅ | Walking skeleton — full pipeline, paper trading |
| **Phase 1** | Memory system, bootstrap/lifecycle, unit tests |
| **Phase 2** | News intelligence, risk AI, strategy system |
| **Phase 3** | Self-healing, multi-agent collaboration |
| **Phase 4** | Code auditor, Android integration |
| **Phase 5** | Advanced AI ecosystem, plugin marketplace |
