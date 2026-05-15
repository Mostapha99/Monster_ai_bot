from __future__ import annotations
from pydantic import BaseModel, Field, field_validator
from contracts.enums import SystemMode


class RiskConfig(BaseModel):
    max_position_pct: float = Field(0.02, gt=0, le=0.1)
    max_daily_loss_pct: float = Field(0.05, gt=0, le=0.5)
    max_open_trades: int = Field(3, ge=0, le=20)   # 0 allowed: SAFE_MODE
    min_confidence: float = Field(0.65, ge=0.5, le=1.0)
    portfolio_value: float = Field(1000.0, gt=0)
    cooldown_after_loss_min: int = Field(30, ge=0)


class ExecutionConfig(BaseModel):
    order_timeout_sec: int = Field(10, ge=1)
    max_retries: int = Field(3, ge=0, le=10)        # 0 allowed: REPLAY mode
    retry_backoff_sec: int = Field(2, ge=1)


class TradingAgentConfig(BaseModel):
    strategy_id: str = "ema_cross_v1"
    timeframe: str = "1m"
    ema_window: int = Field(5, ge=2, le=200)


class HealthConfig(BaseModel):
    check_interval_sec: int = Field(30, ge=5)
    execution_latency_warn_ms: float = Field(500.0, gt=0)


class SystemConfig(BaseModel):
    mode: SystemMode = SystemMode.PAPER
    log_level: str = Field("INFO", pattern="^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")


class MonsterConfig(BaseModel):
    system: SystemConfig = Field(default_factory=SystemConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    trading_agent: TradingAgentConfig = Field(default_factory=TradingAgentConfig)
    health: HealthConfig = Field(default_factory=HealthConfig)
