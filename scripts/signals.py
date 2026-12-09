#!/usr/bin/env python3
"""Tính dữ liệu cho tab "Tín hiệu" (rổ VN100 + EXTRA) từ kho data/store/ohlc (giá điều chỉnh đầy đủ).

Ghi ra:
- site/tickers/<MÃ>.json : toàn bộ lịch sử từng mã (nến, khối lượng, SMA50/150/200, X, RSI, MFI, BBW, RS,
                           bitmask Trend Template, các phiên có tín hiệu)
- site/signals.json      : bảng tóm tắt phiên gần nhất của cả rổ

Chỉ báo:
- X = DEMA(DEMA(Stoch %K(10), alpha=0.20), alpha=0.13); %K(10) = 100*(C-LLV(L,10))/(HHV(H,10)-LLV(L,10)),
      DEMA(x, a) = 2*EMA(x) - EMA(EMA(x)). Tái lập từ chart tham khảo, khớp 7 mã đối chiếu tới +-0.06 điểm.
- SMA50/150/200 của giá đóng cửa điều chỉnh; RSI(14) Wilder; MFI(14); BBW = 4*độ lệch chuẩn(20)/SMA20*100 (%).
- RS Rating 1–99 (kiểu IBD/Minervini, so với VN-Index không gồm Vingroup, xếp hạng trên toàn HOSE + MSR):
  compute.py tính và ghi data/cache/rs.csv.gz, ở đây chỉ đọc lại.
- Trend Template (Minervini), bitmask "tt" (bit k-1 = tiêu chí k): 1 giá > SMA150 và SMA200; 2 SMA150 > SMA200;
  3 SMA200 cao hơn 22 phiên trước; 4 SMA50 > SMA150 và SMA200; 5 giá > SMA50; 6 giá >= 1,30 x đáy 52 tuần;
  7 giá >= 0,75 x đỉnh 52 tuần (đỉnh/đáy theo giá cao/thấp điều chỉnh, 252 phiên); 8 RS >= 70.

Tín hiệu (marks):
- "x"     : X quay đầu tăng từ một đáy <= 10.
- "rsi"   : RSI(14) cắt lên 30.
- "combo" : "x" và "rsi" cùng xảy ra trong 10 phiên gần nhất, ít nhất một xảy ra đúng phiên đó, và độ rộng thị
            trường (% mã HOSE trên SMA50, từ site/data.json) dưới 25% ở phiên đó; mỗi mã nghỉ 10 phiên sau một combo.
            Theo kiểm định A–F (12/2026): cửa sổ 10 phiên cho kết quả tốt nhất so với 1, 3, 5 phiên.
"""
import csv, datetime as dt, glob, json, os, sys
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.environ.get("VNIT_STORE", os.path.join(ROOT, "data", "store"))
SITE = os.environ.get("VNIT_SITE", os.path.join(ROOT, "site"))
RS_CACHE = os.path.join(ROOT, "data", "cache", "rs.csv.gz")
ICT = dt.timezone(dt.timedelta(hours=7))
EXTRA = ["MSR"]     # mã ngoài VN100 vẫn tính (không hiện trong bảng, chỉ hiện khi gõ mã hoặc bấm "Mã tiếp theo")
X_TH = 10.0         # đáy X tối đa để tính là "X quay lên gần 0"
COMBO_W = 10        # cửa sổ (phiên) để X và RSI cùng xảy ra
COOLDOWN = 10       # số phiên nghỉ sau một combo
B50_MAX = 25.0      # độ rộng: % mã HOSE trên SMA50 phải dưới mức này
TT_LOW, TT_HIGH, TT_RS = 1.30, 0.75, 70


# ---------------------------------------------------------------- indicators
def ema_a(x, a):
    return pd.Series(x).ewm(alpha=a, adjust=False).mean().values


def dema_a(x, a):
    e = ema_a(x, a)
    return 2 * e - ema_a(e, a)


def stoch_fast(c, h, l, n=10):
    hh = pd.Series(h).rolling(n, min_periods=1).max().values
    ll = pd.Series(l).rolling(n, min_periods=1).min().values
    rng = hh - ll
    return np.where(rng > 0, 100 * (c - ll) / np.where(rng > 0, rng, 1), 50.0)


def x_line(c, h, l):
    return dema_a(dema_a(stoch_fast(c, h, l, 10), 0.20), 0.13)


def rsi(c, n=14):
    d = np.diff(c, prepend=c[0])
    up = pd.Series(np.maximum(d, 0)).ewm(alpha=1 / n, adjust=False).mean().values
    dn = pd.Series(np.maximum(-d, 0)).ewm(alpha=1 / n, adjust=False).mean().values
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(dn > 0, 100 - 100 / (1 + up / np.where(dn > 0, dn, 1)), 100.0)
    out[:n] = np.nan
    return out


