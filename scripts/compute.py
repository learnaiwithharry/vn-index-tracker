#!/usr/bin/env python3
"""Tính toán từ kho dữ liệu (data/store) ra site/data.json cho trang web.

Phương pháp (tóm tắt):
- Tỷ suất sinh lời ngày của từng mã theo quy ước CHỈ SỐ GIÁ (giống VN-Index): điều chỉnh cho
  chia tách/cổ phiếu thưởng/cổ tức cổ phiếu/quyền mua, KHÔNG cộng lại cổ tức tiền mặt.
- Chỉ số ngành = bình quân gia quyền theo vốn hóa (vốn hóa phiên trước tính theo giá tham chiếu).
  Mã mới niêm yết/chuyển sàn được đưa vào từ phiên giao dịch thứ hai trên HOSE (như VN-Index).
- VN-Index không gồm Vingroup: r_ex = (r_VNIndex - w * r_Vin) / (1 - w), với r_VNIndex là chỉ số
  chính thức, w là tỷ trọng vốn hóa nhóm Vingroup trong HOSE ở phiên trước.
"""
import csv, datetime as dt, glob, json, os, sys
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(ROOT, "data", "store")
OUT = os.path.join(ROOT, "site", "data.json")
VIN = ["VIC", "VHM", "VRE", "VPL"]
BASES = ["2020-03-31", "2022-03-31", "2022-11-15", "2025-04-09", "2025-08-21"]
ORDER_DATE = "2026-11-13"   # ngày chốt vốn hóa để xếp thứ tự cột ngành (15/11/2026 là Chủ nhật)
ICT = dt.timezone(dt.timedelta(hours=7))


def load():
    files = sorted(glob.glob(os.path.join(STORE, "px", "*.csv")))
    df = pd.concat((pd.read_csv(f, dtype={"code": str, "fl": str, "date": str}) for f in files), ignore_index=True)
    df = df.sort_values(["code", "date"]).reset_index(drop=True)
    idx = {}
    for name in ("VNINDEX", "VN30", "VN100"):
        s = pd.read_csv(os.path.join(STORE, "index", f"{name}.csv"), dtype={"date": str}).set_index("date")["close"]
        idx[name] = s[~s.index.duplicated(keep="last")].sort_index()
    meta = json.load(open(os.path.join(STORE, "meta.json"), encoding="utf-8"))
    try:
        events = json.load(open(os.path.join(STORE, "events.json"), encoding="utf-8"))
    except Exception:  # noqa
        events = {}
    sectors = read_sectors("sectors_fiinpro.csv")
    try:
        vix = pd.read_csv(os.path.join(STORE, "index", "VIX.csv"), dtype={"date": str}).set_index("date")["close"].sort_index()
    except Exception:  # noqa
        vix = None
    return df, idx, meta, events, sectors, vix


def read_sectors(name):
    p = os.path.join(ROOT, "data", name)
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8-sig") as f:
        return {r["ma"].strip().upper(): (r["nganh_l2"].strip(), r["ten"].strip()) for r in csv.DictReader(f) if r.get("ma")}


