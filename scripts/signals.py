#!/usr/bin/env python3
"""Tính các chỉ báo của tab "Tín hiệu" cho rổ VN100, từ kho data/store/ohlc (giá điều chỉnh đầy đủ).

Ghi ra:
- site/tickers/<MÃ>.json : chuỗi ~1 năm gần nhất của từng mã (nến, khối lượng, X, RSI, MFI, BBW, dấu tín hiệu)
- site/signals.json      : bảng tóm tắt phiên gần nhất của cả rổ

Chỉ báo:
- X   = DEMA(DEMA(Stoch %K(10), alpha=0.20), alpha=0.13); Stoch %K(10) = 100*(C-LLV(L,10))/(HHV(H,10)-LLV(L,10)).
        DEMA(x, a) = 2*EMA(x) - EMA(EMA(x)), EMA hệ số a (a=0.20 tương đương EMA 9 phiên; a=0.13 ~ 14,4 phiên).
        Tái lập từ chart tham khảo: khớp nhãn giá trị cuối của 7 mã đối chiếu tới +-0.06 điểm.
- SMA50, SMA150, SMA200 của giá đóng cửa điều chỉnh; RSI(14) kiểu Wilder; MFI(14);
  BBW = độ rộng dải Bollinger(20, 2) = 4*độ lệch chuẩn/SMA20*100 (%).
- Tín hiệu duy nhất "combo" (theo kiểm định A–F, 12/2026): X quay đầu tăng từ đáy <= 10 VÀ RSI(14) cắt lên 30,
  cả hai xảy ra trong 10 phiên gần nhất và ít nhất một xảy ra đúng phiên đó, KÈM độ rộng thị trường
  (% mã HOSE đóng cửa trên SMA50, lấy từ site/data.json do compute.py tính) dưới 25% ở phiên đó.
  Sau một tín hiệu, mã đó nghỉ 10 phiên mới xét tín hiệu mới.
- RS Rating 1–99 (kiểu IBD/Minervini, so với VN-Index không gồm Vingroup, xếp hạng trên toàn HOSE + MSR):
  compute.py tính và ghi data/cache/rs.csv.gz, ở đây chỉ đọc lại.
- Trend Template (Minervini), 8 tiêu chí theo từng phiên, lưu dạng bitmask "tt" (bit k-1 = tiêu chí k):
  1 giá > SMA150 và SMA200; 2 SMA150 > SMA200; 3 SMA200 cao hơn 22 phiên trước; 4 SMA50 > SMA150 và SMA200;
  5 giá > SMA50; 6 giá >= 1,30 x đáy 52 tuần; 7 giá >= 0,75 x đỉnh 52 tuần (đỉnh/đáy theo giá cao/thấp điều chỉnh,
  252 phiên); 8 RS >= 70.
"""
import csv, datetime as dt, glob, json, os, sys
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.environ.get("VNIT_STORE", os.path.join(ROOT, "data", "store"))
SITE = os.environ.get("VNIT_SITE", os.path.join(ROOT, "site"))
ICT = dt.timezone(dt.timedelta(hours=7))
KEEP = None         # đưa toàn bộ lịch sử (từ 2020) để xem lùi về quá khứ; trang chỉ cho kéo về tới Mốc 0 31/03/2020
EXTRA = ["MSR"]     # mã ngoài VN100 vẫn tính (không hiện trong bảng, chỉ hiện khi gõ mã hoặc bấm "Mã tiếp theo")
X_TH = 10.0        # đáy X tối đa để tính là "X quay lên gần 0"
COMBO_W = 10       # cửa sổ (phiên) để X và RSI cùng xảy ra
COOLDOWN = 10      # số phiên nghỉ sau một tín hiệu
B50_MAX = 25.0     # ngưỡng độ rộng: % mã HOSE trên SMA50 phải dưới mức này
RS_CACHE = os.path.join(ROOT, "data", "cache", "rs.csv.gz")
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
def read_names():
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
    return names, secs


def load_code(code):
    p = os.path.join(STORE, "ohlc", f"{code}.csv")
    if not os.path.exists(p):
        return None
    d = pd.read_csv(p, dtype={"date": str}).dropna(subset=["c"]).sort_values("date")
    d = d[~d["date"].duplicated(keep="last")].reset_index(drop=True)
    return d if len(d) >= 30 else None


