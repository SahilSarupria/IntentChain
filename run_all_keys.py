"""Run run_live_eval.py across many Gemini keys, moving to the next key when one is
invalid, out of quota, or errors. Progress is kept in out/results.jsonl (resumable).
Usage (from repo root):  python run_all_keys.py        keys are read from keys.txt (one per line)
"""
import json, os, subprocess, sys, time, urllib.request, urllib.error
TARGET = 157
def done():
    ids = set()
    try:
        for l in open("out/results.jsonl", encoding="utf-8"):
            try: j = json.loads(l)
            except Exception: continue
            if not j.get("parse_error") and j.get("parsed") is not None: ids.add(j["id"])
    except FileNotFoundError: pass
    return len(ids)
def key_ok(k):
    try:
        urllib.request.urlopen(f"https://generativelanguage.googleapis.com/v1beta/models?key={k}", timeout=20); return True
    except urllib.error.HTTPError as e: print(f"   key rejected (HTTP {e.code})"); return False
    except Exception as e: print(f"   key check failed: {e}"); return False
keys = []
for l in open("keys.txt"):
    l = l.strip()
    if l and not l.startswith("#") and l not in keys: keys.append(l)
print(f"{len(keys)} keys; {done()}/{TARGET} prompts done")
for i, k in enumerate(keys, 1):
    if done() >= TARGET: break
    print(f"\n=== key {i}/{len(keys)} ({k[:6]}...) ; {done()}/{TARGET} done ===")
    if not key_ok(k): continue
    env = dict(os.environ, GEMINI_API_KEY=k, GOOGLE_API_KEY=k)
    before = done()
    try: subprocess.run([sys.executable, "run_live_eval.py", "--sleep", "6"], env=env)
    except Exception as e: print("   run failed:", e)
    print(f"   key {i} added {done() - before} prompts")
    time.sleep(3)
print(f"\nFINISHED: {done()}/{TARGET} prompts parsed. " + ("All done." if done() >= TARGET else "Add more keys / re-run later; progress is saved."))