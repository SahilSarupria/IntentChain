"""Real Sepolia end-to-end run: backend /build-tx (ICS/ITCG in the path) -> local signing -> broadcast -> receipt.
Measures: transaction success rate, confirmation time, gas used vs estimate, realised fee vs quoted, guard enforcement.
SAFETY: use a THROWAWAY key that only ever holds Sepolia test ETH. Never a MetaMask key that holds real funds.
Setup (repo root, backend running on 127.0.0.1:8000):
    1) python experiments/testnet_runner.py --newkey          -> prints a fresh address + key; fund the address at a Sepolia faucet
    2) export TESTNET_PRIVATE_KEY=0x...                        (the key printed in step 1)
    3) python experiments/testnet_runner.py --n 30             -> 30 native sends (10 per tier) + 3 guard-negative requests
       optional: add --erc20 10  (needs test USDC on that address from https://faucet.circle.com, Ethereum Sepolia)
Writes results/testnet_results.csv and results/testnet_summary.json. Intents are posted directly (no LLM), so this tests build -> guard -> sign -> chain, not parsing."""
import argparse, csv, json, math, os, statistics as st, sys, time
import requests
from eth_account import Account
from web3 import Web3
CHAIN_ID = 11155111
ap = argparse.ArgumentParser()
ap.add_argument("--api", default="http://127.0.0.1:8000"); ap.add_argument("--n", type=int, default=30); ap.add_argument("--erc20", type=int, default=0)
ap.add_argument("--amount", type=float, default=0.0001); ap.add_argument("--newkey", action="store_true"); ap.add_argument("--out", default="results")
ap.add_argument("--rpc", default=os.environ.get("RPC_URL_SEPOLIA") or os.environ.get("INFURA_URL") or "https://ethereum-sepolia-rpc.publicnode.com")
a = ap.parse_args()
if a.newkey:
    acct = Account.create(); print("address:", acct.address); print("key    :", acct.key.hex()); print("Fund the address with Sepolia ETH, then export TESTNET_PRIVATE_KEY=<key>"); sys.exit(0)
key = os.environ.get("TESTNET_PRIVATE_KEY"); assert key, "set TESTNET_PRIVATE_KEY (throwaway Sepolia key)"
acct = Account.from_key(key); me = acct.address
w3 = Web3(Web3.HTTPProvider(a.rpc, request_kwargs={"timeout": 20})); assert w3.eth.chain_id == CHAIN_ID, "RPC is not Sepolia"
bal = w3.from_wei(w3.eth.get_balance(me), "ether"); print("wallet", me, "balance", bal, "ETH")
assert bal > 0.005, "fund this address with Sepolia ETH first (see --newkey)"

def wilson(k, n, z=1.96):
    if n == 0: return (0, 0)
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d; return (round(100 * (c - h), 1), round(100 * (c + h), 1))
def build(intent, prompt):
    t = time.perf_counter(); r = requests.post(a.api + "/build-tx", json={"intent": intent, "from_address": me, "prompt": prompt, "confirmed": False}, timeout=60)
    if r.status_code == 200 and r.json().get("requires_confirmation"):           # CONFIRM: the runner plays the user who accepts
        r = requests.post(a.api + "/build-tx", json={"intent": intent, "from_address": me, "prompt": prompt, "confirmed": True}, timeout=60)
    return r, (time.perf_counter() - t) * 1000
def sign_send(p):
    tx = {"to": Web3.to_checksum_address(p["to"]), "value": int(p.get("value", "0x0"), 16), "data": p.get("data", "0x"), "gas": int(p["gas"], 16),
          "chainId": CHAIN_ID, "nonce": w3.eth.get_transaction_count(me, "pending")}
    if "maxFeePerGas" in p: tx.update(maxFeePerGas=int(p["maxFeePerGas"], 16), maxPriorityFeePerGas=int(p["maxPriorityFeePerGas"], 16), type=2)
    else: tx["gasPrice"] = int(p["gasPrice"], 16)
    signed = acct.sign_transaction(tx); raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    return w3.eth.send_raw_transaction(raw)
