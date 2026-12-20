"""
Experiment 2 (real-anchored) -- ITCG on LIVE Gemini parses (out/results.jsonl) + fault injection.
(a) Real LLM statistics on the evaluated prompts. (b) The 12 fault classes injected on top of the REAL
prompts/parses/tx (faults are injected, not observed). Usage: TOKENS_PATH=<repo>/app/config/tokens.json python eval_guard_real.py --results <repo>/out/results.jsonl --out ../results
"""
import argparse, collections, json, math, os, random, statistics as st, sys, time
from decimal import Decimal
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eval_guard as eg
import tx_guard as G

ap = argparse.ArgumentParser(); ap.add_argument("--results", required=True); ap.add_argument("--out", default="../results"); ap.add_argument("--n_fault", type=int, default=400); a = ap.parse_args()
rows = [json.loads(l) for l in open(a.results)]
CLS = {"transfer": "native", "send": "native", "transfer_token": "erc20", "send_token": "erc20", "approve_token": "approve"}
wil = eg.wilson
# ---- (a) real LLM statistics ----
tx_rows = [r for r in rows if r["stage"] in ("guarded", "build_error", "stopped_missing_fields") and r.get("parsed")]
def correct(r):
    e, p = r["expected"], r["parsed"]; act = p["action"]
    tgt = (p["spender"] if act == "approve_token" else p["recipient"]).lower()
    return (CLS.get(act) == e["exp_action"] and tgt == e["exp_target"].lower() and abs(float(p["amount"]) - float(e["exp_amount"])) < 1e-12 and p["network"] == e["exp_network"]
            and (e["exp_action"] == "native" or p["token"].upper() == e["exp_token"]))
n = len(rows); ok_n = sum(correct(r) for r in rows); guarded = [r for r in rows if r["stage"] == "guarded"]
lat = sorted(r["parse_latency_ms"] for r in rows if r.get("parse_latency_ms"))
real = dict(n_prompts=n, categories=dict(collections.Counter(r["category"] for r in rows)), fully_correct=ok_n, fully_correct_ci=[100 * x for x in wil(ok_n, n)],
            parse_errors=sum(1 for r in rows if r.get("parse_error")), priority_unstated=sum(1 for r in rows if r.get("priority_filled") or "priority" in r.get("missing_detected", [])),
            guard_decisions=dict(collections.Counter(r.get("guard_decision") for r in rows)), benign_flagged=sum(1 for r in guarded if r["guard_decision"] != "ALLOW"),
            benign_flagged_ci=[100 * x for x in wil(sum(1 for r in guarded if r["guard_decision"] != "ALLOW"), len(guarded))],
            parse_latency_ms_median=st.median(lat), parse_latency_ms_p95=lat[int(.95 * len(lat))])
print(json.dumps(real, indent=1))
# ---- (b) injection on real base cases ----
base = []
for r in guarded:
    p = r["parsed"]; act = {"send": "transfer", "send_token": "transfer_token"}.get(p["action"].lower(), p["action"].lower())
    tgt_key = "spender" if act == "approve_token" else "recipient"
    i = dict(action=act, token=str(p["token"]).upper(), amount=Decimal(str(p["amount"])), recipient=p["recipient"] if act != "approve_token" else "none", spender=p["spender"] if act == "approve_token" else "none", network=r["resolved_network"])
    base.append(dict(prompt=r["prompt"], intent=i, named=True, a_txt=str(p["amount"])))
rng = random.Random(4242); eg.rng = rng
eg.make_benign = lambda book: (lambda c: dict(prompt=c["prompt"], intent=dict(c["intent"]), named=c["named"], a_txt=c["a_txt"]))(rng.choice(base))
book = json.load(open(os.environ.get("CONTACTS", "contacts.json"))) if os.path.exists(os.environ.get("CONTACTS", "contacts.json")) else [eg.addr() for _ in range(20)]
methods = {"Schema-only (current)": lambda c, b: eg.schema_only(c), "Simulation-only (eth_call)": lambda c, b: eg.sim_only(c), "ITCG (ours, all checks)": lambda c, b: eg.guard(c, b)}
for k in sorted(G.ALL_CHECKS): methods[f"ITCG only {k}"] = (lambda k: (lambda c, b: eg.guard(c, b, {k})))(k)
methods["ITCG grounding only (G1-G5)"] = lambda c, b: eg.guard(c, b, {"G1", "G2", "G3", "G4", "G5"})
methods["ITCG without G8"] = lambda c, b: eg.guard(c, b, G.ALL_CHECKS - {"G8"})
out = dict(real=real, n_base=len(base), n_per_fault=a.n_fault, detect={}, detect_block={}, ci={})
for fk in eg.FAULTS:
    cases = []
    while len(cases) < a.n_fault:
        c = eg.make_fault(fk, book)
        if c is not None: cases.append(c)
    out["detect"][fk] = {}; out["detect_block"][fk] = {}; out["ci"][fk] = {}
    for m, f in methods.items():
        res = [f(c, book) for c in cases]; k = sum(x != G.ALLOW for x in res); kb = sum(x == G.BLOCK for x in res)
        out["detect"][fk][m] = 100 * k / a.n_fault; out["detect_block"][fk][m] = 100 * kb / a.n_fault; out["ci"][fk][m] = [100 * x for x in wil(k, a.n_fault)]
out["macro"] = {m: sum(out["detect"][fk][m] for fk in eg.FAULTS) / len(eg.FAULTS) for m in methods}
out["macro_block"] = {m: sum(out["detect_block"][fk][m] for fk in eg.FAULTS) / len(eg.FAULTS) for m in methods}
c0 = base[0]; tx0 = eg.build_tx(c0["intent"], c0["intent"]["network"]); kt = eg.REPO_TOKENS[c0["intent"]["network"]]
t0 = time.perf_counter()
for _ in range(20000): G.verify(c0["prompt"], c0["intent"], tx0, known_tokens=kt, chain_ids=eg.CHAIN_IDS, address_book=book)
out["guard_latency_us"] = (time.perf_counter() - t0) / 20000 * 1e6
json.dump(out, open(os.path.join(a.out, "guard_real.json"), "w"), indent=1)
main = ["Schema-only (current)", "Simulation-only (eth_call)", "ITCG (ours, all checks)"]
for fk in eg.FAULTS: print(f"{fk:46s}" + "".join(f"{out['detect'][fk][m]:8.1f}" for m in main) + f"   ci_ITCG={out['ci'][fk][main[2]][0]:.1f}-{out['ci'][fk][main[2]][1]:.1f}  block={out['detect_block'][fk][main[2]]:.1f}")
print("MACRO", {m: round(v, 1) for m, v in out["macro"].items()}); print("latency us", round(out["guard_latency_us"], 1))