def stock_returns(df, events):
    """Thêm các cột: r_adj (đã điều chỉnh đầy đủ), r_px (quy ước chỉ số giá), inidx, B (vốn hóa cơ sở)."""
    g = df.groupby("code", sort=False)
    df["prev"] = g["close"].shift(1)
    df["pfl"] = g["fl"].shift(1)
    sh = df["mcap_bn"] / df["close"]
    df["sh"] = sh.groupby(df["code"], sort=False).ffill()
    df["sh"] = df["sh"].groupby(df["code"], sort=False).bfill()
    df["sr"] = df["sh"] / df.groupby("code", sort=False)["sh"].shift(1)
    cash, stk = {}, set()
    for c, lst in events.items():
        for e in lst:
            d = e.get("effectiveDate")
            if e.get("type") == "DIVIDEND" and e.get("dividend"):
                cash[(c, d)] = cash.get((c, d), 0.0) + float(e["dividend"]) / 1000.0
            elif e.get("type") in ("STOCKDIV", "KINDDIV", "ISSUE"):
                stk.add((c, d))
    keys = list(zip(df["code"], df["date"]))
    df["cash"] = [cash.get(k, 0.0) for k in keys]
    df["stk"] = [k in stk for k in keys]
    hose = df["fl"] == "H"
    cont = hose & (df["pfl"] == "H")
    df["f"] = df["prev"] / df["ref"]
    # Ngày mà giá tham chiếu của nguồn lỗi hàng loạt (vd 04/06/2021): dùng giá đóng cửa phiên trước
    moved = (cont & ((df["f"] - 1).abs() > 0.0015)).groupby(df["date"]).sum()
    total = cont.groupby(df["date"]).sum()
    glitch = set((moved / total.replace(0, np.nan))[lambda s: s > 0.2].index)
    isg = df["date"].isin(glitch) & (df["cash"] == 0) & (~df["stk"])
    ref = df["ref"].where(df["ref"] > 0)
    ref = ref.where(~(isg & cont), df["prev"])
    df["ref_eff"] = ref
    # --- r_adj
    r_h = df["close"] / ref - 1
    adjbase = (df["prev"] - df["cash"]).where(df["prev"] > df["cash"], df["prev"])
    srx = df["sr"].where(df["stk"] & (df["sr"] > 1.01) & (df["sr"] < 5), 1.0)
    r_n = df["close"] * srx / adjbase - 1
    # Giá tham chiếu của nguồn đôi khi sai (biến động vượt mọi biên độ): thử lần lượt các cách tính khác
    bad = cont & (r_h.abs() > 0.21)
    alt1 = df["close"] * df["sr"] / df["prev"] - 1
    alt2 = df["close"] / df["prev"] - 1
    ok1 = (df["sr"] > 1.01) & (df["sr"] < 5) & (alt1.abs() <= 0.21)
    fix = np.where(ok1, alt1, np.where(alt2.abs() <= 0.21, alt2, 0.0))
    r_h = r_h.where(~bad, fix)
    ref = ref.where(~bad, df["close"] / (1 + r_h))
    df["ref_eff"] = ref
    df["anom"] = bad
    df["r_adj"] = np.where(hose & ref.notna(), r_h, r_n)
    df.loc[df["prev"].isna() & ~hose, "r_adj"] = np.nan
    # --- cổ tức tiền mặt vào ngày GDKHQ -> quy ước chỉ số giá không cộng lại
    gap = (df["prev"] - ref).clip(lower=0)
    c = np.where(df["cash"] > 0, np.minimum(df["cash"], gap + 0.05), 0.0)
    heur = cont & (df["cash"] == 0) & (~df["stk"]) & (df["f"] > 1.0015) & (df["f"] < 1.25) & ((df["sr"] - 1).abs() < 0.003) & (~isg)
    c = np.where(heur, gap, c)
    c = np.where(cont & ~bad, c, 0.0)
    df["r_px"] = (1 + df["r_adj"]) * (1 - np.nan_to_num(c / df["prev"])) - 1
    df["inidx"] = cont & df["r_px"].notna() & df["sh"].notna() & ref.notna()
    df["B"] = np.where(df["inidx"], df["sh"] * ref, 0.0)
    return df, sorted(glitch)


def wavg_ret(x):
    """Tỷ suất sinh lời bình quân gia quyền theo ngày của một tập dòng."""
    num = (x["r_px"] * x["B"]).groupby(x["date"]).sum()
    den = x["B"].groupby(x["date"]).sum()
    return (num / den.replace(0, np.nan)), den


# ---------- Nến (OHLC) cho VN-Index không gồm Vingroup
EX_HL_BLEND = 0.7   # khi thiếu dữ liệu trong phiên: giả định lúc VN-Index ở đỉnh/đáy, nhóm Vin đi được 70% quãng từ giá đóng cửa
                    # tới đỉnh/đáy của chính nó (kiểm định trên 63 phiên có nến 5 phút: sai số TB ~0,11% ở High, ~0,18% ở Low)


