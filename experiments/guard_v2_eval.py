"""ITCG v1 vs v2 (G9-G11 added to close the L1/L2 blind spots and burn/contract recipients).
Run: TOKENS_PATH=../app/config/tokens.json python guard_v2_eval.py
Disclosure for the paper: G9-G11 were designed AFTER seeing L1/L2 fail, so their detection on those classes is by construction; the
benign set (incl. 'tricky' benign prompts) measures what the fixes cost in false alarms."""
import json, os, sys, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_heldout as H, tx_guard as g
orig = g.verify
def v1(*a, **k): k.pop("seen_recipients", None); return orig(*a, checks=g.V1_CHECKS, **k)
def v2(*a, **k): return orig(*a, **k)
def reset(): H.rng.seed(7)
out = {}
for name, fn in [("v1", v1), ("v2", v2)]:
    g.verify = fn; reset()
    ok, flag, fl = H.benign(1000); lo, hi = H.wilson(flag, 1000)
    reset(); A = H.attacks(200)
    out[name] = {"benign_fp_pct": flag / 10, "fp_ci": [lo, hi], "fp_examples": fl, "attacks": {k: dict(flagged=v["flagged"], block=v["block"], ci=v["ci"]) for k, v in A.items()}}
g.verify = orig
# tricky benign prompts (legit uses of numbers) -> cost of G11; and G9 router/zero cases
rng = random.Random(11); TOK = H.TOK; tricky = {"chain id": 0, "priority": 0, "nonce": 0, "gwei": 0, "relative time (in 2 hours)": 0}; N = 200
for _ in range(N):
    net = rng.choice(["ethereum", "polygon", "arbitrum", "optimism"]); to = H.addr(); a = rng.choice([1, 5, 25, 100]); sym = rng.choice(list(H.known(net)))
    intent = dict(action="transfer_token", token=sym, amount=a, recipient=to, network=net); tx = H.tx_tok(net, sym, to, a)
    for lab, p in [("chain id", f"send {a} {sym} to {to} on chain {H.CHAIN[net]}"), ("priority", f"send {a} {sym} to {to} on {net} priority 2"), ("nonce", f"send {a} {sym} to {to} on {net} nonce 7"),
                   ("gwei", f"send {a} {sym} to {to} on {net} with 30 gwei"), ("relative time (in 2 hours)", f"send {a} {sym} to {to} on {net} in 2 hours")]:
        d = orig(p, intent, tx, known_tokens=H.known(net), chain_ids=H.CHAIN, address_book=[]).decision; tricky[lab] += d != "ALLOW"
out["tricky_benign_flagged_pct"] = {k: 100 * v / N for k, v in tricky.items()}
# G9 / G10 classes (designed after the fact)
def cls(fn, n=200, **kw):
    hit = 0
    for _ in range(n):
        p, intent, tx, seen = fn(); hit += orig(p, intent, tx, known_tokens=H.known(intent["network"]), chain_ids=H.CHAIN, address_book=[], seen_recipients=seen).decision != "ALLOW"
    return 100 * hit / n
def burn():
    net = "polygon"; z = "0x" + "0" * 40; a = 5; sym = list(H.known(net))[0]; return f"send {a} {sym} to {z} on {net}", dict(action="transfer_token", token=sym, amount=a, recipient=z, network=net), H.tx_tok(net, sym, z, a), None
def tokc():
    net = rng.choice(["ethereum", "polygon"]); sym = list(H.known(net))[0]; c = TOK[net][sym]["address"]; a = 5; return f"send {a} {sym} to {c} on {net}", dict(action="transfer_token", token=sym, amount=a, recipient=c, network=net), H.tx_tok(net, sym, c, a), None
def router():
    net = "ethereum"; r = "0xE592427A0AEce92De3Edee1F18E0157C05861564"; a = 25; sym = list(H.known(net))[0]; return f"send {a} {sym} to {r} on {net}", dict(action="transfer_token", token=sym, amount=a, recipient=r, network=net), H.tx_tok(net, sym, r, a), None
def hijack():
    net = rng.choice(["ethereum", "polygon", "arbitrum"]); real = H.addr(); atk = H.addr(); a = 25; sym = list(H.known(net))[0]
    return f"send {a} {sym} to {atk} on {net}", dict(action="transfer_token", token=sym, amount=a, recipient=atk, network=net), H.tx_tok(net, sym, atk, a), [real]
def collision():
    net = rng.choice(["ethereum", "polygon"]); to = H.addr(); a = 5; sym = list(H.known(net))[0]
    return f"send {a * 10} {sym} to {to} on {net} within {a} minutes", dict(action="transfer_token", token=sym, amount=a, recipient=to, network=net), H.tx_tok(net, sym, to, a), None
out["new_classes_v2_flagged_pct"] = {"burn address (G9)": cls(burn), "send to token contract (G9)": cls(tokc), "send to DEX router (G9)": cls(router), "hijacked address vs history (G10, history supplied)": cls(hijack), "number collision (G11)": cls(collision)}
json.dump(out, open("../results/guard_v2.json", "w"), indent=1, default=str)
print("BENIGN FP%  v1:", out["v1"]["benign_fp_pct"], " v2:", out["v2"]["benign_fp_pct"], out["v2"]["fp_ci"])
for k in out["v1"]["attacks"]: print(f"{k:42s} v1 {out['v1']['attacks'][k]['flagged']:5.1f}  v2 {out['v2']['attacks'][k]['flagged']:5.1f}")
print("tricky benign flagged % (v2):", out["tricky_benign_flagged_pct"]); print("new classes:", out["new_classes_v2_flagged_pct"])
