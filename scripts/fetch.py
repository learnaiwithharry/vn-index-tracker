#!/usr/bin/env python3
"""Tải dữ liệu thị trường (HOSE) về kho dữ liệu trong repo: data/store/.

Nguồn chính: API công khai của VNDirect (api-finfo.vndirect.com.vn).
Nguồn phụ : KBS, DNSE (danh sách rổ VN30/VN100, chỉ số dự phòng).

Kho dữ liệu chỉ ghi thêm (append) theo tháng nên lịch sử đã tải không bị mất khi nguồn hỏng.
"""
import argparse, csv, datetime as dt, io, json, os, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(ROOT, "data", "store")
SECTOR_FILE = os.path.join(ROOT, "data", "sectors_fiinpro.csv")
VND = "https://api-finfo.vndirect.com.vn/v4"
KBS = "https://kbbuddywts.kbsec.com.vn/iis-server/investment"
DNSE = "https://services.entrade.com.vn/chart-api/v2/ohlcs"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
INDEXES = ["VNINDEX", "VN30", "VN100"]
ICT = dt.timezone(dt.timedelta(hours=7))
_local = threading.local()


def sess():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(UA)
    return _local.s


def get_json(url, tries=5, **kw):
    err = None
    for i in range(tries):
        try:
            r = sess().get(url, timeout=40, **kw)
            if r.status_code == 200:
                return r.json()
            err = f"HTTP {r.status_code}: {r.text[:120]}"
        except Exception as e:  # noqa
            err = f"{type(e).__name__}: {e}"
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url} -> {err}")


def vnd_all(path, q, sort, size=2000):
    """Đọc hết các trang của một truy vấn VNDirect."""
    out, page = [], 1
    while True:
        d = get_json(f"{VND}/{path}?sort={sort}&q={q}&size={size}&page={page}")
        rows = d.get("data") or []
        out.extend(rows)
        if page >= int(d.get("totalPages") or 1) or not rows:
            return out
        page += 1


# ---------------------------------------------------------------- universe
def read_sector_file():
    with open(SECTOR_FILE, encoding="utf-8-sig") as f:
        return {r["ma"].strip().upper(): r for r in csv.DictReader(f)}


def listed_hose():
    rows = vnd_all("stocks", "type:STOCK~status:LISTED~floor:HOSE", "code:asc", 1000)
    return {r["code"]: r for r in rows if len(r.get("code", "")) == 3}


def icb_l2_map():
    d = get_json(f"{VND}/industry_classification?q=industryLevel:2&size=100")
    m = {}
    for r in d.get("data", []):
        for c in (r.get("codeList") or "").split(","):
            m[c.strip()] = r.get("industryCode")
    return m


def index_members():
    out = {}
    for name, grp in (("VN30", "30"), ("VN100", "100")):
        try:
            d = get_json(f"{KBS}/index/{grp}/stocks", tries=3)
            codes = sorted(d.get("data") or [])
            if len(codes) >= 25:
                out[name] = codes
        except Exception as e:  # noqa
            print(f"  ! KBS {name}: {e}")
    if "VN30" not in out:
        try:
            rows = vnd_all("stocks", "indexCode:VN30", "code:asc", 100)
            out["VN30"] = sorted(r["code"] for r in rows)
        except Exception as e:  # noqa
            print(f"  ! VND VN30: {e}")
    return out


# ---------------------------------------------------------------- per-code fetch
def fetch_prices(code, start):
    """Trả (px, oh): px cho kho data/store/px; oh = giá điều chỉnh đầy đủ + khối lượng cho kho data/store/ohlc."""
    rows = vnd_all("stock_prices", f"code:{code}~date:gte:{start}", "date:asc")
    out, oh = {}, {}
    for r in rows:
        if r.get("close") in (None, 0):
            continue
        val = (r.get("nmValue") or 0) + (r.get("ptValue") or 0)
        fl = {"HOSE": "H", "HNX": "N", "UPCOM": "U"}.get(r.get("floor"), "O")
        out[r["date"]] = [fl, r["close"], r.get("basicPrice") or "", r.get("ceilingPrice") or "", r.get("floorPrice") or "",
                          round(val / 1e9, 3)]
        o, h, l, c = (r.get(k) for k in ("adOpen", "adHigh", "adLow", "adClose"))
        if all(v not in (None, 0) for v in (o, h, l, c)):
            oh[r["date"]] = [o, h, l, c, int(r.get("nmVolume") or 0), r["close"]]
    return out, oh