def r2(a, n=2):
    return [None if (v is None or not np.isfinite(v)) else round(float(v), n) for v in a]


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


def trend_template(c, h, l, s50, s150, s200, rs):
    """Bitmask 8 tiêu chí Trend Template theo từng phiên (NaN -> không đạt)."""
    hi52 = pd.Series(h).rolling(252, min_periods=120).max().values
    lo52 = pd.Series(l).rolling(252, min_periods=120).min().values
    s200p = np.r_[np.full(22, np.nan), s200[:-22]] if len(s200) > 22 else np.full(len(s200), np.nan)
    with np.errstate(invalid="ignore"):
        crit = [
            (c > s150) & (c > s200),
            s150 > s200,
            s200 > s200p,
            (s50 > s150) & (s50 > s200),
            c > s50,
            c >= TT_LOW * lo52,
            c >= TT_HIGH * hi52,
            rs >= TT_RS,
        ]
    m = np.zeros(len(c), dtype=int)
    for k, f in enumerate(crit):
        m |= np.nan_to_num(f, nan=0).astype(bool).astype(int) << k
    return m


def recent(flag, w):
    return pd.Series(flag.astype(int)).rolling(w, min_periods=1).max().values.astype(bool)


def combo_flags(X, R, b50):
    """X quay lên từ đáy <= X_TH + RSI cắt lên 30 trong COMBO_W phiên, độ rộng < B50_MAX, nghỉ COOLDOWN phiên."""
    n = len(X)
    xt = np.zeros(n, bool)
    xt[2:] = (X[1:-1] <= X[:-2]) & (X[1:-1] <= X_TH) & (X[2:] > X[1:-1])
    Rf = np.nan_to_num(R, nan=50)
    r30 = np.r_[False, (Rf[1:] > 30) & (Rf[:-1] <= 30)]
    hit = recent(xt, COMBO_W) & recent(r30, COMBO_W) & (xt | r30)
    out = np.zeros(n, bool)
    last = -10 ** 9
    for t in np.where(hit)[0]:
        if t - last < COOLDOWN:
            continue
        if not (np.isfinite(b50[t]) and b50[t] < B50_MAX):
            continue
        out[t] = True
        last = t
    return out


def compute_code(d, breadth=None, rs_col=None):
    o, h, l, c = (d[k].values.astype(float) for k in ("o", "h", "l", "c"))
    craw = d["craw"].values.astype(float) if "craw" in d else c
    v = d["v"].values.astype(float)
    # khối lượng điều chỉnh tương ứng với giá điều chỉnh (giữ nguyên giá trị giao dịch)
    va = np.where(c > 0, v * craw / c, v)
    X = x_line(c, h, l)
    R = rsi(c, 14)
    M = mfi(c, h, l, va, 14)
    B = bbw(c, 20, 2.0)
    vma = pd.Series(va).rolling(20, min_periods=5).mean().values
    s50 = pd.Series(c).rolling(50, min_periods=50).mean().values
    s150 = pd.Series(c).rolling(150, min_periods=150).mean().values
    s200 = pd.Series(c).rolling(200, min_periods=200).mean().values
    pc = np.r_[np.nan, c[:-1]]
    ret = (c / pc - 1) * 100
    dX = np.r_[np.nan, np.diff(X)]
    b50 = np.array([(breadth or {}).get(x, np.nan) for x in d["date"]], dtype=float)
    sig = {"combo": combo_flags(X, R, b50)}
    RS = (rs_col.reindex(d["date"]).values.astype(float) if rs_col is not None
          else np.full(len(d), np.nan))
    TT = trend_template(c, h, l, s50, s150, s200, RS)
    return dict(o=o, h=h, l=l, c=c, va=va, vma=vma, s50=s50, s150=s150, s200=s200, b50=b50, RS=RS, TT=TT, X=X, R=R, M=M, B=B, ret=ret, dX=dX, sig=sig)


