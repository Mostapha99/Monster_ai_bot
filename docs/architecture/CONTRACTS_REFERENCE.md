# Contracts Reference — Monster AI Bot

## Source: `contracts/`
## Rule: This package has zero external dependencies. It imports Python stdlib only.

---

## Enums (`contracts/enums.py`)

```python
class SystemMode(Enum):
    LIVE        # real execution
    PAPER       # simulated execution, real clock
    REPLAY      # historical, deterministic clock, no execution
    MAINTENANCE # no trading, monitoring only
    SAFE_MODE   # emergency — close-only, no new trades

class EventPriority(int, Enum):
    NORMAL   = 1  # standard pipeline flow
    HIGH     = 2  # failures, rejections
    CRITICAL = 3  # kill switch, risk alerts — processed immediately

class TradeDirection(str, Enum):
    LONG  = "LONG"
    SHORT = "SHORT"

class HealthStatus(str, Enum):
    HEALTHY   # all blocking modules running, latency normal
    DEGRADED  # non-blocking module down, system continues
    CRITICAL  # approaching SAFE_MODE threshold
    OFFLINE   # system stopped

class ExecutionStatus(str, Enum):
    PLACED     # real order placed on exchange
    FAILED     # all retries exhausted
    DUPLICATE  # idempotency check rejected it
    SIMULATED  # paper trading mode
```

---

## Domain Models (`contracts/models.py`)

### MonsterEvent
```python
@dataclass(frozen=True)
class MonsterEvent:
    type:      str
    source:    str
    timestamp: datetime      # always from SystemClock
    payload:   dict          # must be JSON-serializable
    id:        UUID
    trace_id:  UUID          # propagated through pipeline
    priority:  EventPriority
    memory:    bool          # True = persist to Memory System
```

### MarketTick
```python
@dataclass(frozen=True)
class MarketTick:
    symbol:    str
    price:     float
    volume:    float
    timestamp: datetime
```

### TradeSignal
```python
@dataclass(frozen=True)
class TradeSignal:
    signal_id:   UUID
    symbol:      str
    direction:   TradeDirection
    confidence:  float          # 0.0 – 1.0, validated
    strategy_id: str
    timeframe:   str
    reason:      str
    timestamp:   datetime
```
**Rule:** `confidence` must be `0.0 ≤ x ≤ 1.0` — raises `ValueError` otherwise.

### ExecutableIntent
```python
@dataclass(frozen=True)
class ExecutableIntent:
    intent_id:     UUID
    signal_id:     UUID
    symbol:        str
    direction:     TradeDirection
    proposed_size: float        # reference price in Phase 0
    confidence:    float
    reason:        str
    timestamp:     datetime
```

### ExecutableTrade
```python
@dataclass(frozen=True)
class ExecutableTrade:
    execution_id:     UUID
    intent_id:        UUID
    symbol:           str
    direction:        TradeDirection
    size:             float
    stop_loss:        float
    take_profit:      float
    timestamp:        datetime
    idempotency_key:  str        # format: {symbol}-{intent_id}-{YYYYMMDDHHmm}
    leverage:         float = 1.0
```

### OrderResult
```python
@dataclass(frozen=True)
class OrderResult:
    execution_id:      UUID
    status:            ExecutionStatus
    timestamp:         datetime
    order_id:          str
    exchange_response: dict
    error:             str | None
```

---

## Error Taxonomy (`contracts/errors.py`)

| Error | Code | Recoverable | When |
|---|---|---|---|
| `ValidationError` | VALIDATION_ERROR | ❌ | Bad payload or schema |
| `RiskViolationError` | RISK_VIOLATION | ❌ | Risk Engine rejects — no retry |
| `AdapterUnavailableError` | ADAPTER_UNAVAILABLE | ✅ | Adapter is down |
| `AdapterTimeoutError` | ADAPTER_TIMEOUT | ✅ | Response too slow |
| `EventSerializationError` | EVENT_SERIALIZATION_ERROR | ❌ | Event not JSON-safe |
| `MemoryUnavailableError` | MEMORY_UNAVAILABLE | ❌ | Decision Engine must reject |
| `DuplicateExecutionError` | DUPLICATE_EXECUTION | ❌ | Same idempotency_key twice |

**Rule:**
- `recoverable = True` → retry with backoff, then alert
- `recoverable = False` → log + alert immediately, NO retry

---

## Clock Interface (`contracts/clock.py`)

```python
class SystemClock(ABC):
    def now(self) -> datetime: ...

class LiveClock(SystemClock):
    # Returns datetime.now(timezone.utc)
    # Used in: LIVE, PAPER, MAINTENANCE, SAFE_MODE

class ReplayClock(SystemClock):
    # Deterministic. Manually advanced.
    # Used in: REPLAY mode, ALL unit tests, ALL integration tests
    def advance(self, seconds: int) -> None: ...
```

**Rule: No module calls `datetime.now()` directly. Ever. Use `self._clock.now()`.**

---

## Idempotency Rules

Every `ExecutableTrade` requires:
```python
idempotency_key = f"{symbol}-{intent_id}-{timestamp.strftime('%Y%m%d%H%M')}"
```

Execution Engine flow:
1. Receive `executable_trade_event`
2. Call `idempotency.check_and_register(trade)`
3. `DuplicateExecutionError` → drop silently, log
4. No exception → call adapter
5. Register key **only after** exchange confirmation

Key TTL: 24 hours (Phase 0: in-memory set, no TTL — acceptable for MVP).

---

## Event Priority Rules

| Priority | Events | Behavior |
|---|---|---|
| `CRITICAL = 3` | `kill_switch_event`, `risk_alert_event`, `system_health_critical` | Awaited immediately, interrupts queue |
| `HIGH = 2` | `execution_order_failed_event`, `memory_unavailable_event`, `risk_rejected_event`, `decision_rejected_event` | Processed before NORMAL |
| `NORMAL = 1` | All pipeline events (tick → signal → intent → trade → execution) | Standard async concurrent handling |

**Rule: No NORMAL event ever interrupts a CRITICAL event.**
