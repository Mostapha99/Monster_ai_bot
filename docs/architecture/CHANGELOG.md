
## [0.6.0] — Phase 1.3 — Risk Hardening

### Added
- `portfolio/portfolio_state.py` — single source of truth for positions, cash, exposure, cooldown, SAFE_MODE
- `RiskEngine._on_execution_placed()` — registers position in portfolio on confirmation
- `execution_order_placed_event` — now includes size/stop_loss/take_profit (required for portfolio tracking)
- `tests/integration/test_portfolio_and_risk.py` — 14 tests
- `tests/replay/test_replay_risk.py` — 5 deterministic replay tests

### Fixed
- ExecutionEngine payload was missing size/stop_loss/take_profit — portfolio couldn't track positions
- RiskEngine._on_execution_placed() was a no-op — now opens position in PortfolioState

### Verified
- State flow: ExecutionEngine → PortfolioState → RiskEngine (no duplicated state)
- Exposure limit blocks second trade when max_open_trades=1
- SAFE_MODE activates automatically at daily loss limit
- Cooldown expires deterministically (clock-controlled)
- Triple replay produces identical portfolio snapshots


## [0.4.0] — Phase 1.1 — Observability

### Added
- `observability/logger.py` — StructuredFormatter (JSON), BoundLogger, trace_id propagation, setup_logging()
- `observability/metrics.py` — Counter, LatencyMetric, Metrics, MetricName registry, measure() context manager
- `core/health_monitor.py` — periodic checks, HEALTHY/DEGRADED/CRITICAL/OFFLINE, kill_switch on CRITICAL
- Metrics injected into DecisionEngine, RiskEngine, ExecutionEngine
- HealthMonitor wired in Container + Lifecycle
- `tests/integration/test_observability.py` — 18 tests

## [0.5.0] — Phase 1.2 — Replay + Determinism

### Added
- `contracts/clock.py` — ReplayClock improved: advance_to(), snapshot(), from_snapshot(), timezone validation
- `replay/historical_loader.py` — HistoricalLoader: synthetic, JSON, CSV, list sources
- `replay/replay_session.py` — ReplaySession: deterministic, ReplayResult, clock-controlled time
- `tests/replay/test_replay_session.py` — 11 tests (determinism verified across 3 identical runs)

### Verified
- Same input → identical ReplayResult across 3 independent runs
- ReplayClock.advance_to() rejects past timestamps
- Naive datetime rejected (timezone required)
- LiveClock rejected by ReplaySession

# Changelog — Monster AI Bot

## Format
Each entry: What changed, why, and what it affects.
Versions follow: `Phase.Session.Fix` (e.g. `0.2.1`)

---

## [0.1.0] — Phase 0, Session 1 — Architecture & Planning

### Established
- Full architecture design: Event-Driven + Adapter Pattern + Modular Monolith
- Module specs (B1): 8 modules with contracts, event flows, failure modes
- Contracts layer (B2): typed models, error taxonomy, event priorities, idempotency rules, system modes, clock authority
- Operational architecture (B3): startup order, graceful shutdown, health system, observability, config hierarchy, dependency graph
- Folder topology (C): lean structure, import boundaries, DI layout, test topology, config loading strategy, package rules

### Decisions Made
- See DECISIONS.md: ADR-001 through ADR-012

---

## [0.2.0] — Phase 0, Session 2 — Walking Skeleton

### Added
- `contracts/enums.py` — SystemMode, EventPriority, TradeDirection, HealthStatus, ExecutionStatus
- `contracts/clock.py` — SystemClock interface, LiveClock, ReplayClock
- `contracts/errors.py` — 6-type error taxonomy with `recoverable` flag
- `contracts/models.py` — MonsterEvent, MarketTick, TradeSignal, ExecutableIntent, ExecutableTrade, OrderResult
- `core/event_bus.py` — Async pub/sub, priority-aware, handler crash isolation
- `core/decision_engine.py` — TradeSignal → ExecutableIntent, confidence threshold
- `core/risk_engine.py` — Deterministic transform + veto, rule-based, no AI
- `core/execution_engine.py` — Execute only, 3× retry with exponential backoff
- `core/idempotency_service.py` — In-memory duplicate prevention
- `agents/trading_agent.py` — EMA cross strategy, single strategy, stateless
- `adapters/interfaces/trading_adapter.py` — TradingAdapterInterface (ABC)
- `adapters/paper_trading_adapter.py` — Simulated execution, no real exchange
- `tests/integration/test_full_pipeline.py` — Full end-to-end pipeline test ✅
- `docs/architecture/` — SYSTEM_OVERVIEW, ARCHITECTURE_RULES, EVENT_FLOW, CONTRACTS_REFERENCE, CURRENT_STATE, TREE_SNAPSHOT

