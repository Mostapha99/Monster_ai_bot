from abc import ABC, abstractmethod
from contracts.models import ExecutableTrade, OrderResult


class TradingAdapterInterface(ABC):
    """
    Every trading adapter must implement this interface.
    Core never imports concrete adapters directly.
    """

    @abstractmethod
    async def place_order(self, trade: ExecutableTrade) -> OrderResult: ...

    @abstractmethod
    async def health_check(self) -> bool: ...

    @abstractmethod
    def adapter_name(self) -> str: ...