def fetch_mcap(code, start):
    rows = vnd_all("ratios", f"code:{code}~itemCode:51003~reportDate:gte:{start}", "reportDate:asc")
    return {r["reportDate"]: round(r["value"] / 1e9, 2) for r in rows if r.get("value")}


def fetch_events(code, start):
    rows = vnd_all("events", f"code:{code}~locale:VN~effectiveDate:gte:{start}", "effectiveDate:asc", 500)
    return [slim_event(r) for r in rows if r.get("type") in EVENT_TYPES]


EVENT_TYPES = ("DIVIDEND", "STOCKDIV", "KINDDIV", "ISSUE")   # cổ tức tiền, cổ tức cổ phiếu, thưởng, phát hành thêm
EVENT_KEEP = ("type", "effectiveDate", "dividend", "ratio", "note")


def slim_event(r):
    return {k: r[k] for k in EVENT_KEEP if k in r}


def fetch_index(code, start):
    """{ngày: (close, open, high, low)}; open/high/low có thể None."""
    try:
        rows = vnd_all("vnmarket_prices", f"code:{code}~date:gte:{start}", "date:asc")
        out = {r["date"]: (r["close"], r.get("open"), r.get("high"), r.get("low")) for r in rows if r.get("close")}
        if out:
            return out
    except Exception as e:  # noqa
        print(f"  ! VND index {code}: {e}")
    # dự phòng: DNSE
    t0 = int(dt.datetime.fromisoformat(start).replace(tzinfo=ICT).timestamp())
    d = get_json(f"{DNSE}/index?from={t0}&to={int(time.time())}&symbol={code}&resolution=1D")
    return {dt.datetime.fromtimestamp(t, ICT).date().isoformat(): (c, o, h, l)
            for t, o, h, l, c in zip(d["t"], d["o"], d["h"], d["l"], d["c"])}


# ---- Nến 5 phút của VN-Index và 4 mã Vingroup (DNSE chỉ giữ khoảng 3 tháng dữ liệu phút của cổ phiếu),
# dùng để tính chính xác giá cao/thấp nhất trong phiên của VN-Index không gồm Vingroup
INTRA_SYMS = [("VNINDEX", "index"), ("VIC", "stock"), ("VHM", "stock"), ("VRE", "stock"), ("VPL", "stock")]
INTRA_DIR = os.path.join(STORE, "intraday")


def intra_path(ym):
    return os.path.join(INTRA_DIR, f"{ym}.csv")


def intra_dates():
    out = set()
    if os.path.isdir(INTRA_DIR):
        for f in os.listdir(INTRA_DIR):
            with open(os.path.join(INTRA_DIR, f)) as fh:
                out |= {r[0] for r in csv.reader(fh) if r and r[0] != "date"}
    return out