### Verified
- Full pipeline passes: `market_tick → signal → intent → trade → paper_order`
- `trace_id` propagates correctly from tick to final execution event
- handler crash in EventBus does not propagate to other handlers

### Known Issues Added
- `stop_loss/take_profit` uses `proposed_size` (confidence, 0–1) as price proxy — not real price
- Idempotency has no TTL — acceptable for Phase 0, must fix before LIVE
- No `config.yaml` yet — Risk Engine uses hardcoded defaults

---

## [Unreleased] — Phase 1 — Planned

### To Add
- Memory System (SQLite, event-driven writes)
- Config layer (`.env` + `config.yaml` + Pydantic validation)
- Bootstrap + Lifecycle Manager (startup order, graceful shutdown)
- Structured JSON logger (replace `logging.basicConfig`)
- Metrics (counters + latency)
- Unit tests: Risk Engine, Decision Engine, Execution Engine
- `requirements.txt`, `.env.example`

## [0.7.0] — Phase 2.1 — Strategy System Extraction

### Added
- `strategies/base_strategy.py` — BaseStrategy ABC + StrategySignal (frozen, validated)
- `strategies/ema_cross.py` — EmaCrossStrategy extracted from TradingAgent
- `agents/trading_agent.py` — refactored: accepts BaseStrategy via DI, zero strategy logic
- `container.py` — EmaCrossStrategy built and injected into TradingAgent
- `tests/unit/test_strategies.py` — 18 functional tests
- `tests/unit/test_strategy_contracts.py` — 12 architectural/contract tests

### Architecture
- Agent = orchestration only
- Strategy = pure decision logic (no EventBus, no adapters, no async)
- Any BaseStrategy implementation works with TradingAgent (polymorphism verified by test)

### Contract Enforcement (AST-based)
- Strategies must not import: event_bus, adapters, memory, portfolio, logging, asyncio
- analyze() must be synchronous
- StrategySignal is frozen (immutable)
- Triple replay produces identical signals


## [0.9.0] — Phase 2.3 — Multi-Strategy Orchestration

### Added
- `contracts/signal_policy.py` — SignalAggregationPolicy (5 policies), AggregatedSignal, AggregationResult
- `contracts/strategy_failure.py` — SKIP_FAILED policy contract, StrategyFailureRecord (frozen), AnalysisOutcome
- `strategies/aggregator.py` — SignalAggregator: deterministic, stateless, input-order independent
- `agents/trading_agent.py` — multi-strategy support (strategy= or strategies=), SKIP_FAILED isolation
- `scripts/pre_release_check.sh` — 13 automated checks before every release
- `tests/unit/test_signal_aggregation.py` — 22 tests (all 5 policies + determinism)
- `tests/unit/test_orchestration.py` — 13 tests (ordering, conflicts, payload, replay)
- `tests/regression/test_orchestration_contracts.py` — 9 regression tests
- `tests/regression/test_strategy_exception_isolation.py` — 11 tests (SKIP_FAILED)

### Architecture
- Strategies sorted by strategy_id before analysis — never rely on caller order
- SignalAggregator is pure/stateless — no mutable history
- Aggregator called only after ALL strategies complete — no partial state
- strategy_failure_event: HIGH priority, memory=True, full audit trail
- RiskEngine still receives ONE TradeSignal — downstream unchanged

### Frozen Decisions
- Exception policy: SKIP_FAILED (not FAIL_FAST, not SAFE_MODE)
- Deterministic: same crash + same tick = same StrategyFailureRecord
- Never silently swallow exceptions — full traceback logged always