def ex_ohlc(dates, off, w, Hv, exvin):
    """Trả về (o, h, l) cho VN-Index không gồm Vingroup và (o, h, l) cho VN-Index, cùng số phiên tính chính xác từ nến 5 phút."""
    n = len(dates)
    none = [None] * n
    p = os.path.join(STORE, "index", "VNINDEX_ohlc.csv")
    if not os.path.exists(p):
        return none, none, none, none, none, none, []
    V = pd.read_csv(p, dtype={"date": str}).drop_duplicates("date", keep="last").set_index("date").reindex(dates)
    offv = off.values
    sc = offv / V["c"].values                     # quy về đúng giá đóng cửa đang dùng
    vo, vh, vl = V["o"].values * sc, V["h"].values * sc, V["l"].values * sc
    vh = np.fmax(vh, np.fmax(vo, offv)); vl = np.fmin(vl, np.fmin(vo, offv))
    prev = np.r_[np.nan, offv[:-1]]
    ro, rh, rl = vo / prev - 1, vh / prev - 1, vl / prev - 1
    # tỷ lệ o/c, h/c, l/c của từng mã Vin trong ngày (giá điều chỉnh đầy đủ), nhân với biến động đóng cửa của mã
    parts = []
    for c in VIN:
        q = os.path.join(STORE, "ohlc", f"{c}.csv")
        if not os.path.exists(q):
            continue
        o = pd.read_csv(q, dtype={"date": str}).drop_duplicates("date", keep="last")
        o = o.assign(code=c, ko=o["o"] / o["c"], kh=o["h"] / o["c"], kl=o["l"] / o["c"])[["date", "code", "ko", "kh", "kl"]]
        parts.append(o)
    X = Hv[["date", "code", "r_px", "B", "ref_eff"]].merge(pd.concat(parts), on=["date", "code"], how="left") if parts else None
    agg = {}
    if X is not None:
        for k in ("ko", "kh", "kl"):
            X[k] = X[k].fillna(1.0)
        g = X.assign(Bo=X["B"] * ((1 + X["r_px"]) * X["ko"] - 1), Bh=X["B"] * ((1 + X["r_px"]) * X["kh"] - 1),
                     Bl=X["B"] * ((1 + X["r_px"]) * X["kl"] - 1), Bc=X["B"] * X["r_px"]).groupby("date")[["Bo", "Bh", "Bl", "Bc", "B"]].sum()
        g = g.reindex(dates)
        for k in ("o", "h", "l", "c"):
            agg[k] = (g["B" + k] / g["B"].replace(0, np.nan)).fillna(0.0).values
    else:
        for k in ("o", "h", "l", "c"):
            agg[k] = np.zeros(n)
    wv = w.values
    a = EX_HL_BLEND
    eo = (ro - wv * agg["o"]) / (1 - wv)
    eh = (rh - wv * (a * agg["h"] + (1 - a) * agg["c"])) / (1 - wv)
    el = (rl - wv * (a * agg["l"] + (1 - a) * agg["c"])) / (1 - wv)
    # phiên có nến 5 phút: tính đường đi trong phiên của chỉ số không gồm Vin
    exact = []
    files = sorted(glob.glob(os.path.join(STORE, "intraday", "*.csv")))
    if files:
        M = pd.concat((pd.read_csv(f, dtype={"date": str, "sym": str, "hm": str}) for f in files), ignore_index=True)
        M = M[M["hm"] != "14:30"]   # nến 14:30 của nguồn chứa giá dự kiến đợt ATC, tạo đỉnh/đáy giả
        pos = {d: i for i, d in enumerate(dates)}
        Hd = Hv.set_index(["date", "code"])
        for d, gq in M.groupby("date", sort=True):
            i = pos.get(d)
            if i is None or i == 0 or not np.isfinite(prev[i]):
                continue
            vi = gq[gq["sym"] == "VNINDEX"].set_index("hm").sort_index()
            if len(vi) < 20:
                continue
            num = pd.Series(0.0, index=vi.index); num_o = 0.0; den = 0.0
            for c in VIN:
                if (d, c) not in Hd.index:
                    continue
                r = Hd.loc[(d, c)]
                s = gq[gq["sym"] == c].set_index("hm").sort_index()
                if not len(s) or not (r["B"] > 0):
                    continue
                cc = s["c"].reindex(vi.index).ffill().bfill()
                num = num + r["B"] * (cc / r["ref_eff"] - 1)
                num_o += r["B"] * (float(s["o"].iloc[0]) / r["ref_eff"] - 1)
                den += r["B"]
            if den <= 0:
                continue
            k = offv[i] / float(vi["c"].iloc[-1])   # quy về giá đóng cửa chính thức
            rv = num / den
            hx = ((vi["h"] * k / prev[i] - 1) - wv[i] * rv) / (1 - wv[i])
            lx = ((vi["l"] * k / prev[i] - 1) - wv[i] * rv) / (1 - wv[i])
            eo[i] = ((float(vi["o"].iloc[0]) * k / prev[i] - 1) - wv[i] * num_o / den) / (1 - wv[i])
            eh[i], el[i] = float(hx.max()), float(lx.min())
            exact.append(d)
    ev = exvin.values
    ep = np.r_[np.nan, ev[:-1]]
    O, Hh, L = ep * (1 + eo), ep * (1 + eh), ep * (1 + el)
    Hh = np.fmax(Hh, np.fmax(O, ev)); L = np.fmin(L, np.fmin(O, ev))
    Hh[~np.isfinite(O)] = np.nan; L[~np.isfinite(O)] = np.nan
    vh[~np.isfinite(vo)] = np.nan; vl[~np.isfinite(vo)] = np.nan
    def lst(x):
        return [round(float(v), 2) if np.isfinite(v) else None for v in x]
    return lst(O), lst(Hh), lst(L), lst(vo), lst(vh), lst(vl), exact


def level(r, dates, start=100.0):
    r = r.reindex(dates).fillna(0.0)
    r.iloc[0] = 0.0
    return (1 + r).cumprod() * start


def rnd(s, n=2):
    return [None if (v is None or not np.isfinite(v)) else round(float(v), n) for v in s]


def sma_gaps(series):
    """series: pandas Series theo thời gian; trả (close, [gap20, gap50, gap200]) theo %."""
    s = series.dropna()
    out = []
    for n in (20, 50, 200):
        if len(s) >= n:
            m = s.iloc[-n:].mean()
            out.append(round((s.iloc[-1] / m - 1) * 100, 2))
        else:
            out.append(None)
    return out


RS_CACHE = os.path.join(ROOT, "data", "cache", "rs.csv.gz")
RS_EXTRA = ["MSR"]          # mã ngoài HOSE vẫn xếp hạng cùng rổ HOSE (giá điều chỉnh từ kho OHLC)