def fetch_intraday(days):
    """Tải nến 5 phút cho các ngày cần; ghi theo tháng: date,sym,hm,o,h,l,c."""
    if not days:
        return 0
    a, b = min(days), max(days)
    t0 = int(dt.datetime.fromisoformat(a).replace(hour=8, tzinfo=ICT).timestamp())
    t1 = int(dt.datetime.fromisoformat(b).replace(hour=16, tzinfo=ICT).timestamp())
    rows = {}
    for sym, kind in INTRA_SYMS:
        d = get_json(f"{DNSE}/{kind}?from={t0}&to={t1}&symbol={sym}&resolution=5")
        for t, o, h, l, c in zip(d.get("t") or [], d.get("o") or [], d.get("h") or [], d.get("l") or [], d.get("c") or []):
            x = dt.datetime.fromtimestamp(t, ICT)
            day = x.date().isoformat()
            if day in days:
                rows.setdefault(day, []).append([day, sym, x.strftime("%H:%M"), fmt(o), fmt(h), fmt(l), fmt(c)])
    # chỉ giữ ngày có đủ cả VN-Index và VIC
    good = {d: r for d, r in rows.items() if {"VNINDEX", "VIC"} <= {x[1] for x in r} and len(r) > 80}
    by_m = {}
    for d, r in good.items():
        by_m.setdefault(d[:7], []).extend(r)
    os.makedirs(INTRA_DIR, exist_ok=True)
    for ym, r in by_m.items():
        p = intra_path(ym)
        old = []
        if os.path.exists(p):
            with open(p) as fh:
                old = [x for x in csv.reader(fh) if x and x[0] != "date" and x[0] not in good]
        allr = sorted(old + r, key=lambda x: (x[0], x[1], x[2]))
        with open(p, "w") as fh:
            fh.write("date,sym,hm,o,h,l,c\n" + "".join(",".join(x) + "\n" for x in allr))
    return len(good)


def fetch_vix():
    """Chỉ số VIX (CBOE) theo ngày giao dịch ở Mỹ. Thử lần lượt: CBOE, FRED, Yahoo."""
    errs = []
    try:
        r = sess().get("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv", timeout=40)
        r.raise_for_status()
        out = {}
        for row in csv.DictReader(io.StringIO(r.text)):
            m, d, y = row["DATE"].split("/")
            out[f"{y}-{int(m):02d}-{int(d):02d}"] = float(row["CLOSE"])
        if len(out) > 1000:
            return out, "CBOE"
        errs.append("CBOE: too few rows")
    except Exception as e:  # noqa
        errs.append(f"CBOE: {e}")
    try:
        r = sess().get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS", timeout=40)
        r.raise_for_status()
        out = {}
        for row in csv.reader(io.StringIO(r.text)):
            if len(row) == 2 and row[0][:2] in ("19", "20") and row[1] not in ("", "."):
                out[row[0]] = float(row[1])
        if len(out) > 1000:
            return out, "FRED"
        errs.append("FRED: too few rows")
    except Exception as e:  # noqa
        errs.append(f"FRED: {e}")
    try:
        d = get_json("https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?range=10y&interval=1d", tries=3)
        res = d["chart"]["result"][0]
        out = {}
        for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
            if c is not None:
                out[dt.datetime.fromtimestamp(t, dt.timezone(dt.timedelta(hours=-5))).date().isoformat()] = round(c, 2)
        if len(out) > 1000:
            return out, "Yahoo"
    except Exception as e:  # noqa
        errs.append(f"Yahoo: {e}")
    raise RuntimeError("; ".join(errs))


# ---------------------------------------------------------------- store
PX_HEADER = ["date", "code", "fl", "close", "ref", "ceil", "floor", "value_bn", "mcap_bn"]


def month_path(ym):
    return os.path.join(STORE, "px", f"{ym}.csv")


def load_month(ym):
    p = month_path(ym)
    d = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for r in csv.reader(f):
                if r and r[0] != "date":
                    d[(r[0], r[1])] = r[2:]
    return d


def fmt(v):
    if v == "" or v is None:
        return ""
    s = f"{float(v):.3f}".rstrip("0").rstrip(".")
    return s


def save_month(ym, d):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(PX_HEADER)
    for k in sorted(d):
        w.writerow(list(k) + d[k])
    txt = buf.getvalue()
    p = month_path(ym)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if os.path.exists(p) and open(p, encoding="utf-8").read() == txt:
        return False
    with open(p, "w", encoding="utf-8") as f:
        f.write(txt)
    return True


