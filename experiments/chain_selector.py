"""
IntentChain -- Intent-Aware Multi-Chain Selector (ICS)

Chooses WHICH EVM network to execute on when the user did not (or should not
have to) name one, e.g. "send 25 USDC to 0x... cheap".

Design (see paper Sec. V-E):
  1. Hard feasibility filter  -- asset exists on the chain, wallet holds
     amount + gas there, and the chain is not flagged unhealthy by the
     circuit breaker. An infeasible chain is never ranked, however cheap.
  2. Intent-weighted utility  -- remaining chains are scored with
        S(c) = w_cost*C(c) + w_time*T(c) + w_rel*(1-R(c))
     where C, T are log-scaled min-max normalised across the feasible set
     (fees span orders of magnitude between L1 and L2/sidechains) and the
     weights come from the user's stated priority (cheapest/standard/fastest).
  3. Value-aware weight shift -- if even the cheapest feasible chain costs a
     large fraction of the transfer value, cost weight is raised, so a $5
     transfer is not sent through a $2 fee just because the user said "normal".

Pure Python, no web3 dependency: the caller supplies ChainCandidate values
(built from gas_oracle / price_feed / wallet balances). `candidates_from_live`
at the bottom shows the wiring and is the only part that touches the network.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# (w_cost, w_time, w_reliability) per gas tier (tiers as in gas_oracle.TIER_META)
TIER_WEIGHTS = {
    "cheapest": (0.70, 0.15, 0.15),
    "standard": (0.40, 0.40, 0.20),
    "fastest":  (0.15, 0.70, 0.15),
}
EQUAL_WEIGHTS = (1 / 3, 1 / 3, 1 / 3)

MAT_TAU = 0.01     # materiality: a fee of 1% of the transfer value counts as "fully material"
MAT_TREF_S = 60.0  # reference patience window (s) for the time term
VALUE_GAMMA = 0.5    # max share of the remaining weight moved to cost
VALUE_TAU = 0.05     # fee/value ratio at which the shift saturates


@dataclass
class ChainCandidate:
    network: str
    fee_usd: float                 # quoted total fee for THIS transaction type
    conf_time_s: float             # expected time to inclusion at chosen tier
    reliability: float = 0.97      # EWMA of recent RPC/inclusion success, 0..1
    healthy: bool = True           # circuit-breaker state from latest probe
    asset_supported: bool = True   # token/native asset exists on this chain
    balance_ok: bool = True        # wallet holds amount (+ native gas) here


@dataclass
class Selection:
    network: str | None
    ranking: list = field(default_factory=list)   # [(network, score, parts)]
    excluded: dict = field(default_factory=dict)  # network -> reason
    weights: tuple = ()
    explanation: str = ""


def _lognorm(values: list[float]) -> list[float]:
    logs = [math.log(max(v, 1e-9)) for v in values]
    lo, hi = min(logs), max(logs)
    if hi - lo < 1e-12:
        return [0.0] * len(values)
    return [(x - lo) / (hi - lo) for x in logs]


def select_chain(cands: list[ChainCandidate], tier: str, amount_usd: float,
                 *, use_balance: bool = True, use_health: bool = True,
                 use_value_aware: bool = True, weights: tuple | None = None,
                 normalization: str = "minmax") -> Selection:
    """Return the best feasible chain. Flags exist so the ablations in the
    paper can switch single components off; production use leaves defaults."""
    w_c, w_t, w_r = weights or TIER_WEIGHTS.get(tier, TIER_WEIGHTS["standard"])

    feasible, excluded = [], {}
    for c in cands:
        if not c.asset_supported:
            excluded[c.network] = "asset not available on this chain"
        elif use_balance and not c.balance_ok:
            excluded[c.network] = "wallet lacks required balance/gas here"
        elif use_health and not c.healthy:
            excluded[c.network] = "RPC/health probe failing"
        else:
            feasible.append(c)

    if not feasible:
        return Selection(None, [], excluded, (w_c, w_t, w_r),
                         "No feasible chain: " + "; ".join(f"{k}: {v}" for k, v in excluded.items()))

    if normalization == "materiality":
        use_value_aware = False        # materiality already scales cost by transfer value
    if use_value_aware and amount_usd > 0:
        ratio = min(c.fee_usd for c in feasible) / amount_usd
        shift = VALUE_GAMMA * min(1.0, ratio / VALUE_TAU)
        rest = w_t + w_r
        w_c_adj = w_c + (1 - w_c) * shift
        scale = (1 - w_c_adj) / rest if rest > 0 else 0
        w_c, w_t, w_r = w_c_adj, w_t * scale, w_r * scale

    if normalization == "materiality":
        # absolute, value-relative scales: sub-material fee differences stop driving the choice
        cn = [min(1.0, c.fee_usd / (MAT_TAU * amount_usd)) if amount_usd > 0 else 1.0 for c in feasible]
        tn = [min(1.0, c.conf_time_s / MAT_TREF_S) for c in feasible]
    else:
        cn = _lognorm([c.fee_usd for c in feasible])
        tn = _lognorm([c.conf_time_s for c in feasible])
    ranked = []
    for c, ci, ti in zip(feasible, cn, tn):
        parts = {"cost": ci, "time": ti, "unreliability": 1 - c.reliability}
        score = w_c * ci + w_t * ti + w_r * (1 - c.reliability)
        ranked.append((c.network, score, parts))
    ranked.sort(key=lambda r: r[1])
    best = ranked[0]
    expl = (f"Chose {best[0]} (score {best[1]:.3f}; weights cost/time/rel = "
            f"{w_c:.2f}/{w_t:.2f}/{w_r:.2f}). "
            + (f"Excluded: {', '.join(f'{k} ({v})' for k, v in excluded.items())}." if excluded else ""))
    return Selection(best[0], ranked, excluded, (w_c, w_t, w_r), expl)


# ---------------------------------------------------------------------------------------------
# Live wiring. ONE fee definition shared with the replay experiments (experiments/replay_selection.py):
#   quote = est_gas x (base_fee + tier_tip_percentile x tier_mult)  [gasPrice if no base fee]  (+ OP L1 data fee on Optimism)
# so what was evaluated is what runs. Verified against every saved snapshot by experiments/test_live_equals_replay.py.
# ---------------------------------------------------------------------------------------------
TIER_FEE = {"cheapest": dict(pi="tip_p10_wei", mult=1.0, blocks=3), "standard": dict(pi="tip_p50_wei", mult=1.1, blocks=2), "fastest": dict(pi="tip_p90_wei", mult=1.25, blocks=1)}
BLOCK_TIME_FALLBACK_S = {"ethereum": 12.0, "sepolia": 12.0, "polygon": 2.0, "arbitrum": 0.27, "optimism": 2.0, "bsc": 0.45}
BLOCK_SPAN = {"ethereum": 20, "arbitrum": 400, "optimism": 60, "polygon": 60, "bsc": 60, "sepolia": 20}   # blocks back used to measure block time
STABLES = {"USDC", "USDT", "DAI", "BUSD", "USDC.E", "USDBC"}
DEFAULT_VALUE_USD = 100.0      # used only when the transfer value cannot be priced (unknown token); the explanation says so
OP_ORACLE = "0x420000000000000000000000000000000000000F"


def quote_row(row: dict, tier: str, is_token: bool, price_usd: float, network: str | None = None) -> tuple[float, float, float]:
    """(fee_usd, conf_time_s, fee_native). `row` uses the collector's field names; missing values count as 0."""
    f = lambda k: float(row.get(k) or 0.0)
    t = TIER_FEE[tier]
    base, gp, tip = f("base_fee_wei"), f("gas_price_wei"), f(t["pi"]) * t["mult"]
    unit = base + tip if base > 0 else gp
    gas = f("est_gas_erc20") if is_token else f("est_gas_native")
    wei = gas * unit + (f("op_l1_fee_wei") if (network or row.get("network")) == "optimism" else 0.0)
    return wei * 1e-18 * price_usd, t["blocks"] * f("avg_block_time_s"), wei * 1e-18


