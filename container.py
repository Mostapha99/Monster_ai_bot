from __future__ import annotations
from config.schema import MonsterConfig
from contracts.clock import LiveClock, ReplayClock, SystemClock
from contracts.enums import SystemMode
from core.event_bus import EventBus
from core.idempotency_service import IdempotencyService
from core.risk_engine import RiskEngine, RiskConfig
from core.decision_engine import DecisionEngine
from core.execution_engine import ExecutionEngine
from agents.trading_agent import TradingAgent
from adapters.interfaces.trading_adapter import TradingAdapterInterface
from adapters.paper_trading_adapter import PaperTradingAdapter
from memory.memory_system import MemorySystem
from observability.metrics import Metrics
from core.health_monitor import HealthMonitor


class Container:
    """
    Composition root. The only place that builds and wires dependencies.
    No module builds its own dependencies — they receive them here.
    """

    def __init__(self, config: MonsterConfig) -> None:
        self.config = config
        self._build()

    def _build(self) -> None:
        # 1. Clock — first, everything depends on it
        self.clock: SystemClock = (
            ReplayClock.__new__(ReplayClock)  # placeholder; real start injected by lifecycle
            if self.config.system.mode == SystemMode.REPLAY
            else LiveClock()
        )

        # 2. Infrastructure
        self.event_bus = EventBus()
        self.memory = MemorySystem(event_bus=self.event_bus)
        self.idempotency = IdempotencyService()
        self.metrics = Metrics()
        self.health_monitor = HealthMonitor(event_bus=self.event_bus, clock=self.clock, metrics=self.metrics)

        # 3. Adapters — always via interface
        self.trading_adapter: TradingAdapterInterface = self._build_trading_adapter()

        # 4. Core modules (order matters: Risk before Decision before Execution)
        risk_cfg = RiskConfig(
            max_position_pct=self.config.risk.max_position_pct,
            max_daily_loss_pct=self.config.risk.max_daily_loss_pct,
            max_open_trades=self.config.risk.max_open_trades,
            min_confidence=self.config.risk.min_confidence,
            portfolio_value=self.config.risk.portfolio_value,
        )
        self.risk_engine = RiskEngine(
            event_bus=self.event_bus,
            clock=self.clock,
            config=risk_cfg,
            metrics=self.metrics,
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

        # 5. Agents
        self.trading_agent = TradingAgent(
            event_bus=self.event_bus,
            clock=self.clock,
        )

    def _build_trading_adapter(self) -> TradingAdapterInterface:
        # LIVE mode will plug FreqtradeAdapter here in Phase 2
        return PaperTradingAdapter(clock=self.clock)