def rs_ratings(df, dates, bench):
    """RS Rating 1–99 kiểu IBD/Minervini cho mọi mã HOSE (+ RS_EXTRA), theo từng phiên.
    Đường RS = giá điều chỉnh đầy đủ / VN-Index không gồm Vingroup.
    Điểm = 0,4·P(63) + 0,2·P(126) + 0,2·P(189) + 0,2·P(252), P(k) = RS hôm nay / RS k phiên trước;
    mã chưa đủ 252 phiên (ít nhất 63) thì chia lại trọng số theo các khung đã có.
    Rating = thứ hạng phần trăm của điểm trong các mã có giá phiên đó, quy về 1–99."""
    H = df[(df["fl"] == "H") & df["date"].isin(set(dates))]
    R = H.pivot(index="date", columns="code", values="r_adj").reindex(dates)
    has = H.pivot(index="date", columns="code", values="close").reindex(dates).notna()
    S = (1 + R.fillna(0.0)).cumprod().where(has)
    for c in RS_EXTRA:
        p = os.path.join(STORE, "ohlc", f"{c}.csv")
        if os.path.exists(p):
            m = pd.read_csv(p, dtype={"date": str}).drop_duplicates("date", keep="last").set_index("date")
            S[c] = m["c"].reindex(dates)
    S = S.ffill(limit=10).where(S.notna().cummax())   # nghỉ giao dịch ngắn: giữ giá cũ
    RL = S.div(bench.reindex(dates), axis=0)
    w = {63: .4, 126: .2, 189: .2, 252: .2}
    num, den = 0, 0
    for k, v in w.items():
        P = RL / RL.shift(k)
        num = num + P.fillna(0) * v
        den = den + P.notna() * v
    sc = (num / den.where(den > 0)).where((RL / RL.shift(63)).notna())
    pct = sc.rank(axis=1, pct=True)
    return np.floor(pct * 98.999 + 1).where(sc.notna())


LIQ_BN = 5.0          # mã "thanh khoản tốt": giá trị giao dịch TB 20 phiên >= 5 tỷ đồng
HEAT_BUCKETS = [15, 30, 45, 55, 70, 85]


def _fwd_stats(px, mask, start="2020-06-01"):
    """Kết quả lịch sử sau các phiên có tín hiệu (mỗi tín hiệu tính 1 lần trong 5 phiên)."""
    v = px.values
    n = len(v)
    idx = list(px.index)
    keep, last = [], -99
    for i, d in enumerate(idx):
        if d >= start and bool(mask.iloc[i]) and i - last >= 5:
            keep.append(i)
            last = i
    f20 = [v[i + 20] / v[i] - 1 for i in keep if i + 20 < n]
    up = [v[i + 1:i + 11].max() / v[i] - 1 for i in keep if i + 10 < n]
    dn = [v[i + 1:i + 11].min() / v[i] - 1 for i in keep if i + 10 < n]
    if not f20:
        return {"n": len(keep)}
    return {"n": len(keep), "up20": round(float(np.mean(np.array(f20) > 0)) * 100),
            "avg20": round(float(np.mean(f20)) * 100, 2),
            "b3": round(float(np.mean(np.array(up) >= 0.03)) * 100) if up else None,
            "d3": round(float(np.mean(np.array(dn) <= -0.03)) * 100) if dn else None}


