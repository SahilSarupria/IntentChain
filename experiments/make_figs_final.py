import json, os, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 6.5, "axes.linewidth": .6})
R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results"); F = os.path.join(R, "..", "figs")
BLUE, ORANGE, GREY, GREEN, INK = "#1f4e79", "#c05621", "#6b7280", "#2f855a", "#1a202c"

# ---- Fig 1: pipeline (column width) ----
fig, ax = plt.subplots(figsize=(3.45, 2.55)); ax.set_xlim(0, 100); ax.set_ylim(0, 76); ax.axis("off")
def box(x, y, w, h, t, c, new=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.3,rounding_size=1.5", fc="#fff7ed" if new else "#fff", ec=c, lw=1.5 if new else .8))
    ax.text(x + w / 2, y + h / 2, t, ha="center", va="center", fontsize=5.8, color=INK, linespacing=1.15)
def arr(x1, y1, x2, y2, c="#374151", ls="-"):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=6, color=c, lw=.8, linestyle=ls))
W, H = 28, 15
box(1, 48, W, H, "User prompt\n(natural language)", GREY); box(36, 48, W, H, "LLM intent parser\n(slot filling)", BLUE); box(71, 48, W, H, "Chain Selector\n(ICS)", ORANGE, True)
box(1, 14, W, H, "Strategy engine\n+ tx builder", BLUE); box(36, 14, W, H, "Consistency\nGuard (ITCG)", ORANGE, True); box(71, 14, W, H, "ALLOW / CONFIRM /\nBLOCK, then wallet\nsigns", GREEN)
arr(29, 55.5, 36, 55.5); arr(64, 55.5, 71, 55.5); arr(29, 21.5, 36, 21.5); arr(64, 21.5, 71, 21.5)
ax.plot([85, 85, 15, 15], [48, 40, 40, 29.5], color="#374151", lw=.8); arr(15, 33, 15, 29.6)
ax.text(50, 70.5, "wallet balances, fee oracle, prices, RPC health", ha="center", fontsize=5.4, color=ORANGE); arr(85, 69, 85, 63.5, ORANGE, "--")
ax.text(50, 3.3, "prompt text, unsigned-tx bytes, address book", ha="center", fontsize=5.4, color=ORANGE); arr(50, 6.3, 50, 13.5, ORANGE, "--")
fig.savefig(os.path.join(F, "fig1_pipeline.png"), dpi=300, bbox_inches="tight", pad_inches=.03); plt.close(fig)

# ---- Fig 2: regret vs fee sensitivity (real replay) ----
S = json.load(open(os.path.join(R, "replay_selection.json")))["by_CK"]; cks = ["1.0", "25.0", "100.0"]
series = [("Cheapest + constraints", "#9ca3af", "o", 1.0), ("Equal-weight + constraints", "#6b7280", "s", 1.0), ("Fastest + constraints", BLUE, "^", 1.2),
          ("ICS-LN (log-minmax, initial)", "#d69e2e", "D", 1.2), ("ICS-M (materiality, final)", ORANGE, "o", 2.0)]
fig, ax = plt.subplots(figsize=(3.45, 2.2))
for name, c, m, lw in series:
    ys = [S[k][name]["regret"]["mean"] for k in cks]; ax.plot(range(3), ys, color=c, marker=m, lw=lw, ms=3.5, label=name.split(" (")[0] if "ICS" in name else name)
ax.set_xticks(range(3)); ax.set_xticklabels(["1x (baseline)", "25x", "100x"]); ax.set_xlabel("User fee sensitivity (multiplier on the cost term of disutility)"); ax.set_ylabel("Mean regret vs. hindsight oracle")
ax.set_ylim(-.001, .026); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=5.6, loc="upper right", bbox_to_anchor=(1.0, 1.05))
fig.savefig(os.path.join(F, "fig2_regret.png"), dpi=300, bbox_inches="tight", pad_inches=.03); plt.close(fig)

# ---- Fig 3: guard detection by fault class (real-anchored injection) ----
G = json.load(open(os.path.join(R, "guard_real.json"))); faults = list(G["detect"]); ms = ["Schema-only (current)", "Simulation-only (eth_call)", "ITCG (ours, all checks)"]
short = ["F1 amount scale", "F2 amount digit error", "F3 recipient char swap", "F4 stale-context recipient", "F5 address poisoning", "F6 wrong network", "F7 wrong token", "F8 send/approve swap", "F9 unlimited approval", "F10 tx bytes tampered", "F11 prompt injection", "F12 amount hallucinated"]
fig, ax = plt.subplots(figsize=(3.45, 3.1)); h = .27
for k, (m, c, lab) in enumerate(zip(ms, ["#9ca3af", BLUE, ORANGE], ["Schema-only (current pipeline)", "Simulation-only (eth_call)", "ITCG (ours)"])):
    ax.barh([i + (k - 1) * h for i in range(12)], [G["detect"][f][m] for f in faults], h, color=c, label=lab)
ax.set_yticks(range(12)); ax.set_yticklabels(short, fontsize=5.8); ax.invert_yaxis(); ax.set_xlim(0, 100); ax.set_xlabel("Injected faults flagged (CONFIRM or BLOCK), %")
ax.legend(frameon=False, fontsize=5.8, loc="lower center", bbox_to_anchor=(.45, -.34), ncol=3, handlelength=1, columnspacing=.8); ax.spines[["top", "right"]].set_visible(False)
fig.savefig(os.path.join(F, "fig3_guard.png"), dpi=300, bbox_inches="tight", pad_inches=.03); plt.close(fig)
