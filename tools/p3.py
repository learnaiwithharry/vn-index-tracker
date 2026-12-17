import requests, time, datetime as dt
UA={"User-Agent":"Mozilla/5.0 Chrome/130","Accept":"application/json"}
def ts(d,h=0): return int(dt.datetime.fromisoformat(d).replace(hour=h,tzinfo=dt.timezone(dt.timedelta(hours=7))).timestamp())
def g(u):
    try:
        r=requests.get(u,headers=UA,timeout=25); j=r.json() if r.ok else r.text[:200]
        if isinstance(j,dict) and 't' in j: 
            t=j['t']; return f"{r.status_code} n={len(t)} first={dt.datetime.fromtimestamp(t[0]) if t else None} last={dt.datetime.fromtimestamp(t[-1]) if t else None} sample o/h/l/c={[j.get(k,[None])[:2] for k in ('o','h','l','c')]}"
        return f"{r.status_code} {str(j)[:300]}"
    except Exception as e: return f"ERR {e}"
for res in ("1","5","15","60"):
    for d in ("2020-06-02","2022-06-02","2024-06-03","2025-06-02","2026-06-02","2026-12-16"):
        for kind,sym in (("index","VNINDEX"),("stock","VIC")):
            u=f"https://services.entrade.com.vn/chart-api/v2/ohlcs/{kind}?from={ts(d,8)}&to={ts(d,16)}&symbol={sym}&resolution={res}"
            print("DNSE",res,d,sym,g(u))
for res in ("1","5","15","60"):
    for d in ("2020-06-02","2024-06-03","2026-06-02","2026-12-16"):
        u=f"https://dchart-api.vndirect.com.vn/dchart/history?resolution={res}&symbol=VNINDEX&from={ts(d,8)}&to={ts(d,16)}"
        print("VND",res,d,g(u))
print("VNDdaily", g("https://api-finfo.vndirect.com.vn/v4/vnmarket_prices?sort=date&q=code:VNINDEX~date:gte:2026-12-10&size=2"))
print("DNSEdaily", g(f"https://services.entrade.com.vn/chart-api/v2/ohlcs/index?from={ts('2020-01-01')}&to={ts('2026-12-17',16)}&symbol=VNINDEX&resolution=1D"))
