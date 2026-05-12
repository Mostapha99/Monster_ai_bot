class MonsterBaseError(Exception):
    code: str
    recoverable: bool

    def __init__(self, message: str, context: dict | None = None):
        self.message = message
        self.context = context or {}
        super().__init__(message)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(code={self.code}, message={self.message})"


# ── Validation ────────────────────────────────────────────────────────────────
class ValidationError(MonsterBaseError):
    code = "VALIDATION_ERROR"
    recoverable = False


# ── Risk ──────────────────────────────────────────────────────────────────────
class RiskViolationError(MonsterBaseError):
    """Risk Engine rejected the trade. No retry."""
    code = "RISK_VIOLATION"
    recoverable = False


# ── Adapters ──────────────────────────────────────────────────────────────────
class AdapterUnavailableError(MonsterBaseError):
    """Adapter is down. Retry is possible."""
    code = "ADAPTER_UNAVAILABLE"
    recoverable = True


class AdapterTimeoutError(MonsterBaseError):
    """Adapter response too slow. Retry with backoff."""
    code = "ADAPTER_TIMEOUT"
    recoverable = True


# ── Events ────────────────────────────────────────────────────────────────────
class EventSerializationError(MonsterBaseError):
    """Event is not JSON-safe. Drop and log, never crash."""
    code = "EVENT_SERIALIZATION_ERROR"
    recoverable = False


# ── Memory ────────────────────────────────────────────────────────────────────
class MemoryUnavailableError(MonsterBaseError):
    """Memory is down. Decision Engine must reject — never guess."""
    code = "MEMORY_UNAVAILABLE"
    recoverable = False


# ── Execution ─────────────────────────────────────────────────────────────────
class DuplicateExecutionError(MonsterBaseError):
    """Same idempotency_key seen twice. Drop silently, log."""
    code = "DUPLICATE_EXECUTION"
    recoverable = False
