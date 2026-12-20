"""app/services/guard_hook.py -- glue that puts ICS and ITCG on the live /build-tx path (Option A)."""
import json, os
from app.services import tx_guard
from app.services.chain_selector import select_chain, ChainCandidate

# measured median block times (s) from the live collection; blocks-to-inclusion per tier
BLOCK_TIME_S = {"ethereum": 12.0, "sepolia": 12.0, "polygon": 1.5, "arbitrum": 0.27, "optimism": 2.0, "bsc": 0.45}
TIER_BLOCKS = {"cheapest": 3, "standard": 2, "fastest": 1}
SEEN_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "seen_recipients.json")
STRICT_NEW_RECIPIENT = os.environ.get("ITCG_STRICT_NEW_RECIPIENT", "0") == "1"   # G10 on/off (adds a confirm for every first-time recipient)
CONTACTS_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "contacts.json")   # optional: {"alice": "0x..", ...}


def _address_book(wallet: str | None):
    try:
        data = json.load(open(CONTACTS_PATH))
        return [v for v in (data.get(wallet.lower(), data) if wallet else data).values() if isinstance(v, str) and v.startswith("0x")]
    except Exception:
        return []


def _seen(wallet):
    try: return json.load(open(SEEN_PATH)).get((wallet or "").lower(), [])
    except Exception: return []


def record_recipient(wallet: str | None, target: str | None):
    """Call only after a transaction was released to the client (ALLOW, or CONFIRM that the user accepted)."""
    if not wallet or not target: return
    try:
        try: data = json.load(open(SEEN_PATH))
        except Exception: data = {}
        lst = data.setdefault(wallet.lower(), [])
        if target.lower() not in lst: lst.append(target.lower())
        os.makedirs(os.path.dirname(SEEN_PATH), exist_ok=True); json.dump(data, open(SEEN_PATH, "w"))
    except Exception:
        pass


def guard_transaction(prompt: str, intent: dict, tx_params: dict, from_address: str | None = None) -> dict:
    """Run ITCG on the unsigned tx. Never raises: on internal error returns CONFIRM (fail-safe)."""
    from app.blockchain import erc20
    from app.config.networks import NETWORKS, normalize_network
    try:
        net = normalize_network(intent.get("network"))
        known = erc20.known_tokens_for_network(net)
        chain_ids = {k: v["chain_id"] for k, v in NETWORKS.items()}
        res = tx_guard.verify(prompt or "", intent, tx_params, known_tokens=known, chain_ids=chain_ids, address_book=_address_book(from_address),
                             seen_recipients=_seen(from_address) if STRICT_NEW_RECIPIENT else None)
        by_chain = {v["chain_id"]: k for k, v in NETWORKS.items()}
        by_addr = {m["address"].lower(): (s, m["decimals"]) for s, m in known.items()}
        return {"decision": res.decision, "summary": tx_guard.describe(tx_params, by_chain, by_addr),
                "findings": [{"check": f.check, "code": f.code, "severity": f.severity, "message": f.message} for f in res.findings]}
    except Exception as exc:     # fail-safe, but visible
        return {"decision": "CONFIRM", "summary": "", "findings": [{"check": "GUARD", "code": "GUARD_ERROR", "severity": "CONFIRM", "message": f"Guard could not run: {exc}"}]}


def _balance_ok(n: str, intent: dict, from_address: str, is_token: bool, amount: float) -> bool:
    from app.blockchain.rpc import get_w3
    from app.blockchain import erc20
    try:
        w3 = get_w3(n)
        if is_token:
            addr, dec = erc20.resolve_token_address(n, intent.get("token"))
            return addr is not None and float(erc20.get_token_balance(w3, addr, from_address, dec)["balance"]) >= amount
        return float(erc20.get_native_balance(w3, from_address)) >= amount
    except Exception:
        return False


def pick_network(intent: dict, from_address: str, networks=("ethereum", "arbitrum", "optimism", "polygon", "bsc")) -> dict:
    """ICS-M selection used when the user did not name a network. Returns {"network", "explanation", "excluded"}."""
    from app.blockchain.gas_oracle import resolve_tier
    from app.services.chain_selector import candidates_from_live, select_chain, usd_value
    tier = resolve_tier(intent.get("priority"), intent.get("gas_mode"))
    cands = candidates_from_live(intent, from_address, list(networks))
    value, assumed = usd_value(intent)
    sel = select_chain(cands, tier, value, normalization="materiality")
    note = f" (transfer value could not be priced; assumed ${value:.0f})" if assumed else ""
    return {"network": sel.network, "explanation": sel.explanation + note, "excluded": sel.excluded}
