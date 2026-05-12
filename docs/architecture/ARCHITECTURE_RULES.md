# Architecture Rules — Monster AI Bot

## These rules are PERMANENT.
## They do not change unless there is a strong written justification.

---

## 1. Import Boundaries

```
contracts/     → imports Python stdlib ONLY
config/        → imports contracts only
memory/        → imports contracts only
observability/ → imports contracts only
adapters/      → imports contracts + adapters/interfaces only
core/          → imports contracts + config + observability + adapter interfaces
agents/        → imports contracts + adapter interfaces + observability
api/           → imports contracts + observability (via Event Bus only)
bootstrap/     → imports everything (composition root — here only)
```

### Forbidden imports — never, under any circumstances:
```
❌ core/ → any concrete adapter class
❌ core/ → agents/
❌ agents/ → memory/ (directly)
❌ agents/ → core/ (directly)
❌ agents/ → any concrete adapter class
❌ execution_engine → decision_engine (directly)
❌ contracts/ → anything outside stdlib
❌ any module → datetime.now() (use SystemClock)
```

**The arrow always points toward `contracts/`. Never the reverse.**

---

## 2. Dependency Rules

### Who depends on what:

```
EventBus          ← no dependencies (starts first)
MemorySystem      ← EventBus
RiskEngine        ← EventBus, Config
DecisionEngine    ← EventBus, MemorySystem, Config
IdempotencyService← (stateless, no dependencies)
ExecutionEngine   ← EventBus, TradingAdapterInterface, IdempotencyService
CorrelationEngine ← EventBus, SystemClock
LLMOrchestrator   ← LLMAdapterInterface, EventBus
TradingAgent      ← EventBus, LLMOrchestrator, SystemClock
AgentManager      ← EventBus, TradingAgent
HealthMonitor     ← EventBus, SystemClock, all modules (read-only)
```

### Forbidden dependencies:
```
❌ ExecutionEngine → DecisionEngine
❌ TradingAgent → MemorySystem (direct)
❌ TradingAgent → RiskEngine (direct)
❌ Any module → datetime.now() (direct)
❌ Any module → another module without EventBus
❌ Core → any Adapter (direct, not via Interface)
```

---

## 3. Event-Driven Rules

- **Every** action, analysis, and decision flows through the Event Bus
- Modules **never call each other directly** — only publish/subscribe to events
- Every `MonsterEvent` must be **JSON-serializable** (future replay support)
- `trace_id` propagates from the first event to the last in every pipeline chain
- CRITICAL priority events are awaited immediately — nothing skips them

### Ownership of Source of Truth:

| What | Owner | Who cannot touch it |
|---|---|---|
| Final decision | Decision Engine | Risk, Agents, LLMs |
| Veto/transform power | Risk Engine | Everyone |
| Execution | Execution Engine | Core, Agents, LLMs |
| Memory & context | Memory System | Everyone (write via events only) |
| Time | SystemClock | No module calls `datetime.now()` directly |
| Event routing | Event Bus | No business logic inside it |

---

## 4. LLM Safety Rules

LLMs (Ollama, OpenAI, DeepSeek, etc.) are **advisory only**.

They may:
- Analyze
- Explain
- Suggest
- Summarize

They must NEVER:
- Execute trade orders directly
- Bypass risk management
- Make a final decision alone
- Communicate outside the LLM Orchestrator

Any LLM output goes: `LLM → LLMOrchestrator → Agent → Event Bus → Decision Engine`

---

## 5. Risk Engine Rules

Risk Engine is a **Core System Module** — not an Agent.

It is:
- Deterministic
- Rule-based
- Strict
- Predictable

It is NOT:
- Autonomous reasoning
- AI-powered
- Skippable

**If Risk Engine is down → system enters SAFE_MODE. No exceptions.**

---

## 6. Agent Isolation Rules

Every Agent must:
- Be stateless between events
- Never write to the database directly
- Never communicate with another Agent directly
- Communicate only via Event Bus

Violation = distributed spaghetti. Non-negotiable.

---

## 7. Idempotency Rules

Every `ExecutableTrade` must have:
- A unique `execution_id` (UUID)
- A unique `idempotency_key` (format: `{symbol}-{intent_id}-{YYYYMMDDHHmm}`)

Execution Engine checks idempotency **before** calling the adapter.
`DuplicateExecutionError` → drop silently + log. No crash.

---

## 8. Failure Philosophy

```
recoverable = True  → retry with backoff, then alert
recoverable = False → log + alert immediately, NO retry
Default behavior    → reject/alert, NEVER guess
```

Risk Engine failure → reject (fail-safe, never fail-open).
Memory unavailable → Decision Engine rejects (never operates blind).
Adapter down → alert + degraded mode (not full crash).

---

## 9. System Mode Constraints

| Mode | Execution | Clock | Memory Writes |
|---|---|---|---|
| LIVE | real | system | yes |
| PAPER | simulated | system | yes |
| REPLAY | disabled | deterministic | no |
| MAINTENANCE | disabled | system | yes |
| SAFE_MODE | close-only | system | yes |

Mode is read from Config only. No module changes it directly.
Mode change = system event via Event Bus.

---

## 10. Clock Authority

**One rule: no module calls `datetime.now()` directly. Ever.**

All modules receive a `SystemClock` instance via Dependency Injection.

```python
# ❌ WRONG
timestamp = datetime.now()

# ✅ CORRECT
timestamp = self._clock.now()
```

`LiveClock` in production. `ReplayClock` in all tests.
