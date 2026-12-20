"""Checks that the LIVE quote path equals the REPLAY quote function that the paper evaluated.
(1) quote_row == replay_selection.quote on every saved snapshot row, tier and asset type.
(2) live_row()+quote_row assembled from a fake RPC that serves a saved snapshot reproduces the replay quote for that row.
Run from experiments/:  python test_live_equals_replay.py --data ../snapshots/data   (needs web3 installed only for (2)'s imports)"""
import argparse, os, sys, types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import replay_selection as R, chain_selector as C
ap = argparse.ArgumentParser(); ap.add_argument("--data", default="../snapshots/data"); a = ap.parse_args()
snaps, prices = R.load(a.data); worst = 0.0; n = 0
for key, rows in snaps.items():
    for net, row in rows.items():
        price = R.usd_price(prices, row["ts_utc"], R.NATIVE[net])
        for tier in R.TIERS:
            for tok in (False, True):
                f0, t0 = R.quote(row, tier, tok, price); f1, t1, _ = C.quote_row(row, tier, tok, price, net)
                worst = max(worst, abs(f0 - f1), abs(t0 - t1)); n += 1
print(f"(1) {n} quotes compared, max abs difference = {worst:.3e}"); assert worst < 1e-12
# (2) fake RPC serving one saved row through the real live_row() code
import json
key = sorted(snaps)[5]; ok2 = 0
for net, row in snaps[key].items():
    h = lambda k: int(float(row[k])) if row[k] not in ("", None) else 0
    class Eth:
        def get_block(self, x): return {"number": 1_000_000, "timestamp": 10_000, "baseFeePerGas": h("base_fee_wei") or None} if x == "latest" else {"timestamp": 10_000 - h("avg_block_time_s") if False else 10_000 - float(row["avg_block_time_s"]) * C.BLOCK_SPAN[net]}
        def fee_history(self, n_, newest, pct): return {"reward": [[h("tip_p10_wei"), h("tip_p50_wei"), h("tip_p90_wei")]]}
        gas_price = h("gas_price_wei")
        def estimate_gas(self, tx): return h("est_gas_erc20") if tx.get("data") else h("est_gas_native")
        def call(self, tx): return bytes.fromhex(format(h("op_l1_fee_wei"), "064x"))
    fake = types.SimpleNamespace(eth=Eth())
    import app.blockchain.rpc as rpc, app.blockchain.erc20 as erc
    rpc.get_w3 = lambda n_=None: fake; erc.resolve_token_address = lambda n_, t: ("0x" + "11" * 20, 6)
    C._snap_cache.clear(); live = C.live_row(net); price = R.usd_price(prices, row["ts_utc"], R.NATIVE[net])
    for tier in R.TIERS:
        for tok in (False, True):
            f0, t0 = R.quote(row, tier, tok, price); f1, t1, _ = C.quote_row(live, tier, tok, price, net)
            assert abs(f0 - f1) < 1e-9 * max(1, f0) and abs(t0 - t1) < 1e-6, (net, tier, tok, f0, f1, t0, t1); ok2 += 1
print(f"(2) live_row assembled from a fake RPC matches the replay quote in {ok2} cases")