def mfi(c, h, l, v, n=14):
    tp = (h + l + c) / 3
    mf = tp * v
    d = np.diff(tp, prepend=np.nan)
    pos = pd.Series(np.where(d > 0, mf, 0.0)).rolling(n).sum().values
    neg = pd.Series(np.where(d < 0, mf, 0.0)).rolling(n).sum().values
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(pos + neg > 0, 100 * pos / (pos + neg), 50.0)
    out[:n] = np.nan
    return out


def bbw(c, n=20, k=2.0):
    s = pd.Series(c)
    m = s.rolling(n).mean()
    sd = s.rolling(n).std(ddof=0)
    return (2 * k * sd / m * 100).values


# ---------------------------------------------------------------- data
def read_names(meta):
    names, secs = {}, {}
    for fn in ("sectors_fiinpro.csv", "sectors_fiinpro_hnx.csv"):
        p = os.path.join(ROOT, "data", fn)
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    c = (r.get("ma") or "").strip().upper()
                    if c and c not in names:
                        names[c] = (r.get("ten") or "").strip()
                        secs[c] = (r.get("nganh_l2") or "").strip()
    for c, x in (meta.get("listed") or {}).items():
        names.setdefault(c, x.get("name") or c)
    return names, secs


def read_breadth():
    """% mã HOSE đóng cửa trên SMA50 theo ngày, từ site/data.json (compute.py chạy trước)."""
    p = os.path.join(SITE, "data.json")
    try:
        js = json.load(open(p, encoding="utf-8"))
        return {d: v for d, v in zip(js["dates"], js["breadth"]["p50"]) if v is not None}
    except Exception as e:
        print(f"signals: không đọc được độ rộng thị trường từ {p}: {e}", file=sys.stderr)
        return {}


def read_rs():
    try:
        return pd.read_csv(RS_CACHE, index_col=0, dtype={0: str})
    except Exception as e:
        print(f"signals: không đọc được RS từ {RS_CACHE}: {e}", file=sys.stderr)
        return None


def load_code(code):
    p = os.path.join(STORE, "ohlc", f"{code}.csv")
    if not os.path.exists(p):
        return None
    d = pd.read_csv(p, dtype={"date": str}).dropna(subset=["c"]).sort_values("date")
    d = d[~d["date"].duplicated(keep="last")].reset_index(drop=True)
    return d if len(d) >= 30 else None


def sma(x, n):
    return pd.Series(x).rolling(n, min_periods=n).mean().values


def r2(a, n=2):
    return [None if (v is None or not np.isfinite(v)) else round(float(v), n) for v in a]


def ival(v):
    return None if not np.isfinite(v) else int(v)


# ---------------------------------------------------------------- tín hiệu, Trend Template
def recent(flag, w):
    return pd.Series(flag.astype(int)).rolling(w, min_periods=1).max().values.astype(bool)


def signals(X, R, b50):
    n = len(X)
    xup = np.zeros(n, bool)
    xup[2:] = (X[1:-1] <= X[:-2]) & (X[1:-1] <= X_TH) & (X[2:] > X[1:-1])
    Rf = np.nan_to_num(R, nan=50)
    r30 = np.r_[False, (Rf[1:] > 30) & (Rf[:-1] <= 30)]
    hit = recent(xup, COMBO_W) & recent(r30, COMBO_W) & (xup | r30) & (np.nan_to_num(b50, nan=100) < B50_MAX)
    combo, last = np.zeros(n, bool), -10 ** 9
    for t in np.where(hit)[0]:
        if t - last >= COOLDOWN:
            combo[t], last = True, t
    return {"x": xup, "rsi": r30, "combo": combo}


def trend_template(c, h, l, s50, s150, s200, rs):
    """Bitmask 8 tiêu chí Trend Template theo từng phiên (thiếu dữ liệu -> không đạt)."""
    hi52 = pd.Series(h).rolling(252, min_periods=120).max().values
    lo52 = pd.Series(l).rolling(252, min_periods=120).min().values
    s200p = np.r_[np.full(22, np.nan), s200[:-22]][:len(s200)]
    with np.errstate(invalid="ignore"):
        crit = [(c > s150) & (c > s200), s150 > s200, s200 > s200p, (s50 > s150) & (s50 > s200),
                c > s50, c >= TT_LOW * lo52, c >= TT_HIGH * hi52, rs >= TT_RS]
    m = np.zeros(len(c), dtype=int)
    for k, f in enumerate(crit):
        m |= f.astype(int) << k
    return m