def main():
    meta = json.load(open(os.path.join(STORE, "meta.json"), encoding="utf-8"))
    vn100 = sorted(meta.get("VN100", []))
    codes = sorted(set(vn100) | set(EXTRA))
    names, secs = read_names()
    breadth = read_breadth()
    rsdf = read_rs()
    for c, x in (meta.get("listed") or {}).items():
        names.setdefault(c, x.get("name") or c)
    outdir = os.path.join(SITE, "tickers")
    os.makedirs(outdir, exist_ok=True)
    for f in glob.glob(os.path.join(outdir, "*.json")):
        os.remove(f)

    rows, missing, last_all = [], [], ""
    for code in codes:
        d = load_code(code)
        if d is None:
            if code in vn100:
                missing.append(code)
            continue
        r = compute_code(d, breadth, rsdf[code] if (rsdf is not None and code in rsdf) else None)
        dates = d["date"].tolist()
        k0 = 0 if KEEP is None else max(0, len(dates) - KEEP)
        sl = slice(k0, None)
        marks = {k: [int(i - k0) for i in np.where(v)[0] if i >= k0] for k, v in r["sig"].items()}
        js = {
            "c": code, "n": names.get(code, code), "sec": secs.get(code, ""),
            "d": dates[k0:],
            "o": r2(r["o"][sl], 3), "h": r2(r["h"][sl], 3), "l": r2(r["l"][sl], 3), "cl": r2(r["c"][sl], 3),
            "v": [int(round(x)) for x in r["va"][sl]], "vma": r2(r["vma"][sl], 0),
            "sma50": r2(r["s50"][sl], 3), "sma150": r2(r["s150"][sl], 3), "sma200": r2(r["s200"][sl], 3),
            "rs": [None if not np.isfinite(v) else int(v) for v in r["RS"][sl]], "tt": [int(v) for v in r["TT"][sl]],
            "x": r2(r["X"][sl]), "rsi": r2(r["R"][sl]), "mfi": r2(r["M"][sl]), "bbw": r2(r["B"][sl]),
            "marks": marks,
        }
        with open(os.path.join(outdir, f"{code}.json"), "w", encoding="utf-8") as f:
            json.dump(js, f, ensure_ascii=False, separators=(",", ":"))
        if code in vn100:
            last_all = max(last_all, dates[-1])
        i = len(dates) - 1
        a50, a200 = r["s50"], r["s200"]
        ma = None if not (np.isfinite(a50[i]) and np.isfinite(a200[i])) else (1 if a50[i] > a200[i] else -1)
        prev = None if i < 1 or not (np.isfinite(a50[i - 1]) and np.isfinite(a200[i - 1])) else (1 if a50[i - 1] > a200[i - 1] else -1)
        cross = None if (ma is None or prev is None or ma == prev) else ("up" if ma > 0 else "down")
        today_sig = [k for k in r["sig"] if r["sig"][k][i]]
        rows.append({
            "c": code, "n": names.get(code, code), "sec": secs.get(code, ""), "date": dates[-1],
            "p": round(float(r["c"][i]), 2), "chg": r2([r["ret"][i]])[0],
            "x": r2([r["X"][i]])[0], "dx": r2([r["dX"][i]])[0], "rsi": r2([r["R"][i]])[0],
            "mfi": r2([r["M"][i]])[0], "bbw": r2([r["B"][i]])[0], "sig": today_sig,
            "ma": ma, "cross": cross, "extra": code not in vn100,
            "rs": None if not np.isfinite(r["RS"][i]) else int(r["RS"][i]),
            "rs4w": None if i < 20 or not np.isfinite(r["RS"][i - 20]) else int(r["RS"][i - 20]),
            "tt": bin(int(r["TT"][i])).count("1"),
        })
    for row in rows:
        row["stale"] = row["date"] < last_all
        if row["stale"]:
            row["sig"] = []
    out = {"last_date": last_all, "generated_at": dt.datetime.now(ICT).isoformat(timespec="minutes"),
           "n": sum(1 for r in rows if not r["extra"]),
           "b50": breadth.get(last_all), "b50_max": B50_MAX, "missing": missing, "rows": rows, "vn100": vn100}
    with open(os.path.join(SITE, "signals.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    n_sig = sum(1 for r in rows if r["sig"] and not r["extra"])
    print(f"signals: {len(rows)} mã, phiên {last_all}, {n_sig} mã có tín hiệu; thiếu dữ liệu: {missing}")


if __name__ == "__main__":
    main()
