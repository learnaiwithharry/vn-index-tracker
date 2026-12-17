import requests, datetime as dt
def ts(d,h=0): return int(dt.datetime.fromisoformat(d).replace(hour=h,tzinfo=dt.timezone(dt.timedelta(hours=7))).timestamp())
def g(u,acc=True):
    h={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130"}
    if acc: h["Accept"]="application/json"
    try:
        r=requests.get(u,headers=h,timeout=25)
        try: j=r.json()
        except Exception: return f"{r.status_code} {r.text[:150]}"
        if isinstance(j,dict) and j.get('t'): t=j['t']; return f"{r.status_code} n={len(t)} {dt.datetime.fromtimestamp(t[0])}..{dt.datetime.fromtimestamp(t[-1])}"
        return f"{r.status_code} {str(j)[:150]}"
    except Exception as e: return f"ERR {e}"
for d in ("2026-11-16","2026-10-01","2026-09-01","2026-08-03","2026-07-01","2026-03-02","2025-12-01"):
    for res in ("1","5","15"):
        print("DNSE VIC",res,d,g(f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={ts(d,8)}&to={ts(d,16)}&symbol=VIC&resolution={res}"))
# one call with long range to see earliest returned
print("DNSE VIC 15 long", g(f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={ts('2020-01-01')}&to={ts('2026-12-17',16)}&symbol=VIC&resolution=15"))
print("DNSE VIC 1 long", g(f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={ts('2020-01-01')}&to={ts('2026-12-17',16)}&symbol=VIC&resolution=1"))
for res in ("1","5","15","60","D"):
    for d in ("2020-06-02","2024-06-03","2026-06-02"):
        print("VND VIC",res,d,g(f"https://dchart-api.vndirect.com.vn/dchart/history?resolution={res}&symbol=VIC&from={ts(d,8)}&to={ts(d,16)}",acc=False))
print("VND VNI 1", g(f"https://dchart-api.vndirect.com.vn/dchart/history?resolution=1&symbol=VNINDEX&from={ts('2024-06-03',8)}&to={ts('2024-06-03',16)}",acc=False))
