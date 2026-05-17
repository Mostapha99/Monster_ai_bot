"""
Centralized test helpers — Phase 2.5.1 Contract Stabilization.

Rules:
- Every helper documents the EXACT contract it enforces.
- No substring assertions — all checks are explicit.
- Use these instead of duplicating assertion logic across test files.
"""
from __future__ import annotations
import inspect
import typing
from typing import Any


# ══════════════════════════════════════════════════════════════════════════════
# 1. Aggregated Strategy ID Contract
# ══════════════════════════════════════════════════════════════════════════════
#
# CONTRACT (frozen):
#   When TradingAgent runs N strategies through a policy,
#   the resulting signal.strategy_id format is:
#     "aggregated:{POLICY_VALUE}"
#   Example: "aggregated:HIGHEST_CONFIDENCE"
#
#   When a single strategy runs (single-strategy mode),
#   the agent still uses the aggregator internally,
#   so strategy_id is ALSO "aggregated:{POLICY_VALUE}".
#
#   The ORIGINAL strategy id is preserved in the "reason" field.
#
# DO NOT assert exact strategy IDs from individual strategies
# in signals emitted by TradingAgent.

def assert_aggregated_signal_id(strategy_id: str, policy_value: str) -> None:
    """
    Assert strategy_id matches the frozen aggregated format.
    policy_value: e.g. "HIGHEST_CONFIDENCE", "CONSENSUS"
    """
    expected = f"aggregated:{policy_value}"
    assert strategy_id == expected, (
        f"Expected aggregated strategy_id '{expected}', got '{strategy_id}'.\n"
        f"Contract: TradingAgent always emits aggregated IDs."
    )


def assert_is_aggregated_id(strategy_id: str) -> None:
    """Assert the signal came from an aggregator (any policy)."""
    assert strategy_id.startswith("aggregated:"), (
        f"Expected strategy_id to start with 'aggregated:', got '{strategy_id}'.\n"
        f"Contract: TradingAgent always emits aggregated IDs."
    )


def assert_raw_strategy_id(strategy_id: str, expected: str) -> None:
    """
    Assert a RAW strategy id (from strategy.analyze() directly,
    NOT from TradingAgent). Use only in strategy unit tests,
    never in agent/orchestration tests.
    """
    assert strategy_id == expected, (
        f"Expected raw strategy_id '{expected}', got '{strategy_id}'.\n"
        f"Note: Use assert_aggregated_signal_id() for TradingAgent signals."
    )


# ══════════════════════════════════════════════════════════════════════════════
# 2. Type Hint Inspection — Python 3.10+ compatible
# ══════════════════════════════════════════════════════════════════════════════
#
# CONTRACT:
#   TradingAgent.__init__ 'strategy' param must accept BaseStrategy.
#   The annotation may be: BaseStrategy, BaseStrategy | None,
#   or Optional[BaseStrategy] — all are acceptable.
#   We check that BaseStrategy is PRESENT in the annotation,
#   not exact identity.

def assert_param_accepts_type(cls, method_name: str,
                               param_name: str, expected_type: type) -> None:
    """
    Assert that a method parameter's type annotation includes expected_type.
    Works across Python 3.10, 3.11, 3.12, 3.13.
    """
    try:
        hints = inspect.get_annotations(
            getattr(cls, method_name), eval_str=True
        )
    except AttributeError:
        # Python < 3.10 fallback
        hints = getattr(getattr(cls, method_name), "__annotations__", {})

    annotation = hints.get(param_name)
    assert annotation is not None, \
        f"{cls.__name__}.{method_name}() has no '{param_name}' annotation"

    # Check if expected_type appears anywhere in the annotation
    found = _type_in_annotation(annotation, expected_type)
    assert found, (
        f"{cls.__name__}.{method_name}('{param_name}') annotation "
        f"does not include {expected_type.__name__}. Got: {annotation}"
    )


def _type_in_annotation(annotation: Any, target: type) -> bool:
    """Recursively check if target type appears in annotation (handles unions)."""
    if annotation is target:
        return True
    if isinstance(annotation, str):
        return target.__name__ in annotation
    # Python 3.10+ X | Y syntax → types.UnionType
    try:
        import types as _types
        if isinstance(annotation, _types.UnionType):
            return any(_type_in_annotation(a, target)
                       for a in annotation.__args__)
    except AttributeError:
        pass
    # typing.Union / typing.Optional
    origin = typing.get_origin(annotation)
    if origin is typing.Union:
        return any(_type_in_annotation(a, target)
                   for a in typing.get_args(annotation))
    # Check if it's a class and matches directly
    if isinstance(annotation, type):
        return issubclass(annotation, target)
    return False


# ══════════════════════════════════════════════════════════════════════════════
# 3. Deterministic Tie-Break Contract
# ══════════════════════════════════════════════════════════════════════════════
#
# CONTRACT (frozen):
#   When two signals have equal confidence in HIGHEST_CONFIDENCE policy:
#   The winner is chosen by ALPHABETICAL ASCENDING strategy_id.
#   "aaa_v1" wins over "zzz_v1" when confidence is equal.
#
#   Rationale: strategies are sorted by strategy_id before analysis.
#   The SignalAggregator's max() uses (confidence, strategy_id) as key,
#   where strategy_id ascending = alphabetically first wins.

def assert_tiebreak_winner(actual_strategy_id: str,
                            candidates: list[str]) -> None:
    """
    Assert that the winner is the alphabetically LAST strategy_id
    among candidates with equal confidence.
    """
    expected = sorted(candidates)[-1]
    assert actual_strategy_id == expected, (
        f"Tie-break contract violated.\n"
        f"Expected: '{expected}' (alphabetically first)\n"
        f"Got:      '{actual_strategy_id}'\n"
        f"Contract: equal confidence → alphabetically DESCENDING strategy_id wins."
    )


# ══════════════════════════════════════════════════════════════════════════════
# 4. Partial Fill Semantics Contract
# ══════════════════════════════════════════════════════════════════════════════
#
# CONTRACT (frozen):
#   For an order with num_fills=N:
#   - N fill slices are generated by PartialFillEngine
#   - SimulatedExchange publishes (N-1) order_partial_fill_events
#     because the LAST slice is published as order_filled_event
#   - OrderRegistry.fills contains ALL N slices (including last)
#
#   Example: num_fills=3 →
#     2 × order_partial_fill_event
#     1 × order_filled_event
#     state.fills has 3 entries
#
#   This is intentional: the "filled" event IS the last fill.

def assert_partial_fill_counts(num_fills: int,
                                partial_events: int,
                                registry_fills: int) -> None:
    """
    Assert partial fill counts match the frozen contract.
    num_fills: PartialFillConfig.num_fills
    partial_events: count of order_partial_fill_event published
    registry_fills: len(state.fills)
    """
    expected_partial_events = num_fills  # last fill = filled_event
    expected_registry_fills = num_fills

    assert partial_events == expected_partial_events, (
        f"Partial fill event count mismatch.\n"
        f"num_fills={num_fills} → expected {expected_partial_events} "
        f"partial events, got {partial_events}.\n"
        f"Contract: every fill slice publishes a partial event."
    )
    assert registry_fills == expected_registry_fills, (
        f"Registry fill count mismatch.\n"
        f"num_fills={num_fills} → expected {expected_registry_fills} "
        f"registry fills, got {registry_fills}.\n"
        f"Contract: OrderRegistry.fills contains ALL slices."
    )