# Kho OHLCV đã điều chỉnh đầy đủ (chia tách, thưởng, cổ tức cổ phiếu VÀ cổ tức tiền mặt) cho rổ VN100.
# Mỗi mã một file vì mỗi lần có sự kiện quyền, toàn bộ lịch sử giá điều chỉnh của mã đó thay đổi.
OHLC_HEADER = ["date", "o", "h", "l", "c", "v", "craw"]   # o,h,l,c: giá điều chỉnh; v: KL khớp lệnh; craw: giá đóng cửa gốc
# Mã ngoài VN100 vẫn cần cho tab Tín hiệu (không thuộc kho px, không vào các tab khác)
OHLC_EXTRA = ["MSR", "VIC", "VHM", "VRE", "VPL"]   # MSR (UPCoM) và nhóm Vingroup (cho nến VN-Index không gồm Vingroup)
OHLC_TOL = 3e-4   # lệch tương đối của giá điều chỉnh ở các phiên cũ => nguồn vừa điều chỉnh lại => tải lại toàn bộ


def ohlc_path(code):
    return os.path.join(STORE, "ohlc", f"{code}.csv")


def load_ohlc(code):
    p = ohlc_path(code)
    d = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for r in csv.reader(f):
                if r and r[0] != "date":
                    d[r[0]] = r[1:]
    return d


def save_ohlc(code, d):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(OHLC_HEADER)
    for k in sorted(d):
        w.writerow([k] + d[k])
    txt = buf.getvalue()
    p = ohlc_path(code)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if os.path.exists(p) and open(p, encoding="utf-8").read() == txt:
        return False
    with open(p, "w", encoding="utf-8") as f:
        f.write(txt)
    return True


def ohlc_rows(oh, skip_date=None):
    return {d: [fmt(v[0]), fmt(v[1]), fmt(v[2]), fmt(v[3]), str(int(v[4])), fmt(v[5])]
            for d, v in oh.items() if d != skip_date}


def ohlc_stale(old, oh):
    """True nếu giá điều chỉnh của các phiên đã lưu khác với nguồn (nguồn đã điều chỉnh lại sau sự kiện quyền)."""
    for d, v in oh.items():
        if d in old and old[d][3] not in ("", None):
            c_old = float(old[d][3])
            if c_old > 0 and abs(float(v[3]) / c_old - 1) > OHLC_TOL:
                return True
    return False


def read_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa
        return default


