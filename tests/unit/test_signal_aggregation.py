"""
Unit Tests — Signal Aggregation Policies
==========================================
Definition of Done:
  ✅ All 5 policies produce correct output
  ✅ LONG vs SHORT conflict handled per policy
  ✅ Empty signals → no-signal for all policies
  ✅ Tie-breaking is deterministic (alphabetical)
  ✅ Triple replay identical for all policies
  ✅ AggregatedSignal is frozen/immutable
  ✅ AggregationResult always produced (never raises)
  ✅ contributing_strategies + skipped_strategies correct
  ✅ min_consensus_pct enforced in WEIGHTED_VOTE
  ✅ NO_CONFLICT_ONLY stricter than CONSENSUS
"""
import sys, os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.enums import TradeDirection
from contracts.signal_policy import SignalAggregationPolicy, AggregatedSignal
from strategies.aggregator import SignalAggregator
from strategies.base_strategy import StrategySignal

from tests.helpers import assert_tiebreak_winner

TS = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Fixtures ──────────────────────────────────────────────────────────────────

def sig(strategy_id: str, direction: TradeDirection, confidence: float) -> StrategySignal:
    return StrategySignal(
        direction=direction,
        confidence=confidence,
        reason=f"test_{strategy_id}",
        strategy_id=strategy_id,
        timeframe="1m",
        timestamp=TS,
    )

LONG_STRONG  = sig("strategy_a", TradeDirection.LONG,  0.80)
LONG_WEAK    = sig("strategy_b", TradeDirection.LONG,  0.65)
SHORT_STRONG = sig("strategy_c", TradeDirection.SHORT, 0.75)
SHORT_WEAK   = sig("strategy_d", TradeDirection.SHORT, 0.60)


# ── Empty Input Tests ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("policy", list(SignalAggregationPolicy))
def test_empty_signals_returns_no_signal(policy):
    agg = SignalAggregator(policy=policy)
    result = agg.aggregate([], TS)
    assert result.signal is None
    assert result.inputs == 0


# ── FIRST_SIGNAL Tests ────────────────────────────────────────────────────────

def test_first_signal_returns_first():
    agg = SignalAggregator(policy=SignalAggregationPolicy.FIRST_SIGNAL)
    result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
    assert result.signal is not None
    # highest confidence (0.80) wins as secondary sort
    assert result.signal.direction == TradeDirection.LONG
    assert result.signal.confidence == 0.80


def test_first_signal_primary_strategy_wins():
    agg = SignalAggregator(
        policy=SignalAggregationPolicy.FIRST_SIGNAL,
        primary_strategy_id="strategy_c",
    )
    result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
    assert result.signal.contributing_strategies == ["strategy_c"]


def test_first_signal_deterministic_on_equal_confidence():
    s1 = sig("zzz_strategy", TradeDirection.LONG, 0.70)
    s2 = sig("aaa_strategy", TradeDirection.LONG, 0.70)
    agg = SignalAggregator(policy=SignalAggregationPolicy.FIRST_SIGNAL)

    r1 = agg.aggregate([s1, s2], TS)
    r2 = agg.aggregate([s2, s1], TS)
    # alphabetical tiebreak → aaa wins regardless of input order
    assert r1.signal.contributing_strategies == ["aaa_strategy"]
    assert r2.signal.contributing_strategies == ["aaa_strategy"]


# ── HIGHEST_CONFIDENCE Tests ──────────────────────────────────────────────────