def breadth_extra(df, dates, sec_of, order, vni, exvin):
    H = df[df["fl"] == "H"]
    r = H.pivot(index="date", columns="code", values="r_adj").reindex(dates)
    val = H.pivot(index="date", columns="code", values="value_bn").reindex(dates)
    live = r.notna()
    lv = (1 + r.fillna(0.0)).cumprod().where(live)
    liq = (val.rolling(20, min_periods=10).mean() >= LIQ_BN) & live
    out = {}

    def pct(mask, base):
        den = base.sum(axis=1)
        return (mask.sum(axis=1) / den.where(den >= 20) * 100)

    above = {}
    for n in (5, 20, 50, 200):
        sma = lv.rolling(n, min_periods=n).mean()
        ok = sma.notna() & live
        a = (lv > sma) & ok
        above[n] = a
        if n == 5:
            out["p5"] = rnd(pct(a, ok), 1)
        out[f"lp{n}"] = rnd(pct(a & liq, ok & liq), 1)
    # kiểu QMV: chuỗi gốc cho "Cơ hội" (% mã trên SMA n) và "Dòng tiền lan tỏa" (MFI n phiên trung bình các mã),
    # tính trên mọi mã HOSE; trang web tự co về 0–1 theo khung 50 phiên
    qmv_c, qmv_f = {}, {}
    upv = val.where(r > 0, 0.0).fillna(0.0)
    dnv = val.where(r < 0, 0.0).fillna(0.0)
    for n in (3, 5, 10, 20, 50, 200):
        sma = lv.rolling(n, min_periods=n).mean()
        ok = sma.notna() & live
        qmv_c[str(n)] = rnd(pct((lv > sma) & ok, ok), 2)
        u = upv.rolling(n, min_periods=n).sum()
        d_ = dnv.rolling(n, min_periods=n).sum()
        m = (u / (u + d_)).where(live & ((u + d_) > 0))
        cnt = m.notna().sum(axis=1)
        qmv_f[str(n)] = rnd((m.mean(axis=1) * 100).where(cnt >= 20), 2)
    out["qmv"] = {"c": qmv_c, "f": qmv_f}
    # độ rộng có xác nhận thanh khoản: % mã tăng có GTGD > TB20 trừ % mã giảm có GTGD > TB20
    hv = val > val.rolling(20, min_periods=10).mean()
    for key, base in (("nb", live), ("lnb", liq)):
        net = ((r > 0) & hv & base).sum(axis=1) - ((r < 0) & hv & base).sum(axis=1)
        out[key] = rnd(net / base.sum(axis=1).where(base.sum(axis=1) >= 20) * 100, 1)
    # đỉnh/đáy mới 250 phiên (52 tuần), % số mã đủ lịch sử
    hi = lv.rolling(250, min_periods=250).max()
    lo = lv.rolling(250, min_periods=250).min()
    okh = hi.notna() & live
    for key, base in (("nhl", okh), ("lnhl", okh & liq)):
        nh = ((lv >= hi) & base).sum(axis=1)
        nl = ((lv <= lo) & base).sum(axis=1)
        den = base.sum(axis=1).where(base.sum(axis=1) >= 20)
        out[key] = rnd((nh - nl) / den * 100, 1)
    # bản đồ nhiệt theo ngành: % mã trên SMA20
    a20, ok20 = above[20], lv.rolling(20, min_periods=20).mean().notna() & live
    heat = {}
    for s_ in order:
        cols = [c for c in lv.columns if sec_of.get(c) == s_]
        if not cols:
            continue
        den = ok20[cols].sum(axis=1)
        v = (a20[cols].sum(axis=1) / den.where(den >= 3) * 100)
        heat[s_] = [None if not np.isfinite(x) else int(round(x)) for x in v]
    out["heat"] = heat
    out["heatn"] = {s_: int(sum(1 for c in lv.columns if sec_of.get(c) == s_ and live[c].iloc[-1])) for s_ in heat}
    # tín hiệu
    p50 = pd.Series([np.nan if x is None else x for x in pct(above[50], lv.rolling(50, min_periods=50).mean().notna() & live)], index=dates)
    p5 = pct(above[5], lv.rolling(5, min_periods=5).mean().notna() & live)
    ex = pd.Series(exvin.values, index=dates)
    narrow_v = (vni >= vni.rolling(50).max() * 0.98) & (p50 < 50)
    narrow_x = (ex >= ex.rolling(50).max() * 0.98) & (p50 < 50)
    thrust = (p5 > 75) & (p5.rolling(6).min() < 25)
    out["sig"] = {"nv": "".join("1" if x else "0" for x in narrow_v),
                  "nx": "".join("1" if x else "0" for x in narrow_x),
                  "th": "".join("1" if x else "0" for x in thrust)}
    # thống kê lịch sử theo vùng độ rộng (mã thanh khoản, % trên SMA20) và theo tín hiệu
    lp20 = pd.Series([np.nan if x is None else x for x in out["lp20"]], index=dates)
    zones = [[0, 15], [15, 25], [25, 40], [40, 60], [60, 80], [80, 101]]
    st = {"zones": [], "signals": {}}
    for lo_, hi_ in zones:
        m = (lp20 >= lo_) & (lp20 < hi_)
        st["zones"].append({"lo": lo_, "hi": hi_, "vni": _fwd_stats(vni, m), "ex": _fwd_stats(ex, m)})
    st["base"] = {"vni": _fwd_stats(vni, pd.Series(True, index=dates)), "ex": _fwd_stats(ex, pd.Series(True, index=dates))}
    st["signals"]["nv"] = {"vni": _fwd_stats(vni, narrow_v), "ex": _fwd_stats(ex, narrow_v)}
    st["signals"]["nx"] = {"vni": _fwd_stats(vni, narrow_x), "ex": _fwd_stats(ex, narrow_x)}
    st["signals"]["th"] = {"vni": _fwd_stats(vni, thrust), "ex": _fwd_stats(ex, thrust)}
    st["since"] = "2020-06-01"
    out["stats"] = st
    out["liq_bn"] = LIQ_BN
    out["nliq"] = int(liq.iloc[-1].sum())
    out["nlive"] = int(live.iloc[-1].sum())
    return out