_snap_cache: dict = {}
_snap_lock = __import__("threading").Lock()
FEE_TTL_S, SLOW_TTL_S = 5.0, 120.0     # fee fields refreshed every 5 s; gas-estimate probes and block time every 2 min


def live_row(n: str) -> dict:
    """Builds the same fields the collector recorded, from the live RPC (cached, thread-safe)."""
    import time
    from app.blockchain.rpc import get_w3
    from app.blockchain import erc20
    now = time.monotonic()
    with _snap_lock:
        hit = _snap_cache.get(n)
        if hit and now - hit["t_fast"] < FEE_TTL_S and now - hit["t_slow"] < SLOW_TTL_S:
            return hit["row"]
        reused = bool(hit) and now - hit["t_slow"] < SLOW_TTL_S
        slow = hit["slow"] if reused else None
        t_slow_old = hit["t_slow"] if reused else None
    w3 = get_w3(n)
    row = {"network": n}
    latest = w3.eth.get_block("latest")
    row["base_fee_wei"] = latest.get("baseFeePerGas") or 0
    try:
        fh = w3.eth.fee_history(20, "latest", [10, 50, 90]); rw = [r for r in fh.get("reward", []) if r]
        for i, k in enumerate(("tip_p10_wei", "tip_p50_wei", "tip_p90_wei")):
            row[k] = int(sum(r[i] for r in rw) / len(rw)) if rw else 0
    except Exception:
        row.update(tip_p10_wei=0, tip_p50_wei=0, tip_p90_wei=0)
    try: row["gas_price_wei"] = w3.eth.gas_price
    except Exception: row["gas_price_wei"] = 0
    if slow is None:
        slow = {}
        try:
            span = BLOCK_SPAN.get(n, 60); old = w3.eth.get_block(max(1, latest["number"] - span))
            slow["avg_block_time_s"] = (latest["timestamp"] - old["timestamp"]) / span
        except Exception:
            slow["avg_block_time_s"] = BLOCK_TIME_FALLBACK_S.get(n, 12.0)
        dead, one = "0x000000000000000000000000000000000000dEaD", "0x0000000000000000000000000000000000000001"
        try: slow["est_gas_native"] = int(w3.eth.estimate_gas({"from": dead, "to": one, "value": 0}))
        except Exception: slow["est_gas_native"] = 21_000
        try:
            addr, _ = erc20.resolve_token_address(n, "USDC")
            data = "0xa9059cbb" + one[2:].rjust(64, "0") + "0" * 64
            slow["est_gas_erc20"] = int(w3.eth.estimate_gas({"from": dead, "to": addr, "data": data})) if addr else 65_000
        except Exception: slow["est_gas_erc20"] = 65_000
        if n == "optimism":
            try:
                payload = "00" * 110
                cd = "0x49948e0e" + (32).to_bytes(32, "big").hex() + (110).to_bytes(32, "big").hex() + payload.ljust(((len(payload) + 63) // 64) * 64, "0")
                slow["op_l1_fee_wei"] = int(w3.eth.call({"to": OP_ORACLE, "data": cd}).hex(), 16)
            except Exception: slow["op_l1_fee_wei"] = 0
    row.update(slow)
    with _snap_lock:
        _snap_cache[n] = {"t_fast": time.monotonic(), "t_slow": t_slow_old if t_slow_old is not None else time.monotonic(), "row": row, "slow": slow}
    return row


def usd_value(intent: dict) -> tuple[float, bool]:
    """USD value of the transfer. Returns (value, assumed): assumed=True if the token could not be priced."""
    from app.services.price_feed import get_native_usd_price
    amt = float(intent.get("amount") or 0); sym = str(intent.get("token") or "").upper()
    if sym in STABLES: return amt, False
    px = get_native_usd_price(sym)
    if px: return amt * px, False
    return DEFAULT_VALUE_USD, True


def _one_candidate(n: str, intent: dict, from_address: str, tier: str, is_token: bool, amount: float) -> ChainCandidate:
    from app.blockchain.rpc import get_w3, is_connected
    from app.blockchain import erc20
    from app.config.networks import get_network_config
    from app.services.price_feed import get_native_usd_price
    cfg = get_network_config(n)
    up = is_connected(n)
    cand = ChainCandidate(network=n, fee_usd=float("inf"), conf_time_s=60.0, healthy=up, balance_ok=False)
    if not up: return cand
    try:
        row = live_row(n)
        price = get_native_usd_price(cfg["native"])
        if price is None: raise RuntimeError("no price")
        cand.fee_usd, cand.conf_time_s, fee_native = quote_row(row, tier, is_token, price, n)
    except Exception:
        cand.healthy = False; return cand            # cannot quote -> treat as unhealthy for this request
    w3 = get_w3(n)
    try:
        if is_token:
            addr, dec = erc20.resolve_token_address(n, intent.get("token"))
            cand.asset_supported = addr is not None
            cand.balance_ok = bool(addr) and from_address and float(erc20.get_token_balance(w3, addr, from_address, dec)["balance"]) >= amount \
                and float(erc20.get_native_balance(w3, from_address)) >= fee_native
        else:
            cand.asset_supported = str(intent.get("token", "")).upper() == cfg["native"]
            cand.balance_ok = cand.asset_supported and bool(from_address) and float(erc20.get_native_balance(w3, from_address)) >= amount + fee_native
    except Exception:
        cand.balance_ok = False
    return cand


def candidates_from_live(intent: dict, from_address: str, networks: list[str]) -> list[ChainCandidate]:
    """Candidates for the live request path; per-chain RPC work runs in parallel."""
    from concurrent.futures import ThreadPoolExecutor
    from app.blockchain.gas_oracle import resolve_tier
    tier = resolve_tier(intent.get("priority"), intent.get("gas_mode"))
    is_token = str(intent.get("action", "")).lower() in ("transfer_token", "send_token", "approve_token")
    amount = float(intent.get("amount") or 0)
    with ThreadPoolExecutor(max_workers=len(networks)) as ex:
        return list(ex.map(lambda n: _one_candidate(n, intent, from_address, tier, is_token, amount), networks))