def test_highest_confidence_wins_regardless_of_direction():
    agg = SignalAggregator(policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
    assert result.signal.direction == TradeDirection.LONG
    assert result.signal.confidence == 0.80


def test_highest_confidence_single_signal():
    agg = SignalAggregator(policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate([LONG_WEAK], TS)
    assert result.signal.direction == TradeDirection.LONG
    assert result.signal.confidence == 0.65


def test_highest_confidence_tiebreak_is_alphabetical():
    """Contract: equal confidence → alphabetically first strategy_id wins."""
    s1 = sig("zzz_v1", TradeDirection.LONG,  0.70)
    s2 = sig("aaa_v1", TradeDirection.SHORT, 0.70)
    agg = SignalAggregator(policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate([s1, s2], TS)
    winner = result.signal.contributing_strategies[0]
    assert_tiebreak_winner(winner, ["zzz_v1", "aaa_v1"])


# ── CONSENSUS Tests ───────────────────────────────────────────────────────────

def test_consensus_agrees_returns_avg():
    agg = SignalAggregator(policy=SignalAggregationPolicy.CONSENSUS)
    result = agg.aggregate([LONG_STRONG, LONG_WEAK], TS)
    assert result.signal is not None
    assert result.signal.direction == TradeDirection.LONG
    expected_avg = (0.80 + 0.65) / 2
    assert result.signal.confidence == pytest.approx(expected_avg, abs=0.001)


def test_consensus_conflict_returns_no_signal():
    agg = SignalAggregator(policy=SignalAggregationPolicy.CONSENSUS)
    result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
    assert result.signal is None
    assert "conflict" in result.reason


def test_consensus_single_signal_passes():
    agg = SignalAggregator(policy=SignalAggregationPolicy.CONSENSUS)
    result = agg.aggregate([LONG_STRONG], TS)
    assert result.signal is not None
    assert result.signal.direction == TradeDirection.LONG


# ── WEIGHTED_VOTE Tests ───────────────────────────────────────────────────────

def test_weighted_vote_long_wins_with_high_weight():
    # LONG: 0.80, SHORT: 0.60 → LONG_pct = 0.80/1.40 = 0.571 (< 0.6)
    agg = SignalAggregator(
        policy=SignalAggregationPolicy.WEIGHTED_VOTE,
        min_consensus_pct=0.55,
    )
    result = agg.aggregate([LONG_STRONG, SHORT_WEAK], TS)
    assert result.signal is not None
    assert result.signal.direction == TradeDirection.LONG


def test_weighted_vote_no_consensus_below_threshold():
    # LONG: 0.80, SHORT: 0.75 → LONG_pct = 0.516 (< 0.6)
    agg = SignalAggregator(
        policy=SignalAggregationPolicy.WEIGHTED_VOTE,
        min_consensus_pct=0.6,
    )
    result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
    assert result.signal is None
    assert "no_consensus" in result.reason


def test_weighted_vote_all_same_direction():
    agg = SignalAggregator(
        policy=SignalAggregationPolicy.WEIGHTED_VOTE,
        min_consensus_pct=0.6,
    )
    result = agg.aggregate([LONG_STRONG, LONG_WEAK], TS)
    assert result.signal is not None
    assert result.signal.direction == TradeDirection.LONG


def test_weighted_vote_invalid_consensus_pct():
    with pytest.raises(ValueError, match="min_consensus_pct"):
        SignalAggregator(
            policy=SignalAggregationPolicy.WEIGHTED_VOTE,
            min_consensus_pct=1.5,
        )


# ── NO_CONFLICT_ONLY Tests ────────────────────────────────────────────────────

def test_no_conflict_only_passes_agreement():
    agg = SignalAggregator(policy=SignalAggregationPolicy.NO_CONFLICT_ONLY)
    result = agg.aggregate([LONG_STRONG, LONG_WEAK], TS)
    assert result.signal is not None
    assert result.signal.direction == TradeDirection.LONG


def test_no_conflict_only_rejects_any_conflict():
    agg = SignalAggregator(policy=SignalAggregationPolicy.NO_CONFLICT_ONLY)
    result = agg.aggregate([LONG_STRONG, LONG_WEAK, SHORT_WEAK], TS)
    assert result.signal is None


# ── AggregatedSignal Contract Tests ──────────────────────────────────────────

def test_aggregated_signal_is_frozen():
    agg = SignalAggregator(policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate([LONG_STRONG], TS)
    with pytest.raises((TypeError, AttributeError)):
        result.signal.confidence = 0.99  # type: ignore


def test_aggregation_result_always_has_reason():
    for policy in SignalAggregationPolicy:
        agg = SignalAggregator(policy=policy)
        result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
        assert result.reason, f"Missing reason for policy {policy}"


def test_contributing_and_skipped_are_complete():
    agg = SignalAggregator(policy=SignalAggregationPolicy.FIRST_SIGNAL)
    result = agg.aggregate([LONG_STRONG, SHORT_STRONG], TS)
    assert result.signal is not None
    total = (len(result.signal.contributing_strategies) +
             len(result.signal.skipped_strategies))
    assert total == 2


# ── Determinism Tests ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("policy", list(SignalAggregationPolicy))
def test_triple_replay_identical(policy):
    """Same inputs → same AggregationResult across 3 runs."""
    signals = [LONG_STRONG, SHORT_STRONG, LONG_WEAK]
    agg = SignalAggregator(policy=policy, min_consensus_pct=0.6)

    def run():
        result = agg.aggregate(signals, TS)
        return {
            "has_signal": result.signal is not None,
            "direction":  result.signal.direction.value if result.signal else None,
            "confidence": round(result.signal.confidence, 6) if result.signal else None,
            "reason":     result.reason,
        }

    r1, r2, r3 = run(), run(), run()
    assert r1 == r2 == r3, f"Non-deterministic! policy={policy}\n{r1}\n{r2}\n{r3}"


def test_input_order_does_not_affect_consensus():
    """CONSENSUS result must not depend on input list order."""
    agg = SignalAggregator(policy=SignalAggregationPolicy.CONSENSUS)

    r1 = agg.aggregate([LONG_STRONG, LONG_WEAK], TS)
    r2 = agg.aggregate([LONG_WEAK, LONG_STRONG], TS)

    assert r1.signal is not None and r2.signal is not None
    assert r1.signal.confidence == r2.signal.confidence
    assert r1.signal.direction  == r2.signal.direction


def test_input_order_does_not_affect_weighted_vote():
    """WEIGHTED_VOTE result must not depend on input list order."""
    agg = SignalAggregator(
        policy=SignalAggregationPolicy.WEIGHTED_VOTE,
        min_consensus_pct=0.55,
    )
    r1 = agg.aggregate([LONG_STRONG, SHORT_WEAK], TS)
    r2 = agg.aggregate([SHORT_WEAK, LONG_STRONG], TS)

    assert (r1.signal is None) == (r2.signal is None)
    if r1.signal and r2.signal:
        assert r1.signal.direction  == r2.signal.direction
        assert r1.signal.confidence == r2.signal.confidence