def write_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2020-01-01", help="ngày bắt đầu khi tải toàn bộ")
    ap.add_argument("--full", action="store_true", help="tải lại toàn bộ lịch sử")
    ap.add_argument("--lookback", type=int, default=12, help="số ngày tải lại khi cập nhật")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--events", action="store_true", help="tải lại toàn bộ sự kiện quyền")
    a = ap.parse_args()

    meta_p = os.path.join(STORE, "meta.json")
    meta = read_json(meta_p, {})
    now = dt.datetime.now(ICT)
    today = now.date().isoformat()
    session_closed = now.hour * 60 + now.minute >= 15 * 60 + 5
    last = meta.get("last_date")
    full = a.full or not last
    start = a.start if full else (dt.date.fromisoformat(last) - dt.timedelta(days=a.lookback)).isoformat()
    print(f"[{now:%Y-%m-%d %H:%M} ICT] mode={'FULL' if full else 'UPDATE'} start={start}")

    sectors = read_sector_file()
    try:
        listed = listed_hose()
    except Exception as e:  # noqa
        print("  ! danh sách HOSE lỗi:", e)
        listed = {}
    known = set(meta.get("codes", [])) | set(sectors)
    new_codes = sorted(c for c in listed if c not in known)
    codes = sorted(known | set(listed))
    print(f"universe: {len(codes)} mã (file ngành {len(sectors)}, niêm yết theo VND {len(listed)}, mới {new_codes})")

    # ---- prices + mcap (+ OHLCV điều chỉnh cho VN100)
    vn100 = set(meta.get("VN100", []))
    skip_today = None if session_closed else today

    def work(code):
        s = a.start if (full or code in new_codes) else start
        res = {"code": code}
        try:
            res["px"], oh = fetch_prices(code, s)
            if code in vn100:
                old = load_ohlc(code)
                need_full = full or s == a.start or not old or ohlc_stale(old, oh)
                if need_full and s != a.start:
                    _, oh = fetch_prices(code, a.start)
                res["oh"], res["oh_full"] = oh, need_full
        except Exception as e:  # noqa
            res["err_px"] = str(e)
        try:
            res["mc"] = fetch_mcap(code, s)
        except Exception as e:  # noqa
            res["err_mc"] = str(e)
        if full or a.events or code in new_codes:
            try:
                res["ev"] = fetch_events(code, a.start)
            except Exception as e:  # noqa
                res["err_ev"] = str(e)
        return res

    t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex:
        results = list(ex.map(work, codes))
    print(f"fetched {len(results)} codes in {time.time()-t0:.0f}s")
    errs = [(r["code"], k, r[k]) for r in results for k in r if k.startswith("err_")]
    for e in errs[:20]:
        print("  ! ", e)
    n_px_err = sum(1 for e in errs if e[1] == "err_px")
    if n_px_err > len(codes) * 0.2:
        print(f"QUÁ NHIỀU LỖI GIÁ ({n_px_err}/{len(codes)}) - dừng, không ghi kho dữ liệu")
        sys.exit(2)

    by_month = {}
    max_date = last or ""
    n_rows = 0
    for r in results:
        px, mc = r.get("px") or {}, r.get("mc") or {}
        for d, v in px.items():
            if d == today and not session_closed:
                continue  # phiên chưa đóng cửa
            ym = d[:7]
            if ym not in by_month:
                by_month[ym] = load_month(ym)
            old = by_month[ym].get((d, r["code"]))
            m = mc.get(d)
            if m is None and old and old[-1] != "":
                m = old[-1]
            by_month[ym][(d, r["code"])] = [v[0]] + [fmt(x) for x in v[1:]] + [fmt(m) if m is not None else ""]
            n_rows += 1
            if d > max_date:
                max_date = d
    changed = [ym for ym in sorted(by_month) if save_month(ym, by_month[ym])]
    print(f"rows={n_rows} months changed={len(changed)} last_date={max_date}")

    # ---- OHLCV điều chỉnh (VN100)
    n_oh, n_full = 0, []
    for r in results:
        if "oh" not in r or not r["oh"]:
            continue
        new = ohlc_rows(r["oh"], skip_today)
        if r["oh_full"]:
            cur = new
            n_full.append(r["code"])
        else:
            cur = load_ohlc(r["code"])
            cur.update(new)
        n_oh += save_ohlc(r["code"], cur)
    # mã bổ sung ngoài VN100 (vd MSR trên UPCoM): chỉ tải OHLCV, không ghi vào kho px
    done = {r["code"] for r in results if r.get("oh")}
    for code in OHLC_EXTRA:
        if code in done:
            continue
        try:
            old = load_ohlc(code)
            _, oh = fetch_prices(code, a.start if (full or not old) else start)
            if old and not full and ohlc_stale(old, oh):
                _, oh = fetch_prices(code, a.start)
                old = {}
                n_full.append(code)
            elif not old:
                n_full.append(code)
            cur = dict(old)
            cur.update(ohlc_rows(oh, skip_today))
            n_oh += save_ohlc(code, cur)
        except Exception as e:  # noqa
            print(f"ohlc {code}: lỗi {e}")
    print(f"ohlc: {n_oh} mã thay đổi; tải lại toàn bộ lịch sử: {len(n_full)} mã {n_full[:12]}")

    # ---- events
    ev_p = os.path.join(STORE, "events.json")
    events = read_json(ev_p, {})
    for r in results:
        if "ev" in r:
            events[r["code"]] = r["ev"]
    if not (full or a.events):
        # cập nhật sự kiện gần đây cho mọi mã bằng một truy vấn chung
        try:
            rows = vnd_all("events", f"locale:VN~effectiveDate:gte:{start}", "effectiveDate:asc", 1000)
            cs = set(codes)
            for x in rows:
                c = x.get("code")
                if c in cs and x.get("type") in EVENT_TYPES:
                    e = slim_event(x)
                    lst = events.setdefault(c, [])
                    if e not in lst:
                        lst.append(e)
        except Exception as e:  # noqa
            print("  ! events update:", e)
    events = {c: sorted(({k: e[k] for k in EVENT_KEEP if k in e} for e in lst if e.get("type") in EVENT_TYPES),
                        key=lambda e: (e.get("effectiveDate") or "", e.get("type") or ""))
              for c, lst in sorted(events.items())}
    events = {c: lst for c, lst in events.items() if lst}
    write_json(ev_p, events)

    # ---- indexes
    for ix in INDEXES:
        p = os.path.join(STORE, "index", f"{ix}.csv")
        cur = {}
        if os.path.exists(p):
            with open(p) as f:
                cur = {r[0]: r[1] for r in csv.reader(f) if r and r[0] != "date"}
        try:
            po = os.path.join(STORE, "index", f"{ix}_ohlc.csv")
            curo = {}
            if ix == "VNINDEX" and os.path.exists(po):
                with open(po) as f:
                    curo = {r[0]: r[1:] for r in csv.reader(f) if r and r[0] != "date"}
            new = fetch_index(ix, a.start if (full or (ix == "VNINDEX" and not curo)) else start)
        except Exception as e:  # noqa
            print(f"  ! index {ix}: {e}")
            new = {}
        for d, v in new.items():
            if d == today and not session_closed:
                continue
            cur[d] = fmt(v[0])
            if ix == "VNINDEX" and all(x for x in v):
                curo[d] = [fmt(v[1]), fmt(v[2]), fmt(v[3]), fmt(v[0])]
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("date,close\n" + "".join(f"{d},{cur[d]}\n" for d in sorted(cur)))
        if ix == "VNINDEX" and curo:
            with open(po, "w") as f:
                f.write("date,o,h,l,c\n" + "".join(f"{d},{','.join(curo[d])}\n" for d in sorted(curo)))
        print(f"index {ix}: {len(cur)} phiên, mới nhất {max(cur) if cur else None}" + (f"; OHLC {len(curo)} phiên" if ix == "VNINDEX" else ""))

    # ---- nến 5 phút VN-Index + Vingroup cho các phiên đã đóng cửa trong ~85 ngày gần nhất chưa có trong kho
    try:
        with open(os.path.join(STORE, "index", "VNINDEX.csv")) as f:
            sess_days = [r[0] for r in csv.reader(f) if r and r[0] != "date"]
        lim = (now.date() - dt.timedelta(days=85)).isoformat()
        have = intra_dates()
        need = {d for d in sess_days if d >= lim and d not in have and (d != today or session_closed)}
        n_in = fetch_intraday(need)
        print(f"intraday: cần {len(need)} phiên, ghi được {n_in}")
    except Exception as e:  # noqa
        print("  ! intraday:", e)

    # ---- VIX (Mỹ)
    p = os.path.join(STORE, "index", "VIX.csv")
    cur = {}
    if os.path.exists(p):
        with open(p) as f:
            cur = {r[0]: r[1] for r in csv.reader(f) if r and r[0] != "date"}
    try:
        vix, vsrc = fetch_vix()
        for d, v in vix.items():
            if d >= "2019-01-01":
                cur[d] = fmt(v)
        meta["vix_source"] = vsrc
    except Exception as e:  # noqa
        print("  ! VIX:", e)
    if cur:
        with open(p, "w") as f:
            f.write("date,close\n" + "".join(f"{d},{cur[d]}\n" for d in sorted(cur)))
        print(f"VIX: {len(cur)} phiên, mới nhất {max(cur)} ({meta.get('vix_source')})")

    # ---- meta
    members = index_members()
    for k in ("VN30", "VN100"):
        if k in members:
            meta[k] = members[k]
    try:
        icb = icb_l2_map()
        meta["icb_l2"] = {c: icb.get(c) for c in codes if icb.get(c)}
    except Exception as e:  # noqa
        print("  ! icb:", e)
    meta["codes"] = codes
    meta["listed"] = {c: {"name": (listed[c].get("shortName") or listed[c].get("companyName") or "").strip(),
                          "listedDate": listed[c].get("listedDate")} for c in listed} or meta.get("listed", {})
    meta["last_date"] = max_date
    meta["fetched_at"] = now.isoformat(timespec="seconds")
    meta["source"] = "VNDirect finfo API; rổ VN30/VN100: KBS"
    write_json(meta_p, meta)
    print("done.")


if __name__ == "__main__":
    main()
