from __future__ import annotations
from config.schema import MonsterConfig
from contracts.clock import LiveClock, ReplayClock, SystemClock
from contracts.enums import SystemMode
from core.event_bus import EventBus
from core.idempotency_service import IdempotencyService
from core.risk_engine import RiskEngine, RiskConfig
from core.decision_engine import DecisionEngine
from core.execution_engine import ExecutionEngine
from core.health_monitor import HealthMonitor
from agents.trading_agent import TradingAgent
from adapters.interfaces.trading_adapter import TradingAdapterInterface
from adapters.paper_trading_adapter import PaperTradingAdapter
from memory.memory_system import MemorySystem
from observability.metrics import Metrics
from portfolio.portfolio_state import PortfolioState
from strategies.ema_cross import EmaCrossStrategy
from strategies.registry import build_default_registry
from contracts.signal_policy import SignalAggregationPolicy


class Container:
    """
    Composition root — the ONLY place that builds and wires dependencies.
    No module builds its own dependencies — they receive them here.

    Build order (dependency-safe):
      1. Clock
      2. Event Bus + Metrics + Memory + Idempotency
      3. Portfolio State
      4. Adapters (via interfaces only)
      5. Core modules: Risk → Decision → Execution
      6. Agents
      7. Health Monitor (registers after modules exist)
    """

    def __init__(self, config: MonsterConfig) -> None:
        self.config = config
        self._build()

    def _build(self) -> None:
        # 1. Clock — first, everything depends on it
        self.clock: SystemClock = (
            ReplayClock.__new__(ReplayClock)
            if self.config.system.mode == SystemMode.REPLAY
            else LiveClock()
        )

        # 2. Infrastructure
        self.event_bus   = EventBus()
        self.metrics     = Metrics()
        self.memory      = MemorySystem(event_bus=self.event_bus)
        self.idempotency = IdempotencyService()

        # 3. Portfolio State — single source of truth
        self.portfolio = PortfolioState(
            clock=self.clock,
            initial_cash=self.config.risk.portfolio_value,
            max_position_pct=self.config.risk.max_position_pct,
            max_daily_loss_pct=self.config.risk.max_daily_loss_pct,
            max_open_trades=self.config.risk.max_open_trades,
            cooldown_min=self.config.risk.cooldown_after_loss_min,
        )

        # 4. Adapters — always via interface, never concrete class in core
        self.trading_adapter: TradingAdapterInterface = self._build_trading_adapter()

        # 5. Core modules (Risk before Decision before Execution)
        risk_cfg = RiskConfig(
            max_position_pct=self.config.risk.max_position_pct,
            max_daily_loss_pct=self.config.risk.max_daily_loss_pct,
            max_open_trades=self.config.risk.max_open_trades,
            min_confidence=self.config.risk.min_confidence,
            portfolio_value=self.config.risk.portfolio_value,
            cooldown_after_loss_min=self.config.risk.cooldown_after_loss_min,
        )
        self.risk_engine = RiskEngine(
            event_bus=self.event_bus,
            clock=self.clock,
            config=risk_cfg,
            metrics=self.metrics,
            portfolio=self.portfolio,
        )
        self.decision_engine = DecisionEngine(
            event_bus=self.event_bus,
            clock=self.clock,
            metrics=self.metrics,
        )
        self.execution_engine = ExecutionEngine(
            event_bus=self.event_bus,
            adapter=self.trading_adapter,
            idempotency=self.idempotency,
            clock=self.clock,
            metrics=self.metrics,
        )

        # 6. Agents — strategy loaded from registry by config strategy_id
        self.registry = build_default_registry()
        self.strategy = self.registry.build(
            self.config.trading_agent.strategy_id,
            window=self.config.trading_agent.ema_window,
        )
        self.trading_agent = TradingAgent(
            event_bus=self.event_bus,
            clock=self.clock,
            strategy=self.strategy,
            policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE,
        )

        # 7. Health Monitor — registers after all modules exist
        self.health_monitor = HealthMonitor(
            event_bus=self.event_bus,
            clock=self.clock,
            metrics=self.metrics,
            check_interval_sec=self.config.health.check_interval_sec,
        )

    def _build_trading_adapter(self) -> TradingAdapterInterface:
        """Phase 2: swap PaperTradingAdapter → FreqtradeAdapter for LIVE mode."""
        return PaperTradingAdapter(clock=self.clock)
