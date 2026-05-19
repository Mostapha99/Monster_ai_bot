#!/usr/bin/env bash
# Pre-release check — run before every ZIP/commit/tag
# Usage: bash scripts/pre_release_check.sh
PASS=0; FAIL=0

check() {
    if eval "$2" > /dev/null 2>&1; then
        echo "  ✓ $1"; ((PASS++))
    else
        echo "  ✗ FAIL: $1"; ((FAIL++))
    fi
}

echo "=== Monster AI Bot — Pre-Release Checks ==="

echo "[1] Constructor contracts"
check "No TradingAgent without strategy or strategies" \
    "! grep -Pn 'TradingAgent\(event_bus[^)]*\)' tests/ --include=*.py | grep -Ev 'strategy(ies)?='"
    "! grep -rn 'TradingAgent(event_bus' tests/ --include='*.py' | grep -v 'strategy='"

echo "[2] Payload contracts"
check "No payload['direction'] (use payload['signal']['direction'])" \
    "! grep -Prn \"payload\['direction'\]|payload\[\\\"direction\\\"\]\" tests/"
check "No payload['strategy_id'] direct access" \
    "! grep -Prn \"payload\['strategy_id'\]|payload\[\\\"strategy_id\\\"\]\" tests/"

echo "[3] Config schema"
check "max_open_trades ge=0" "! grep 'max_open_trades.*ge=1' config/schema.py"
check "max_retries ge=0"     "! grep 'max_retries.*ge=1' config/schema.py"

echo "[4] Strategy boundaries"
check "No event_bus in strategies"  "! grep -rn 'event_bus' strategies/"
check "No adapters in strategies"   "! grep -rn 'from adapters' strategies/"
check "No logging in strategies"    "! grep -rn '^import logging' strategies/base_strategy.py strategies/ema_cross.py"
check "No asyncio in strategies"    "! grep -rn '^import asyncio' strategies/base_strategy.py strategies/ema_cross.py"

echo "[5] Container completeness"
check "self.metrics wired"       "grep -q 'self.metrics' container.py"
check "self.health_monitor wired" "grep -q 'self.health_monitor' container.py"
check "self.portfolio wired"     "grep -q 'self.portfolio' container.py"
check "self.strategy wired"      "grep -q 'self.strategy' container.py"


echo "[6] Strategy ID uniqueness"
check "No duplicate EmaCrossStrategy in multi-strategy tests" \
    "! grep -Pn 'strategies=\\[.*EmaCrossStrategy.*EmaCrossStrategy' tests/ --include='*.py' -r"


echo "[7] Deprecated API checks"
check "No datetime.utcnow() (use datetime.now(timezone.utc))"     "! grep -rn 'datetime.utcnow()' . --include='*.py' --exclude-dir='.git' --exclude-dir='venv'"


echo "[8] Contract drift checks"
check "No substring aggregated assertions (use assert_aggregated_signal_id)"     "! grep -rn 'payload.*strategy_id.*in \|assert.*aggregated.*in ' tests/ --include='*.py'"
check "No hardcoded partial fill counts without helper"     "! grep -rn 'len.*partial.*== [0-9]\|partial.*== [0-9]' tests/ --include='*.py' | grep -v helpers.py | grep -v 'contract_stab'"
check "No direct identity BaseStrategy type hint check"     "! grep -Pn 'strategy_hint is BaseStrategy(?! =)' tests/ --include='*.py'"


echo "[8] Contract drift checks"
check "strategy_id assertions use helpers (no substring 'aggregated' in tests)" \
    "! grep -rn '"aggregated" in ' tests/ --include='*.py' | grep -v helpers.py"
check "type hint checks use assert_param_accepts_type (no brittle identity)" \
    "! grep -Prn 'strategy_hint is BaseStrategy$' tests/ --include='*.py'"


echo "[9] Market Data checks"
check "No exchange-specific code in contracts/market_data.py" \
    "! grep -n 'binance\|bybit\|okx\|ftx\|kraken' contracts/market_data.py"
check "No datetime.now() without tz in market_data/" \
    "! grep -rn 'datetime.now()\|datetime.utcnow()' market_data/ --include='*.py'"
check "WebSocketManager has no direct exchange imports" \
    "! grep -n 'import.*binance\|import.*bybit\|import.*ccxt' market_data/websocket_manager.py"

echo "--- Results: ${PASS} passed, ${FAIL} failed ---"
[ "$FAIL" -eq 0 ] && echo "✅ Safe to release" || { echo "❌ Fix before release"; exit 1; }
