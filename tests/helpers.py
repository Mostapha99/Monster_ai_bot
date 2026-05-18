"""
Centralized test assertion helpers — Phase 2.5.1

Each helper documents the EXACT current contract.
Built by observing actual behavior first, then encoding it.
No substring checks — all assertions are explicit.
"""
from __future__ import annotations
import inspect
import types
import typing
from typing import Any


# ══════════════════════════════════════════════════════════════════════════════
# Category 1: Aggregated Strategy ID
#
# OBSERVED CONTRACT:
#   TradingAgent always emits strategy_id = f"aggregated:{policy.value}"
#   regardless of single or multi-strategy mode.
#   Example: "aggregated:HIGHEST_CONFIDENCE"
# ══════════════════════════════════════════════════════════════════════════════

def assert_aggregated_signal_id(strategy_id: str, policy_value: str) -> None:
    """Assert signal strategy_id matches frozen aggregated format."""
    expected = f"aggregated:{policy_value}"
    assert strategy_id == expected, (
        f"Expected aggregated strategy_id '{expected}', got '{strategy_id}'.\n"
        f"Contract: TradingAgent always emits 'aggregated:{{POLICY}}'."
    )


def assert_is_aggregated_id(strategy_id: str) -> None:
    """Assert the signal came from an aggregator (any policy)."""
    assert strategy_id.startswith("aggregated:"), (
        f"Expected strategy_id starting with 'aggregated:', got '{strategy_id}'."
    )


def assert_raw_strategy_id(strategy_id: str, expected: str) -> None:
    """
    Assert a RAW strategy id (from strategy.analyze() directly).
    Use ONLY in strategy unit tests — never in agent/orchestration tests.
    """
    assert strategy_id == expected, (
        f"Expected raw strategy_id '{expected}', got '{strategy_id}'.\n"
        f"For TradingAgent signals use assert_aggregated_signal_id()."
    )


# ══════════════════════════════════════════════════════════════════════════════
# Category 2: Type Hint Inspection — Python 3.10–3.13 compatible
#
# OBSERVED CONTRACT:
#   TradingAgent.__init__ strategy param annotation is:
#   "strategies.base_strategy.BaseStrategy | None"  (types.UnionType)
#   The helper checks that BaseStrategy is PRESENT in the annotation.
# ══════════════════════════════════════════════════════════════════════════════

def assert_param_accepts_type(cls: type, method_name: str,
                               param_name: str, expected_type: type) -> None:
    """
    Assert method parameter annotation includes expected_type.
    Handles: X, X | None, Optional[X], "X | None" strings.
    Works on Python 3.10, 3.11, 3.12, 3.13.
    """
    try:
        hints = inspect.get_annotations(
            getattr(cls, method_name), eval_str=True
        )
    except AttributeError:
        hints = getattr(getattr(cls, method_name), "__annotations__", {})

    annotation = hints.get(param_name)
    assert annotation is not None, (
        f"{cls.__name__}.{method_name}() has no '{param_name}' annotation"
    )

    found = _type_in_annotation(annotation, expected_type)
    assert found, (
        f"{cls.__name__}.{method_name}('{param_name}') annotation "
        f"does not include {expected_type.__name__}. Got: {annotation}"
    )


def _type_in_annotation(annotation: Any, target: type) -> bool:
    """Recursively check if target type appears in annotation."""
    if annotation is target:
        return True
    if isinstance(annotation, str):
        return target.__name__ in annotation
    # Python 3.10+ X | Y → types.UnionType
    if isinstance(annotation, types.UnionType):
        return any(_type_in_annotation(a, target) for a in annotation.__args__)
    # typing.Union / Optional
    origin = typing.get_origin(annotation)
    if origin is typing.Union:
        return any(_type_in_annotation(a, target)
                   for a in typing.get_args(annotation))
    # Direct class
    if isinstance(annotation, type):
        try:
            return issubclass(annotation, target)
        except TypeError:
            return False
    return False


# ══════════════════════════════════════════════════════════════════════════════
# Category 3: Tie-break Ordering
#
# OBSERVED CONTRACT:
#   When signals have equal confidence, HIGHEST_CONFIDENCE policy
#   selects the winner using: max(signals, key=lambda s: (s.confidence, s.strategy_id))
#   strategy_id is a string → "zzz" > "aaa" alphabetically DESCENDING.
#   Winner = LAST alphabetically (highest string value).
#
#   Example: "zzz_v1" beats "aaa_v1" at equal confidence.
# ══════════════════════════════════════════════════════════════════════════════

def assert_tiebreak_winner(actual_strategy_id: str,
                            candidates: list[str]) -> None:
    """
    Assert winner is the LAST alphabetically (highest string value).
    Contract: tie-break uses max(strategy_id) — descending order.
    """
    expected = max(candidates)   # string max = alphabetically last
    assert actual_strategy_id == expected, (
        f"Tie-break contract violated.\n"
        f"Expected: '{expected}' (alphabetically LAST / highest string)\n"
        f"Got:      '{actual_strategy_id}'\n"
        f"Contract: equal confidence → max(strategy_id) wins (descending)."
    )


# ══════════════════════════════════════════════════════════════════════════════
# Category 4: Partial Fill Event Counts
#
# OBSERVED CONTRACT (from simulated_exchange.py):
#   num_fills=1 → 0 partial_events  (single fill goes direct to filled_event)
#   num_fills=N → N partial_events  (all slices published, then filled_event)
#   Registry always has N fills regardless.
#
#   Rule: partial events published only when len(slices) > 1.
# ══════════════════════════════════════════════════════════════════════════════

def assert_partial_fill_counts(num_fills: int,
                                partial_events: int,
                                registry_fills: int) -> None:
    """
    Assert partial fill counts match the frozen contract.

    Contract:
      num_fills=1 → 0 partial_fill_events (single fill = just filled_event)
      num_fills=N → N partial_fill_events (all slices) + 1 filled_event
      registry_fills always == num_fills
    """
    expected_partial = 0 if num_fills == 1 else num_fills
    assert partial_events == expected_partial, (
        f"Partial fill event count mismatch.\n"
        f"num_fills={num_fills} → expected {expected_partial} partial events, "
        f"got {partial_events}.\n"
        f"Contract: single fill → no partial events; multi-fill → N partial events."
    )
    assert registry_fills == num_fills, (
        f"Registry fill count mismatch.\n"
        f"num_fills={num_fills} → expected {num_fills} registry fills, "
        f"got {registry_fills}."
    )
