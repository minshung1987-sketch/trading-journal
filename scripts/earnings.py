"""美股大型股財報日程 → 自動事件（a:1，類別 us）。由 update.py 每天呼叫。

範圍：S&P 500 成分股（含道瓊 30 檔）＋費城半導體指數（SOX）30 檔。
成分股名單：維基百科（S&P 500、道瓊）每週更新一次，存 data/universe.json；SOX 名單寫在本檔（Nasdaq 官方權重檔 2026/11/2 版）。
日期來源：Yahoo Finance 財報日曆 https://finance.yahoo.com/calendar/earnings?day=YYYY-MM-DD（網頁表格，每頁 25 筆；Nasdaq API 對我們的程式一直逾時）。
這份日曆多數日期是依歷史規律推估、公司未必已公告，所以一律標為預估（st:"e"）；
手動資料裡已有同一家公司的財報事件（公司官方公告查證過的）就以手動為準，不重複。
道瓊與 SOX 為重點事件，其餘 S&P 500 標為次要（mn:1）。
"""
import html
import json
import re
import time
import urllib.request
from datetime import date, datetime, timedelta

HORIZON = 75          # 往後查幾天
YAHOO = "https://finance.yahoo.com/calendar/earnings?day={d}&offset={o}&size=100"
UA = "Mozilla/5.0 (compatible; investor-calendar-bot/1.0; +https://github.com/minshung1987-sketch/trading-journal)"
SOX = set("AMD ADI AMAT ARM ASML ALAB AVGO COHR CRDO ENTG GFS INTC KLAC LRCX LSCC MTSI MRVL MCHP MU MPWR NVDA NXPI ON Q QCOM SITM TSM TER TXN TSEM".split())
# 道瓊 30 檔（2026/12 維基百科成分股名單；成分變動時請更新，S&P 500 名單則每週自動更新）
DOW = "MMM GOOGL AMZN AXP AMGN AAPL BA CAT CVX CSCO KO DIS GS HD HON IBM JNJ JPM MCD MRK MSFT NKE NVDA PG CRM SHW TRV UNH V WMT".split()
EXTRA = set("SNPS CDNS".split())   # 供應鏈重要公司（EDA）
SRC_NOTE = "來源：Yahoo Finance 財報日曆（自動抓取）；多數為依歷史規律推估的日期，公司公告後會改為官方"


def _get(url, tries=2):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read()
                if raw[:2] == b"\x1f\x8b":
                    import gzip
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", "replace")
        except Exception as e:
            last = e
            time.sleep(1)
    raise last


def _cells(table_html):
    rows = []
    for tr in re.findall(r"<tr.*?</tr>", table_html, re.S):
        cells = [html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if cells:
            rows.append(cells)
    return rows


def universe(path, today):
    """回傳 {"sp500": {sym: name}, "dow": [sym], "updated": date}；一週內有快取就直接用。"""
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if (date.fromisoformat(today) - date.fromisoformat(old["updated"])).days < 7:
            return old
    except Exception:
        old = None
    try:
        sp = _get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
        t = re.search(r'<table[^>]*id="constituents".*?</table>', sp, re.S).group(0)
        sp500 = {r[0]: r[1] for r in _cells(t)[1:] if len(r) > 1}
        dow = [d for d in DOW if d in sp500]
        if len(sp500) < 450 or len(dow) < 28:
            raise ValueError(f"名單數量異常 sp500={len(sp500)} dow={len(dow)}")
        out = {"updated": today, "sp500": sp500, "dow": dow}
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return out
    except Exception as e:
        if old:
            old["_error"] = str(e)
            return old
        raise


def _norm(s):
    return s.replace(".", "/").replace("-", "/").upper()


def _yahoo_day(d, problems):
    rows, off, total = [], 0, None
    while total is None or off < total:
        h = _get(YAHOO.format(d=d, o=off))
        txt = re.sub(r"<[^>]+>", " ", h)
        m = re.search(r"(\d+)\s*-\s*(\d+)\s*of\s*(\d+)", txt)
        got = 0
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
            c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(c) < 5 or not re.fullmatch(r"[A-Z0-9.\-]{1,7}", c[0]):
                continue
            tm = c[3].upper()
            rows.append({"symbol": c[0], "name": c[1], "event": c[2], "_d": d,
                         "time": "time-pre-market" if tm == "BMO" else "time-after-hours" if tm == "AMC" else "",
                         "fiscalQuarterEnding": ""})
            got += 1
        if got < 25 or off >= 1500:   # 一頁 25 筆，不足代表最後一頁
            break
        off += got
        time.sleep(0.25)
    return rows


def fetch_earnings(today, problems):
    d0 = date.fromisoformat(today)
    rows, fails = [], 0
    for k in range(HORIZON):
        d = d0 + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        try:
            rows += _yahoo_day(d.isoformat(), problems)
            fails = 0
        except Exception as e:
            fails += 1
            problems.append(f"Yahoo 財報日曆 {d} 失敗：{e}")
            if fails >= 3:
                problems.append("Yahoo 財報日曆連續失敗，中止（沿用上次資料）")
                return None
        time.sleep(0.25)
    return rows


def build(today, manual, uni, rows):
    sp = {_norm(s): (s, n) for s, n in uni["sp500"].items()}
    dow = {_norm(s) for s in uni["dow"]}
    sox = {_norm(s) for s in SOX}
    extra = {_norm(s) for s in EXTRA}
    # 手動資料已有的美股財報（標題裡的代號）→ 不重複
    have = {}
    for e in manual:
        if e.get("c") == "us":
            for sym in re.findall(r"[（(]([A-Z0-9./]{1,6})[）)]", e.get("t", "")):
                have.setdefault(_norm(sym), []).append(e["d"])
    out, seen = [], set()
    for r in rows:
        sym = _norm(r["symbol"])
        if sym not in sp and sym not in sox and sym not in extra:
            continue
        if sym in seen:
            continue
        if any(abs((date.fromisoformat(x) - date.fromisoformat(r["_d"])).days) <= 21 for x in have.get(sym, [])):
            continue
        seen.add(sym)
        name = sp[sym][1] if sym in sp else re.sub(r"\s+(Inc|Corp|Corporation|Ltd|Limited|Holdings?|plc|N\.V\.|Co)\.?$", "", r["name"]).strip()
        if "Earnings" not in r.get("event", "Earnings"):
            continue
        t = r.get("time", "")
        tm = {"time-pre-market": "美股盤前公布", "time-after-hours": "美股盤後公布"}.get(t, "公布時間未定")
        fq = (r.get("fiscalQuarterEnding") or "").replace("/", " ")
        ev = {"d": r["_d"], "c": "us", "t": f"{name}（{r['symbol']}）財報", "tm": tm, "st": "e",
              "u": "https://finance.yahoo.com/calendar/earnings?symbol=" + r["symbol"], "a": 1,
              "n": f"{SRC_NOTE}" + (f"；財報涵蓋季度結束：{fq}" if fq else "") + ("；道瓊成分股" if sym in dow else "") + ("；費半成分股" if sym in sox else "")}
        if not (sym in dow or sym in sox or sym in extra):
            ev["mn"] = 1
        out.append(ev)
    return sorted(out, key=lambda e: (e["d"], e["t"]))