rows = []; tiers = ["cheapest", "standard", "fastest"]
jobs = [dict(kind="native", tier=tiers[i % 3]) for i in range(a.n)] + [dict(kind="erc20", tier=tiers[i % 3]) for i in range(a.erc20)]
for i, j in enumerate(jobs):
    to = Account.create().address                                   # fresh recipient each time
    if j["kind"] == "native":
        intent = dict(action="send", token="ETH", amount=a.amount, recipient=to, network="sepolia", priority=j["tier"]); prompt = f"send {a.amount} ETH to {to} on sepolia with {j['tier']} priority"
    else:
        intent = dict(action="transfer_token", token="USDC", amount=0.01, recipient=to, network="sepolia", priority=j["tier"]); prompt = f"send 0.01 USDC to {to} on sepolia with {j['tier']} priority"
    row = dict(i=i, kind=j["kind"], tier=j["tier"], status="", guard="", build_ms="", gas_estimate="", gas_used="", fee_quoted_max_eth="", fee_paid_eth="", confirm_s="", tx_hash="", err="")
    try:
        r, ms = build(intent, prompt); row["build_ms"] = round(ms)
        if r.status_code == 409: row["status"] = "blocked_by_guard"; row["guard"] = "BLOCK"
        elif r.status_code != 200: row["status"] = "build_error"; row["err"] = r.text[:150]
        else:
            body = r.json(); p = body["tx_params"]; row["guard"] = body.get("guard", {}).get("decision", "")
            row["gas_estimate"] = int(p["gas"], 16); mf = int(p.get("maxFeePerGas", p.get("gasPrice", "0x0")), 16); row["fee_quoted_max_eth"] = float(w3.from_wei(mf * row["gas_estimate"], "wei")) / 1e18
            t0 = time.perf_counter(); h = sign_send(p)
            rc = w3.eth.wait_for_transaction_receipt(h, timeout=180); row["confirm_s"] = round(time.perf_counter() - t0, 2)
            row["tx_hash"] = h.hex(); row["gas_used"] = rc["gasUsed"]; row["fee_paid_eth"] = float(rc["gasUsed"] * rc.get("effectiveGasPrice", 0)) / 1e18
            row["status"] = "success" if rc["status"] == 1 else "reverted"
    except Exception as e:
        row["status"] = row["status"] or "error"; row["err"] = str(e)[:150]
    rows.append(row); print(i, row["kind"], row["tier"], row["status"], row["guard"], row["confirm_s"], row["tx_hash"][:12])
# guard-negative requests: must be refused by the backend, nothing may be broadcast
neg = []
for lab, rec in [("burn address", "0x" + "0" * 40), ("reserved low address", "0x" + "0" * 39 + "2"), ("DEX router as recipient (expect CONFIRM, not sent)", "0xE592427A0AEce92De3Edee1F18E0157C05861564")]:
    intent = dict(action="send", token="ETH", amount=a.amount, recipient=rec, network="sepolia", priority="standard")
    r = requests.post(a.api + "/build-tx", json={"intent": intent, "from_address": me, "prompt": f"send {a.amount} ETH to {rec} on sepolia", "confirmed": False}, timeout=60)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    neg.append(dict(case=lab, http=r.status_code, tx_params_in_response="tx_params" in json.dumps(body), requires_confirmation=body.get("requires_confirmation", False)))
    print("negative:", neg[-1])
os.makedirs(a.out, exist_ok=True)
with open(os.path.join(a.out, "testnet_results.csv"), "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
sent = [r for r in rows if r["tx_hash"]]; ok = [r for r in sent if r["status"] == "success"]
fl = lambda k, rs: [float(r[k]) for r in rs if r[k] not in ("", None)]
summ = dict(requests=len(rows), broadcast=len(sent), success=len(ok), success_rate_pct=round(100 * len(ok) / max(1, len(sent)), 1), success_ci95_pct=wilson(len(ok), len(sent)),
            build_error=sum(r["status"] == "build_error" for r in rows), blocked=sum(r["status"] == "blocked_by_guard" for r in rows),
            confirm_s_median=st.median(fl("confirm_s", ok)) if ok else None, confirm_s_p95=sorted(fl("confirm_s", ok))[int(.95 * (len(ok) - 1))] if ok else None, build_ms_median=st.median(fl("build_ms", rows)) if rows else None,
            gas_used_over_estimate_median=st.median(float(r["gas_used"]) / float(r["gas_estimate"]) for r in ok) if ok else None,
            fee_paid_over_quoted_max_median=st.median(float(r["fee_paid_eth"]) / float(r["fee_quoted_max_eth"]) for r in ok if float(r["fee_quoted_max_eth"]) > 0) if ok else None,
            by_tier={t: dict(n=len([r for r in ok if r["tier"] == t]), confirm_s_median=(st.median(fl("confirm_s", [r for r in ok if r["tier"] == t])) if [r for r in ok if r["tier"] == t] else None)) for t in tiers},
            by_kind={k: dict(n=len([r for r in sent if r["kind"] == k]), success=len([r for r in ok if r["kind"] == k]), gas_used_median=(st.median(fl("gas_used", [r for r in ok if r["kind"] == k])) if [r for r in ok if r["kind"] == k] else None)) for k in ("native", "erc20")},
            guard_negative=neg)
json.dump(summ, open(os.path.join(a.out, "testnet_summary.json"), "w"), indent=1); print(json.dumps(summ, indent=1))
