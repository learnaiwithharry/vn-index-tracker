import requests, datetime as dt, json, os
def ts(d,h=0): return int(dt.datetime.fromisoformat(d).replace(hour=h,tzinfo=dt.timezone(dt.timedelta(hours=7))).timestamp())
H={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130","Accept":"application/json"}
os.makedirs("probe",exist_ok=True)
def get(kind,sym,res,a,b):
    r=requests.get(f"https://services.entrade.com.vn/chart-api/v2/ohlcs/{kind}?from={ts(a)}&to={ts(b,16)}&symbol={sym}&resolution={res}",headers=H,timeout=60); return r.json()
for sym,kind in (("VNINDEX","index"),("VN30","index")):
    json.dump(get(kind,sym,"1D","2019-12-01","2026-12-17"),open(f"probe/{sym}_1D.json","w"))
for sym,kind in (("VNINDEX","index"),("VIC","stock"),("VHM","stock"),("VRE","stock"),("VPL","stock")):
    j=get(kind,sym,"1","2026-08-01","2026-12-17"); print(sym,len(j.get("t") or [])); json.dump(j,open(f"probe/{sym}_1m.json","w"))
