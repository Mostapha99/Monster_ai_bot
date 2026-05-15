from __future__ import annotations
import logging
from typing import Type

from strategies.base_strategy import BaseStrategy

log = logging.getLogger(__name__)


class StrategyRegistry:
    """
    Central registry for all available strategies.
    
    Rules:
    - Strategies registered by ID (string key)
    - Config-driven: strategy_id from config.yaml selects implementation
    - No hardcoded strategy references outside registry
    - Duplicate registration raises immediately (fail-fast)
    """

    def __init__(self) -> None:
        self._registry: dict[str, Type[BaseStrategy]] = {}

    def register(self, strategy_class: Type[BaseStrategy]) -> None:
        """Register a strategy class. Uses strategy_id() as key."""
        # Instantiate temporarily to get the ID
        instance = strategy_class()
        sid = instance.strategy_id()
        if sid in self._registry:
            raise ValueError(
                f"Strategy '{sid}' already registered. "
                f"Each strategy_id must be unique."
            )
        self._registry[sid] = strategy_class
        log.debug("strategy_registered id=%s class=%s", sid, strategy_class.__name__)

    def build(self, strategy_id: str, **kwargs) -> BaseStrategy:
        """
        Build a strategy instance by ID.
        kwargs passed to constructor (e.g. window=10).
        Raises KeyError if strategy_id not registered.
        """
        if strategy_id not in self._registry:
            available = list(self._registry.keys())
            raise KeyError(
                f"Strategy '{strategy_id}' not found. "
                f"Available: {available}"
            )
        instance = self._registry[strategy_id](**kwargs)
        log.info("strategy_built id=%s kwargs=%s", strategy_id, kwargs)
        return instance

    def available(self) -> list[str]:
        return list(self._registry.keys())

    def is_registered(self, strategy_id: str) -> bool:
        return strategy_id in self._registry


def build_default_registry() -> StrategyRegistry:
    """
    Build and return the default registry with all built-in strategies.
    This is the single place where strategies are registered.
    Adding a new strategy = add one line here.
    """
    from strategies.ema_cross import EmaCrossStrategy

    registry = StrategyRegistry()
    registry.register(EmaCrossStrategy)
    return registry
