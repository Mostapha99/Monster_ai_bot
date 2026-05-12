# Event Flow — Monster AI Bot

## The Official Pipeline

```
Exchange / Data Feed
        ↓
market_tick_received_event          [NORMAL priority]
        ↓ Event Bus
Trading Agent
  - warms up with EMA window
  - analyzes price vs moving average
  - self-filters: confidence < 0.65 → drops silently
        ↓
trade_signal_generated_event        [NORMAL priority, memory: True]
        ↓ Event Bus
Decision Engine
  - checks confidence threshold
  - rejects → decision_rejected_event
  - approves → builds ExecutableIntent
        ↓
executable_intent_event             [NORMAL priority, memory: True]
        ↓ Event Bus
Risk Engine
  - checks max_open_trades
  - checks daily_loss_limit
  - checks confidence minimum
  - transforms: adjusts size, stop_loss, take_profit
  - rejects → risk_rejected_event
  - approves → builds ExecutableTrade
        ↓
executable_trade_event              [NORMAL priority, memory: True]
        ↓ Event Bus
Execution Engine
  - checks idempotency_key (duplicate? → drop)
  - calls TradingAdapterInterface.place_order()
  - retry: max 3 × exponential backoff
  - success → execution_order_placed_event
  - failure → execution_order_failed_event
        ↓
execution_order_placed_event        [NORMAL priority, memory: True]
        ↓ Event Bus
Memory System (planned) + Dashboard (planned)
```

---

## Rejection Paths

```
Decision Engine rejects:
  → decision_rejected_event         [HIGH priority, memory: True]

Risk Engine rejects:
  → risk_rejected_event             [HIGH priority, memory: True]

Execution fails (after retries):
  → execution_order_failed_event    [HIGH priority, memory: True]

Duplicate detected:
  → DuplicateExecutionError (internal, logged only)
```

---

## Emergency Path

```
Any module detects critical condition:
  → risk_alert_event                [CRITICAL priority]
  → kill_switch_event               [CRITICAL priority]
        ↓
Event Bus processes immediately (skips queue)
        ↓
System enters SAFE_MODE
        ↓
Graceful Shutdown sequence begins
```

---

## Official Event Names

### Market Events
| Event | Source | Priority |
|---|---|---|
| `market_tick_received_event` | Data Feed / Test Harness | NORMAL |
| `correlation_signal_event` | Correlation Engine | NORMAL |
| `whale_activity_detected_event` | Whale Engine *(placeholder)* | NORMAL |

### Signal Events
| Event | Source | Priority |
|---|---|---|
| `trade_signal_generated_event` | Trading Agent | NORMAL |

### Decision Events
| Event | Source | Priority |
|---|---|---|
| `executable_intent_event` | Decision Engine | NORMAL |
| `decision_rejected_event` | Decision Engine | HIGH |

### Risk Events
| Event | Source | Priority |
|---|---|---|
| `executable_trade_event` | Risk Engine | NORMAL |
| `risk_rejected_event` | Risk Engine | HIGH |
| `risk_alert_event` | Risk Engine | CRITICAL |

### Execution Events
| Event | Source | Priority |
|---|---|---|
| `execution_order_placed_event` | Execution Engine | NORMAL |
| `execution_order_failed_event` | Execution Engine | HIGH |

### System Events
| Event | Source | Priority |
|---|---|---|
| `kill_switch_event` | Any module / External | CRITICAL |
| `system_health_checked_event` | Health Monitor | NORMAL |
| `system_ready_event` | Lifecycle Manager | HIGH |
| `system_shutdown_event` | Lifecycle Manager | CRITICAL |

### Memory Events
| Event | Source | Priority |
|---|---|---|
| `memory_context_requested_event` | Decision Engine | NORMAL |
| `memory_context_delivered_event` | Memory System | NORMAL |
| `learning_feedback_received_event` | Any module | NORMAL |

---

## trace_id Propagation Rule

`trace_id` is generated **once** at the first event and propagates unchanged to the end:

```
market_tick_received_event     trace_id: abc-123  ← born here
trade_signal_generated_event   trace_id: abc-123  ← copied
executable_intent_event        trace_id: abc-123  ← copied
executable_trade_event         trace_id: abc-123  ← copied
execution_order_placed_event   trace_id: abc-123  ← arrives here
```

Every log entry includes `trace_id` — this enables full pipeline tracing.

---

## MonsterEvent Contract

```python
@dataclass(frozen=True)
class MonsterEvent:
    type:      str           # from official event names above
    source:    str           # module name
    timestamp: datetime      # from SystemClock — never datetime.now()
    payload:   dict          # JSON-serializable only
    id:        UUID          # unique per event
    trace_id:  UUID          # propagated from pipeline start
    priority:  EventPriority # NORMAL=1, HIGH=2, CRITICAL=3
    memory:    bool          # True = Memory System persists this event
```
