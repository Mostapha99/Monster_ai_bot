# Current State — Monster AI Bot
## Updated after every session. Always reflects reality.

---

## Last Updated
Session 6 — Phase 1.3 Complete (Risk Hardening + Portfolio State)

---

## ✅ Built and Working

### contracts/
- `enums.py` — SystemMode, EventPriority, TradeDirection, HealthStatus, ExecutionStatus
- `clock.py` — SystemClock interface, LiveClock, ReplayClock
- `errors.py` — Full error taxonomy (6 error types, recoverable flag)
- `models.py` — MonsterEvent, MarketTick, TradeSignal, ExecutableIntent, ExecutableTrade, OrderResult
- `__init__.py`

### core/
- `event_bus.py` — Async pub/sub, priority-aware, handler crash isolation
- `decision_engine.py` — Signal → ExecutableIntent, confidence threshold
- `risk_engine.py` — Deterministic transform + veto, rule-based
- `execution_engine.py` — Execute only, retry logic (3× backoff), idempotency check
- `idempotency_service.py` — In-memory duplicate prevention

### agents/
- `trading_agent.py` — EMA cross strategy (Phase 0), single strategy, stateless

### adapters/
- `interfaces/trading_adapter.py` — TradingAdapterInterface (ABC)
- `paper_trading_adapter.py` — Simulated execution, no real exchange

### tests/
- `tests/integration/test_full_pipeline.py` ✅ **PASSES**
  - Full end-to-end: fake tick → signal → intent → trade → paper order
  - trace_id propagation verified
  - All 5 assertions pass

### docs/architecture/
- `SYSTEM_OVERVIEW.md`
- `ARCHITECTURE_RULES.md`
- `EVENT_FLOW.md`
- `CONTRACTS_REFERENCE.md`
- `CURRENT_STATE.md` (this file)
- `TREE_SNAPSHOT.txt`

---

## ✅ Also Built (Phase 1.1 + 1.2)

### observability/
- `logger.py` — StructuredFormatter (JSON), BoundLogger, trace_id propagation
- `metrics.py` — Counters, LatencyMetric, measure() context manager, snapshot()

### core/health_monitor.py
- HEALTHY → DEGRADED → CRITICAL transitions
- Blocking module failure → CRITICAL + kill_switch_event
- 3 consecutive execution failures → CRITICAL
- risk_alert_event → CRITICAL

### replay/
- `historical_loader.py` — synthetic + JSON + CSV + list loaders
- `replay_session.py` — deterministic replay, ReplayResult, clock-controlled

### contracts/clock.py (improved)
- `advance_to()`, `snapshot()`, `from_snapshot()`
- timezone validation, tick_count tracking

### tests/
- `test_observability.py` — 18 tests
- `tests/replay/test_replay_session.py` — 11 tests
- **Total: 60 tests — all green**

## ✅ Also Built (Phase 1.3)

### portfolio/portfolio_state.py
- Single source of truth for all portfolio state
- Position registry (open/close with P&L)
- Cash tracking (decrements on open, restores on close)
- Exposure limits (max_position_pct, max_open_trades)
- Daily loss tracking → SAFE_MODE auto-activation
- Cooldown logic (clock-controlled, deterministic)
- SAFE_MODE circuit breaker (manual + auto)
- can_open_trade() returns (bool, reason) — explicit rejection reasons

### State Flow (fixed)
ExecutionEngine → execution_order_placed_event (with size/stop_loss/take_profit)
    ↓
RiskEngine._on_execution_placed() → PortfolioState.open_position()
    ↓
RiskEngine reads portfolio.can_open_trade() for next decision

### tests/integration/test_portfolio_and_risk.py — 14 tests
### tests/replay/test_replay_risk.py — 5 deterministic replay tests
### Total tests: 79 — all green

## 🔄 In Progress
Nothing currently in progress.

---

## ❌ Not Built Yet (Planned)

### Phase 1 — Next Session
- `memory/memory_system.py` — SQLite-based, event-driven writes
- `memory/schema.py` — Table definitions
- `bootstrap.py` — System startup orchestration
- `container.py` — Dependency Injection composition root
- `lifecycle_manager.py` — Startup order, graceful shutdown
- `config/loader.py` — .env + config.yaml validation
- `config/schema.py` — Pydantic config models
- `config/config.yaml` — Business rules and thresholds
- `observability/logger.py` — Structured JSON logging
- `observability/metrics.py` — Counters and latency metrics
- Unit tests for Risk Engine, Decision Engine, Execution Engine

### Phase 2
- `agents/llm_orchestrator.py`
- `adapters/ollama_adapter.py`
- `adapters/freqtrade_adapter.py`
- `core/correlation_engine.py`
- `core/health_monitor.py`
- News Intelligence module
- Basic API (FastAPI)

### Phase 3+
- Self-healing system
- Multi-agent collaboration
- Advanced memory (Vector DB)
- Dashboard UI

---

## ⚠️ Known Issues / Technical Debt

1. **stop_loss/take_profit calculation** in Risk Engine uses `proposed_size` as a price proxy.
   In Phase 0 this is acceptable (confidence value 0–1, not real price).
   Must be fixed when real market tick prices are used.

2. **Idempotency TTL** — Phase 0 uses an in-memory set with no expiry.
   Acceptable for MVP. Must migrate to Redis with 24h TTL before LIVE mode.

3. **No config.yaml yet** — Risk Engine uses hardcoded `RiskConfig` defaults.
   Must be replaced by config loader before Phase 1 is complete.

4. **No graceful shutdown** — System has no SIGTERM handler yet.
   Safe for development. Must be implemented before any LIVE deployment.

---

## Next Steps (Prioritized)

1. **Memory System** — SQLite, event-driven, async writes
2. **Config Layer** — `config.yaml` + `.env` + Pydantic validation
3. **Bootstrap + Lifecycle** — proper startup order and shutdown
4. **Unit Tests** — Risk Engine (deterministic rules), Decision Engine (threshold logic)
5. **Observability** — Structured JSON logger replacing `logging.basicConfig`

---

## Architecture Decisions Made (Permanent)

| Decision | Rationale |
|---|---|
| Modular monolith | Microservices complexity too early |
| SQLite for MVP memory | PostgreSQL + Vector DB later, after architecture stabilizes |
| PaperTradingAdapter first | Freqtrade integration complexity deferred to Phase 2 |
| Single Trading Agent | One working flow before multi-agent complexity |
| ReplayClock in all tests | Deterministic, reproducible, no wall-clock dependency |
| Risk Engine = Core Module (not Agent) | Deterministic rules, not autonomous reasoning |
| LLMs = advisory only | Safety boundary, no direct execution |
