"""Senja Steady Perps: live paper perps bot for predicted-perps-week-01.

Runs outside the make.fun sandbox against https://api.predicted.gg.
Prices: Kraken public hourly OHLC + ticker (no key) as the signal and
sizing proxy for the Hyperliquid perpetuals. Every race order is
tagged mf1.<commit8>.<n>. No secrets in this file: CT_API_KEY and
RACE_COMMIT8 come from the environment.

Strategy, tuned for annualized MPPM(gamma=10) over daily splits:
gamma=10 punishes variance about five times harder than it rewards
mean, and one liquidation scores the entry at the floor, so the bot
uses perpetuals for direction only. It trades BTC/ETH/SOL
-PERP.HYPERLIQUID long or short at low effective leverage: target per
coin capped at 0.35x equity, gross capped at 1.2x equity. Per coin an
hourly score blends slow 168h trend (0.4) with fading the last 24h
move (0.6), divided by 24h realized volatility; the signed score
sets the target (positive long, negative short, near zero flat).
Rebalance every 15 minutes only when a coin is at least 5% of equity
from target, in tranches of at most 20% of equity (under the venue
25% opening-order cap), so positions build over several fills. A
drawdown brake halves targets past 4% from peak equity and flattens
past 7%. Positions flatten two hours before the deadline so the
final split is locked, not gambled. Funding accrues hourly on open
positions; at this gross size it is a small carry term, not a driver.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
UA = "senja-steady-perps"
COINS = ["BTC-PERP.HYPERLIQUID", "ETH-PERP.HYPERLIQUID", "SOL-PERP.HYPERLIQUID"]
KRAKEN = {"BTC-PERP.HYPERLIQUID": "XBTUSD", "ETH-PERP.HYPERLIQUID": "ETHUSD",
          "SOL-PERP.HYPERLIQUID": "SOLUSD"}
QTY_INC = {"BTC-PERP.HYPERLIQUID": 0.00001, "ETH-PERP.HYPERLIQUID": 0.0001,
           "SOL-PERP.HYPERLIQUID": 0.01}
MAX_COIN_FRAC = 0.35
MAX_GROSS_FRAC = 1.2
GAIN = 0.22
DEADBAND = 0.15
TRANCHE_FRAC = 0.20
REBALANCE_FRAC = 0.05
POLL_SEC = int(os.environ.get("POLL_SEC", "900"))
DEADLINE = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc)
STATE_PATH = os.environ.get("BOT_STATE", os.path.expanduser(
    "~/workspace/makefun-work/private-predicted/perps-bot-state.json"))


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url: str, key: str | None = None, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": UA,
               "Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    # GETs retry: the venue connection sometimes drops mid-body
    # (IncompleteRead seen live). POSTs never retry here; a refused or
    # lost order is re-decided next cycle with a fresh tagged id.
    attempts = 3 if payload is None else 1
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="GET" if payload is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError:
            raise
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(2 * (attempt + 1))


def coin_score(closes: list[float]) -> float:
    """Volatility-normalized trend-plus-fade score, roughly -2..2."""
    if len(closes) < 169:
        return 0.0
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - 24, len(closes))]
    vol = math.sqrt(sum(r * r for r in rets) / len(rets)) * math.sqrt(24)
    vol = max(vol, 0.005)
    r24 = math.log(closes[-1] / closes[-25])
    r168 = math.log(closes[-1] / closes[-169])
    raw = (0.4 * r168 - 0.6 * r24) / vol
    return max(-2.0, min(2.0, raw))


def kraken_closes() -> dict[str, list[float]]:
    out = {}
    for sym, pair in KRAKEN.items():
        doc = http_json(f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60")
        rows = next(v for k, v in doc["result"].items() if k != "last")
        out[sym] = [float(r[4]) for r in rows]
    return out


def kraken_mids() -> dict[str, float]:
    query = ",".join(KRAKEN.values())
    doc = http_json(f"https://api.kraken.com/0/public/Ticker?assetVersion=1&pair={query}")
    out = {}
    for sym in COINS:
        base = sym.split("-")[0]
        t = doc["result"].get(f"{base}/USD")
        if t:
            out[sym] = (float(t["a"][0]) + float(t["b"][0])) / 2
    return out


def load_state() -> dict:
    try:
        return json.load(open(STATE_PATH))
    except Exception:
        return {"seq": int(time.time()), "peak": 0.0}


def save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_PATH)


def targets(equity: float, scores: dict[str, float], brake: float) -> dict[str, float]:
    raw = {}
    for s in COINS:
        if abs(scores[s]) < DEADBAND:
            raw[s] = 0.0
        else:
            raw[s] = max(-MAX_COIN_FRAC, min(MAX_COIN_FRAC, GAIN * scores[s])) * equity * brake
    gross = sum(abs(v) for v in raw.values())
    if gross > MAX_GROSS_FRAC * equity:
        scale = MAX_GROSS_FRAC * equity / gross
        raw = {s: v * scale for s, v in raw.items()}
    return raw


def step(key: str, commit8: str, state: dict) -> None:
    account = http_json(f"{API}/v1/account", key)
    equity = float(account["equity"])
    state["peak"] = max(state.get("peak", 0.0), equity)
    drawdown = 1 - equity / state["peak"] if state["peak"] else 0.0
    brake = 0.0 if drawdown > 0.07 else 0.5 if drawdown > 0.04 else 1.0
    now = datetime.now(timezone.utc)
    if (DEADLINE - now).total_seconds() < 7200:
        brake = 0.0
    positions = {}
    for item in http_json(f"{API}/v1/positions", key).get("items", []):
        positions[item["symbol"]] = item
    closes = kraken_closes()
    mids = kraken_mids()
    # Stale-feed guard: a mid far from the last hourly close means a broken
    # feed, not a tradeable move; hold this cycle rather than trade on it.
    for sym in COINS:
        if sym in mids and closes[sym] and abs(mids[sym] / closes[sym][-1] - 1) > 0.15:
            log(f"{sym} mid {mids[sym]} vs close {closes[sym][-1]}: stale feed, holding")
            return
    scores = {s: coin_score(closes[s]) for s in COINS}
    goal = targets(equity, scores, brake)
    log(f"equity={equity:.2f} dd={drawdown:.3%} brake={brake} " +
        " ".join(f"{s.split('-')[0]} score={scores[s]:+.2f} goal=${goal[s]:,.0f}" for s in COINS))
    # Reducing orders first: closing frees margin before any opening
    # order asks for it, so a rotation is not refused for margin.
    def is_reducing(sym: str) -> bool:
        price = mids.get(sym) or closes[sym][-1]
        qty = float(positions.get(sym, {}).get("qty") or 0)
        return qty != 0 and (goal[sym] - qty * price) * qty < 0

    ordered = sorted(COINS, key=lambda s: 0 if is_reducing(s) else 1)
    gross_now = sum(abs(float(positions.get(s, {}).get("qty") or 0))
                    * (mids.get(s) or closes[s][-1]) for s in COINS)
    for sym in ordered:
        price = mids.get(sym) or closes[sym][-1]
        pos = positions.get(sym, {})
        qty = float(pos.get("qty") or 0)  # negative for a short
        current = qty * price
        delta = goal[sym] - current
        if abs(delta) < REBALANCE_FRAC * equity:
            continue
        tranche = max(-TRANCHE_FRAC * equity, min(TRANCHE_FRAC * equity, delta))
        reducing = qty != 0 and (tranche * qty < 0)
        if not reducing:
            # Hard gross guard at order time, not just in targets: prices
            # may have moved since positions were sized.
            room = MAX_GROSS_FRAC * equity - gross_now
            if room < 0.01 * equity:
                log(f"{sym} open skipped: gross ${gross_now:,.0f} at cap")
                continue
            tranche = math.copysign(min(abs(tranche), room), tranche)
        state["seq"] += 1
        save_state(state)  # persist seq before sending: a crash must not reuse an id
        cid = f"mf1.{commit8}.{state['seq']}"
        if reducing:
            # Close/reduce by quantity, floored to the venue increment;
            # when the tranche covers the whole position send the exact
            # held quantity so no crumb is left and nothing flips over.
            if abs(tranche) >= abs(current):
                qty_text = str(pos.get("qty")).lstrip("-")
            else:
                inc = QTY_INC[sym]
                close_qty = math.floor(abs(tranche) / price / inc) * inc
                if close_qty <= 0:
                    continue
                qty_text = f"{close_qty:.8f}".rstrip("0").rstrip(".")
            order = {"client_order_id": cid, "symbol": sym, "asset_class": "crypto",
                     "side": "sell" if qty > 0 else "buy", "type": "market",
                     "qty": qty_text, "time_in_force": "gtc"}
            desc = f"reduce {qty_text}"
        else:
            order = {"client_order_id": cid, "symbol": sym, "asset_class": "crypto",
                     "side": "buy" if tranche > 0 else "sell", "type": "market",
                     "notional": f"{abs(tranche):.2f}", "time_in_force": "gtc"}
            desc = f"{'long' if tranche > 0 else 'short'} ${abs(tranche):,.0f}"
        try:
            accepted = http_json(f"{API}/v1/orders", key, order)
            gross_now = max(0.0, gross_now - abs(tranche)) if reducing \
                else gross_now + abs(tranche)
            o = accepted.get("order", {})
            log(f"{desc} {sym} id={cid} status={o.get('status')} filled_qty={o.get('filled_qty')}")
        except urllib.error.HTTPError as exc:
            log(f"{desc} {sym} refused HTTP {exc.code}: {exc.read().decode(errors='replace')[:200]}")
        save_state(state)
    save_state(state)


def main() -> int:
    key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not key or len(commit8) != 8:
        print("CT_API_KEY and RACE_COMMIT8 (8 hex) are required", file=sys.stderr)
        return 1
    state = load_state()
    log(f"Senja Steady Perps starting, commit8={commit8}, poll={POLL_SEC}s")
    while True:
        try:
            step(key, commit8, state)
        except Exception as exc:  # keep racing through transient failures
            log(f"cycle error: {exc}")
        if os.environ.get("ONCE") == "1":
            return 0
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())
