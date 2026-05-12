from enum import Enum


class SystemMode(Enum):
    LIVE        = "LIVE"
    PAPER       = "PAPER"
    REPLAY      = "REPLAY"
    MAINTENANCE = "MAINTENANCE"
    SAFE_MODE   = "SAFE_MODE"


class EventPriority(int, Enum):
    NORMAL   = 1
    HIGH     = 2
    CRITICAL = 3


class TradeDirection(str, Enum):
    LONG  = "LONG"
    SHORT = "SHORT"


class HealthStatus(str, Enum):
    HEALTHY  = "HEALTHY"
    DEGRADED = "DEGRADED"
    CRITICAL = "CRITICAL"
    OFFLINE  = "OFFLINE"


class ExecutionStatus(str, Enum):
    PLACED    = "PLACED"
    FAILED    = "FAILED"
    DUPLICATE = "DUPLICATE"
    SIMULATED = "SIMULATED"
