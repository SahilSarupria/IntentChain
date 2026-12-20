"""Shows WHY the old backend serialised requests and that the fix removes it. Two tiny apps with a blocking 0.5 s 'RPC call':
   old style:  async def handler + blocking call   -> event loop blocked, requests run one after another
   new style:  def handler + blocking call         -> FastAPI runs it in a thread pool, requests overlap
This is a mechanism demo with a stand-in delay, NOT a measurement of IntentChain. Real numbers: python e2e_eval.py --scale (see below).
Run: python scale_mechanism_demo.py"""
import threading, time, statistics as st, json
import uvicorn, httpx
from fastapi import FastAPI
DELAY = 0.5
old, new = FastAPI(), FastAPI()
@old.get("/x")
async def o(): time.sleep(DELAY); return {"ok": 1}
@new.get("/x")
def n(): time.sleep(DELAY); return {"ok": 1}
def serve(app, port):
    srv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error")); threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started: time.sleep(0.05)
def load(port, conc, total=16):
    lat = []; lock = threading.Lock()
    def worker(k):
        with httpx.Client(timeout=60) as c:
            for _ in range(k):
                t = time.perf_counter(); c.get(f"http://127.0.0.1:{port}/x"); 
                with lock: lat.append(time.perf_counter() - t)
    t0 = time.perf_counter(); ths = [threading.Thread(target=worker, args=(total // conc,)) for _ in range(conc)]
    [t.start() for t in ths]; [t.join() for t in ths]; wall = time.perf_counter() - t0
    lat.sort(); return dict(rps=round(len(lat) / wall, 2), p50_s=round(lat[len(lat) // 2], 2), p95_s=round(lat[int(.95 * (len(lat) - 1))], 2))
serve(old, 8101); serve(new, 8102); out = {}
for c in (1, 2, 4, 8, 16):
    out[c] = {"async_def_blocking": load(8101, c), "def_threadpool": load(8102, c)}; print(c, out[c])
json.dump(out, open("../results/scale_mechanism_demo.json", "w"), indent=1)
