import sys, json, os; os.environ["GEMINI_API_KEY"]=os.environ["GOOGLE_API_KEY"]="dummy"; sys.path.insert(0,"..")
from fastapi import FastAPI
from fastapi.testclient import TestClient
import app.api.routes as R
to="0x"+"ab"*20
def fake_build(intent, frm):
    return {"tx_params":{"to":intent["recipient"],"value":hex(int(float(intent["amount"])*1e18)),"data":"0x","chainId":hex(11155111)},"strategy":{}}
R.build_tx_for_wallet=fake_build
app=FastAPI(); app.include_router(R.router); c=TestClient(app)
def call(prompt,intent,conf=False):
    r=c.post("/build-tx",json={"intent":intent,"from_address":"0x"+"11"*20,"prompt":prompt,"confirmed":conf}); return r.status_code, r.json()
i=dict(action="send",token="ETH",amount=0.1,recipient=to,network="sepolia")
print("ALLOW    ",call(f"send 0.1 ETH to {to} on sepolia",i)[0])
bad=dict(i,recipient="0x"+"cd"*20); st,b=call(f"send 0.1 ETH to {to} on sepolia",bad); print("BLOCK    ",st,"| tx in body:","tx_params" in json.dumps(b))
two=f"send 0.1 ETH to {to} on sepolia in 2 hours"; st,b=call(two,i); print("CONFIRM  ",st,b.get("requires_confirmation"),"| tx in body:","tx_params" in b)
st,b=call(two,i,True); print("CONFIRMED",st,"| tx in body:","tx_params" in b)
st,b=call(f"send 0.1 ETH to {to} on sepolia",bad,True); print("BLOCK+confirmed flag (must stay blocked):",st)