def compute_code(d, breadth, rs_col):
    o, h, l, c = (d[k].values.astype(float) for k in ("o", "h", "l", "c"))
    craw = d["craw"].values.astype(float) if "craw" in d else c
    v = d["v"].values.astype(float)
    va = np.where(c > 0, v * craw / c, v)       # khối lượng điều chỉnh (giữ nguyên giá trị giao dịch)
    X, R = x_line(c, h, l), rsi(c, 14)
    s50, s150, s200 = sma(c, 50), sma(c, 150), sma(c, 200)
    b50 = np.array([breadth.get(x, np.nan) for x in d["date"]], dtype=float)
    RS = rs_col.reindex(d["date"]).values.astype(float) if rs_col is not None else np.full(len(d), np.nan)
    return dict(o=o, h=h, l=l, c=c, va=va, vma=pd.Series(va).rolling(20, min_periods=5).mean().values,
                s50=s50, s150=s150, s200=s200, X=X, R=R, M=mfi(c, h, l, va, 14), B=bbw(c, 20, 2.0),
                RS=RS, TT=trend_template(c, h, l, s50, s150, s200, RS), sig=signals(X, R, b50),
                ret=np.r_[np.nan, c[1:] / c[:-1] - 1] * 100, dX=np.r_[np.nan, np.diff(X)])


def main():
    meta = json.load(open(os.path.join(STORE, "meta.json"), encoding="utf-8"))
    vn100 = sorted(meta.get("VN100", []))
    names, secs = read_names(meta)
    breadth, rsdf = read_breadth(), read_rs()
    outdir = os.path.join(SITE, "tickers")
    os.makedirs(outdir, exist_ok=True)
    for f in glob.glob(os.path.join(outdir, "*.json")):
        os.remove(f)

    rows, missing, last_all = [], [], ""
    for code in sorted(set(vn100) | set(EXTRA)):
        d = load_code(code)
        if d is None:
            if code in vn100:
                missing.append(code)
            continue
        r = compute_code(d, breadth, rsdf[code] if (rsdf is not None and code in rsdf) else None)
        dates = d["date"].tolist()
        js = {
            "c": code, "n": names.get(code, code), "sec": secs.get(code, ""), "d": dates,
            "o": r2(r["o"], 3), "h": r2(r["h"], 3), "l": r2(r["l"], 3), "cl": r2(r["c"], 3),
            "v": [int(round(x)) for x in r["va"]], "vma": r2(r["vma"], 0),
            "sma50": r2(r["s50"], 3), "sma150": r2(r["s150"], 3), "sma200": r2(r["s200"], 3),
            "rs": [ival(x) for x in r["RS"]], "tt": [int(x) for x in r["TT"]],
            "x": r2(r["X"]), "rsi": r2(r["R"]), "mfi": r2(r["M"]), "bbw": r2(r["B"]),
            "marks": {k: np.where(f)[0].tolist() for k, f in r["sig"].items()},
        }
        with open(os.path.join(outdir, f"{code}.json"), "w", encoding="utf-8") as f:
            json.dump(js, f, ensure_ascii=False, separators=(",", ":"))
        if code in vn100:
            last_all = max(last_all, dates[-1])
        i = len(dates) - 1
        rows.append({
            "c": code, "n": names.get(code, code), "sec": secs.get(code, ""), "date": dates[-1],
            "p": round(float(r["c"][i]), 2), "chg": r2([r["ret"][i]])[0],
            "x": r2([r["X"][i]])[0], "dx": r2([r["dX"][i]])[0], "rsi": r2([r["R"][i]])[0],
            "mfi": r2([r["M"][i]])[0], "bbw": r2([r["B"][i]])[0],
            "rs": ival(r["RS"][i]), "rs4w": ival(r["RS"][i - 20]) if i >= 20 else None,
            "tt": bin(int(r["TT"][i])).count("1"),
            "sig": [k for k, f in r["sig"].items() if f[i]], "extra": code not in vn100,
        })
    for row in rows:
        row["stale"] = row["date"] < last_all
        if row["stale"]:
            row["sig"] = []
    out = {"last_date": last_all, "generated_at": dt.datetime.now(ICT).isoformat(timespec="minutes"),
           "n": sum(1 for r in rows if not r["extra"]), "b50": breadth.get(last_all), "b50_max": B50_MAX,
           "missing": missing, "rows": rows}
    with open(os.path.join(SITE, "signals.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    n_c = sum(1 for r in rows if "combo" in r["sig"] and not r["extra"])
    print(f"signals: {len(rows)} mã, phiên {last_all}, {n_c} mã có combo; thiếu dữ liệu: {missing}")


if __name__ == "__main__":
    main()