def main():
    df, idx, meta, events, sectors, vix = load()
    # Phân ngành FiinPro của các mã HNX (toàn bộ cổ phiếu HNX chuyển sang HOSE từ 28/12/2026)
    sectors_hnx = {c: v for c, v in read_sectors("sectors_fiinpro_hnx.csv").items() if c not in sectors}
    df, glitch = stock_returns(df, events)
    dmin, dmax = df["date"].min(), df["date"].max()
    dates = [d for d in idx["VNINDEX"].index if d >= dmin]
    last = min(dates[-1], dmax)
    dates = [d for d in dates if d <= last]
    df = df[df["date"] <= last]
    dset = set(dates)
    H = df[df["inidx"] & df["date"].isin(dset)]

    # ---------- phân ngành (FiinPro; mã mới: tạm theo ICB công khai)
    icb = meta.get("icb_l2", {})
    vote = {}
    for c, (sec, _) in list(sectors.items()) + list(sectors_hnx.items()):
        k = icb.get(c)
        if k:
            vote.setdefault(k, {}).setdefault(sec, 0)
            vote[k][sec] += 1
    icb2sec = {k: max(v, key=v.get) for k, v in vote.items()}
    live = sorted(df[(df["date"] == last) & (df["fl"] == "H")]["code"].unique())
    sec_of, pending, unknown = {}, [], []
    for c in sorted(set(df["code"])):
        if c in sectors:
            sec_of[c] = sectors[c][0]
        elif c in sectors_hnx:
            sec_of[c] = sectors_hnx[c][0]
        elif icb.get(c) in icb2sec:
            sec_of[c] = icb2sec[icb[c]]
            if c in live:
                pending.append(c)
        elif c in live:
            unknown.append(c)
    names = {c: sectors[c][1] if c in sectors else sectors_hnx[c][1] if c in sectors_hnx else (meta.get("listed", {}).get(c, {}).get("name") or c) for c in set(df["code"])}

    # ---------- thứ tự ngành cố định theo vốn hóa ngày chốt
    order_p = os.path.join(ROOT, "data", "sector_order.json")
    if os.path.exists(order_p):
        order = json.load(open(order_p, encoding="utf-8"))["order"]
    else:
        od = max(d for d in dates if d <= ORDER_DATE)
        x = df[(df["date"] == od) & (df["fl"] == "H")].copy()
        x["sec"] = x["code"].map(sec_of)
        cap = (x["sh"] * x["close"]).groupby(x["sec"]).sum().sort_values(ascending=False)
        order = list(cap.index)
        with open(order_p, "w", encoding="utf-8") as f:
            json.dump({"date": od, "note": "Thứ tự ngành theo tổng vốn hóa giảm dần, chốt một lần",
                       "order": order, "mcap_bn": {k: round(float(v), 0) for k, v in cap.items()}}, f, ensure_ascii=False, indent=1)
    for s in sorted(set(sec_of.values())):
        if s not in order:
            order.append(s)

    # ---------- chỉ số ngành
    Hs = H.assign(sec=H["code"].map(sec_of))
    sec_series = []
    lastrows = df[(df["date"] == last) & (df["fl"] == "H")].assign(sec=lambda x: x["code"].map(sec_of))
    capnow = (lastrows["sh"] * lastrows["close"]).groupby(lastrows["sec"]).sum()
    cntnow = lastrows.groupby("sec")["code"].count()

    def add_series(name, rows, extra=False, parent=None):
        r, _ = wavg_ret(rows)
        lv = level(r, dates)
        codes = set(rows["code"])
        lr = lastrows[lastrows["code"].isin(codes)]
        sec_series.append({"name": name, "extra": extra, "parent": parent, "n": int(len(lr)),
                           "mcap": round(float((lr["sh"] * lr["close"]).sum()), 0), "s": rnd(lv, 3)})
        return lv

    sec_levels = {}
    for s in order:
        sec_levels[s] = add_series(s, Hs[Hs["sec"] == s])
    vin_sec = {}
    for c in VIN:
        if c in sec_of:
            vin_sec.setdefault(sec_of[c], []).append(c)
    for s, cs in vin_sec.items():
        nm = f"{s} (không gồm {', '.join(cs)})"
        sec_levels[nm] = add_series(nm, Hs[(Hs["sec"] == s) & (~Hs["code"].isin(cs))], extra=True, parent=s)

    # ---------- VN-Index không gồm Vingroup
    off = idx["VNINDEX"].reindex(dates)
    r_off = off.pct_change()
    r_all, B_all = wavg_ret(H)
    r_vin, B_vin = wavg_ret(H[H["code"].isin(VIN)])
    w = (B_vin / B_all).reindex(dates).fillna(0.0)
    rv = r_vin.reindex(dates).fillna(0.0)
    r_ex = (r_off - w * rv) / (1 - w)
    exvin = level(r_ex, dates, start=float(off.iloc[0]))
    vin_lv = level(r_vin, dates)
    rep = level(r_all, dates, start=float(off.iloc[0]))
    ex_o, ex_h, ex_l, vn_o, vn_h, vn_l, ex_exact = ex_ohlc(dates, off, w, H[H["code"].isin(VIN)], exvin)
    lastH = df[(df["date"] == last) & (df["fl"] == "H")]
    capH = float((lastH["sh"] * lastH["close"]).sum())
    vin_now = []
    for c in VIN:
        x = lastH[lastH["code"] == c]
        if len(x):
            m = float((x["sh"] * x["close"]).iloc[0])
            vin_now.append({"code": c, "mcap": round(m, 0), "w": round(m / capH * 100, 2)})
    # sai số tái lập theo năm
    track = []
    for y in sorted({d[:4] for d in dates}):
        ds = [d for d in dates if d[:4] == y]
        a = float((1 + r_all.reindex(ds).fillna(0)).prod() - 1)
        b = float((1 + r_off.reindex(ds).fillna(0)).prod() - 1)
        track.append({"y": y, "rep": round(a * 100, 2), "off": round(b * 100, 2)})

    # ---------- SMA
    codes_live = [c for c in live if c in sec_of]
    D = df[df["code"].isin(codes_live)]
    lastclose = D[D["date"] == last].set_index("code")["close"]
    stocks = []
    sec_index = {s: i for i, s in enumerate(order)}
    growth = (1 + D["r_adj"].fillna(0.0))
    # hệ số điều chỉnh lùi: adj(t) = close(t) * prod_{u>t} (ref_u/prev_u ...) -> dùng tích lũy r_adj
    cum = growth.groupby(D["code"], sort=False).cumprod()
    endcum = cum.groupby(D["code"], sort=False).transform("last")
    adj = D["code"].map(lastclose) * cum / endcum
    D = D.assign(adj=adj)
    lastrow = D[D["date"] == last].set_index("code")
    for c, x in D.groupby("code", sort=False):
        a = x["adj"].tail(260)
        g = sma_gaps(a)
        lr = lastrow.loc[c]
        stocks.append({"c": c, "n": names.get(c, c), "s": sec_index[sec_of[c]], "p": round(float(lr["close"]), 2),
                       "r": round(float(lr["r_adj"]) * 100, 2) if np.isfinite(lr["r_adj"]) else None,
                       "m": round(float(lr["sh"] * lr["close"]), 0) if np.isfinite(lr["sh"]) else None, "g": g})
    idx_sma = []
    for nm, lab in (("VNINDEX", "VN-Index"), ("VN30", "VN30"), ("VN100", "VN100")):
        s = idx[nm].reindex(dates)
        idx_sma.append({"name": lab, "close": round(float(s.dropna().iloc[-1]), 2), "g": sma_gaps(s)})
    idx_sma.append({"name": "VN-Index không gồm Vingroup", "close": round(float(exvin.iloc[-1]), 2), "g": sma_gaps(exvin)})
    sec_sma = [{"name": s, "g": sma_gaps(sec_levels[s])} for s in order]

    # ---------- Độ rộng thị trường (market breadth): % mã HOSE đóng cửa trên SMA20/50/200
    # Giá điều chỉnh đầy đủ (tích lũy r_adj); chỉ tính các phiên mã đang niêm yết trên HOSE; mỗi mã cần đủ n phiên.
    Bm = df.loc[df["fl"] == "H", ["code", "date", "r_adj"]].copy()
    Bm["lv"] = (1 + Bm["r_adj"].fillna(0.0)).groupby(Bm["code"], sort=False).cumprod()
    breadth = {"n": {}}
    for nn in (20, 50, 200):
        sm = Bm.groupby("code", sort=False)["lv"].transform(lambda s, k=nn: s.rolling(k, min_periods=k).mean())
        ok = sm.notna()
        gg = pd.DataFrame({"date": Bm["date"], "a": (Bm["lv"] > sm) & ok, "ok": ok}).groupby("date")[["a", "ok"]].sum()
        pct = (gg["a"] / gg["ok"].where(gg["ok"] >= 30) * 100).reindex(dates)
        breadth[f"p{nn}"] = rnd(pct, 1)
        if last in gg.index:
            breadth["n"][str(nn)] = [int(gg.loc[last, "a"]), int(gg.loc[last, "ok"])]

    # ---------- Độ rộng mở rộng: lọc thanh khoản, độ rộng có xác nhận thanh khoản, đỉnh/đáy 52 tuần,
    # bản đồ nhiệt theo ngành, tín hiệu "tăng hẹp" và "cú bật độ rộng", thống kê lịch sử
    breadth.update(breadth_extra(df, dates, sec_of, order, idx["VNINDEX"].reindex(dates).ffill(), exvin))

    # ---------- Money flow
    def dmy(d):
        return f"{d[8:10]}/{d[5:7]}/{d[:4]}"

    def period(ds, kind):
        if not ds:
            return None
        x = df[df["date"].isin(ds) & df["code"].isin(codes_live) & (df["fl"] == "H")]
        end = x[x["date"] == ds[-1]].set_index("code")
        if kind == "d":
            pct = (end["close"] / end["ref_eff"] - 1) * 100
            flag = np.where(end["close"] >= end["ceil"] - 1e-9, 1, np.where(end["close"] <= end["floor"] + 1e-9, -1, 0))
            flag = pd.Series(flag, index=end.index).where(end["ceil"].notna() & (pct.abs() > 0.5), 0)
            rows = {c: [round(float(end.at[c, "close"]), 2), round(float(pct[c]), 2), int(flag[c])] for c in end.index if np.isfinite(pct[c])}
            label = dmy(ds[-1])
        else:
            ret = ((1 + x["r_adj"].fillna(0.0)).groupby(x["code"]).prod() - 1) * 100
            rows = {c: [round(float(end.at[c, "close"]), 2), round(float(ret[c]), 2), 0] for c in end.index if c in ret.index}
            label = f"{dmy(ds[0])} – {dmy(ds[-1])}"
        return {"label": label, "n": len(ds), "from": ds[0], "to": ds[-1], "rows": rows}

    # Ngày gần nhất, 5 phiên gần nhất (1 tuần), 22 phiên gần nhất (1 tháng)
    flow = {"d": period([last], "d"), "w": period(dates[-5:], "w"), "m": period(dates[-22:], "m")}

    # ---------- VIX: với mỗi phiên VN ngày t, dùng giá đóng cửa VIX của phiên Mỹ gần nhất TRƯỚC ngày t
    # (thị trường Mỹ đóng cửa lúc 3-4 giờ sáng giờ Việt Nam, nên đó là con số đã biết khi phiên VN mở cửa)
    vix_al, vix_last = [None] * len(dates), None
    if vix is not None and len(vix):
        vd = vix.index.values
        pos = np.searchsorted(vd, np.array(dates), side="left") - 1
        vix_al = [float(vix.iloc[p]) if p >= 0 else None for p in pos]
        vix_last = {"date": vix.index[-1], "close": float(vix.iloc[-1]), "prev": float(vix.iloc[-2]),
                    "recent": [[d, float(v)] for d, v in vix.tail(10).items()], "source": meta.get("vix_source")}

    out = {
        "meta": {
            "last_date": last, "generated_at": dt.datetime.now(ICT).isoformat(timespec="minutes"),
            "fetched_at": meta.get("fetched_at"), "source": meta.get("source"),
            "bases": [b for b in BASES if b in dset], "n_stocks": len(codes_live),
            "pending": [{"c": c, "sec": sec_of[c], "n": names.get(c, c)} for c in pending],
            "unknown": unknown, "no_data": sorted(c for c in sectors if c not in set(live)),
            "glitch_dates": glitch, "anomalies": int(df["anom"].sum()), "track": track, "ohlc_exact": {"n": len(ex_exact), "from": ex_exact[0] if ex_exact else None, "to": ex_exact[-1] if ex_exact else None, "blend": EX_HL_BLEND}, "vin": vin_now, "vin_codes": VIN,
            "order_date": ORDER_DATE,
        },
        "dates": dates,
        "idx": {"VNINDEX": rnd(off), "VN30": rnd(idx["VN30"].reindex(dates).ffill()), "VN100": rnd(idx["VN100"].reindex(dates).ffill()),
                "EXVIN": rnd(exvin), "VIN": rnd(vin_lv, 3), "VINW": rnd(w * 100, 2), "REP": rnd(rep), "VIX": rnd(vix_al),
                "EXO": ex_o, "EXH": ex_h, "EXL": ex_l, "VNO": vn_o, "VNH": vn_h, "VNL": vn_l},
        "vix_last": vix_last,
        "sectors": sec_series,
        "order": order,
        "sma": {"idx": idx_sma, "sec": sec_sma},
        "breadth": breadth,
        "stocks": stocks,
        "vn30": [c for c in meta.get("VN30", []) if c in set(codes_live)],
        "vn100": [c for c in meta.get("VN100", []) if c in set(codes_live)],
        "flow": flow,
    }
    # ---------- RS Rating (dùng cho tab Tín hiệu; signals.py đọc file này)
    try:
        rs = rs_ratings(df, dates, exvin)
        os.makedirs(os.path.dirname(RS_CACHE), exist_ok=True)
        rs.astype("Int64").to_csv(RS_CACHE, compression="gzip")
        print(f"rs: {int(rs.iloc[-1].notna().sum())} mã có RS phiên {dates[-1]}")
    except Exception as e:  # noqa
        print(f"rs: lỗi khi tính RS: {e}", file=sys.stderr)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"last={last} dates={len(dates)} stocks={len(codes_live)} sectors={len(order)} pending={pending} unknown={unknown}")
    print(f"VNINDEX {off.iloc[-1]:.2f} | EXVIN {exvin.iloc[-1]:.2f} | tỷ trọng Vin {w.iloc[-1]*100:.2f}% | glitch {glitch}")
    print("track:", track)
    print(f"data.json {os.path.getsize(OUT)/1e6:.2f} MB")


if __name__ == "__main__":
    main()
