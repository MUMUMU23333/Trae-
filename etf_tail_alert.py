# -*- coding: utf-8 -*-
"""ETF 尾盘30分钟放量预警（收盘后运行）

规则（四路并联，任一成立即触发）：
  1) 尾盘突袭：尾盘占比 = 14:30-15:00 成交量 / 当日全天成交量 > 滚动 P90
  2) 全天放量：当日全天量 >= 自身中位量 * FULLDAY_MULT，且尾盘占比不弱于自身中位
     （捕捉「全天均匀建仓」——国家队最典型的手法，旧版尾盘占比口径会因分母
      同步放大而失明，2026-12-09 的 588080 就是这样被漏掉的）
  3) 一级申赎：|单日份额变动| / 前一日份额 >= 该 ETF 自身 180 日 P90
     （按「变动比例」而非绝对金额，510230 的 6 亿与 510300 的 2400 亿同一把尺；
      旧版用绝对金额 + 溢价门槛，既不公平又会在折价时整段丢失信号）
  4) 最后5分钟占比 > 滚动 P90（原口径保留）
  - 所有阈值按 ROLL_DAYS=180 个交易日滚动重算，不再写死常态期常量
  - 触发时输出：ETF、成立的通路、当日/尾盘涨跌、盘口深度、单日份额变动
  - 未触发：不输出、不推送
份额说明：一律以东财官方日度份额（RPT_FUND_ETF_SHARECHANGE）为准。
          行情 f84 收盘后并不立即刷新（实测 510300 于 12-08 读到的仍是
          12-03 的份额），拿它与旧快照相减会凭空造出巨额申赎。
盘口说明：腾讯行情五档快照（收盘后为最后成交时刻的挂单快照），
          买5/卖5 ≥ BOOK_HIT_RATIO 视为买盘深度显著占优。
颜色说明：飞书卡片里净申购用红色加粗、净赎回用绿色加粗（A股红涨绿跌），
          标题在申赎比例超过 FLOW_ALERT_PCT 时整体染色，便于一眼识别方向。
时间说明：GitHub Actions 的 schedule 常有 8~13 小时延迟，跑到时已是次日凌晨。
          旧版用 hour<15 直接跳过导致整天漏推，现改为自动回补最近已收盘交易日。
可选：设置环境变量 FEISHU_WEBHOOK（及 FEISHU_SECRET）后，触发时推送到飞书群机器人。
"""
import argparse
import base64
import csv
import datetime
import hashlib
import hmac
import json
import os
import statistics
import subprocess
import sys
import time
from collections import Counter

import requests

# code, secid, name, 30分钟中位(%), 30分钟P90(%), 5分钟P90(%),
#       申赎比例中位(%), 申赎比例P90(%)
# 阈值统一按最近 180 个交易日标定；运行时还会用滚动窗口重算，
# 这里的常量仅作历史不足时的兜底。
ETFS = [
    ("510300", "1.510300", "沪深300ETF华泰柏瑞", 16.09, 35.32, 4.77, 1.02, 4.19),
    ("510310", "1.510310", "沪深300ETF易方达", 15.57, 34.62, 4.01, 0.55, 4.06),
    ("510330", "1.510330", "沪深300ETF华夏", 15.14, 35.20, 3.98, 0.37, 3.08),
    ("159919", "0.159919", "沪深300ETF嘉实", 14.66, 29.11, 2.57, 0.65, 3.88),
    ("510050", "1.510050", "上证50ETF华夏", 16.29, 30.92, 5.73, 2.01, 6.39),
    ("510500", "1.510500", "中证500ETF南方", 15.03, 26.25, 6.27, 2.09, 7.31),
    ("512100", "1.512100", "中证1000ETF南方", 15.82, 27.27, 4.64, 3.17, 15.18),
    ("159845", "0.159845", "中证1000ETF华夏", 10.86, 19.18, 2.08, 5.75, 19.49),
    ("588000", "1.588000", "科创50ETF华夏", 11.27, 18.40, 3.31, 1.19, 3.90),
    ("588080", "1.588080", "科创50ETF易方达", 10.36, 18.11, 2.48, 0.83, 2.30),
    ("159915", "0.159915", "创业板ETF易方达", 10.77, 16.94, 2.72, 1.43, 4.58),
    # 大金融三只（原策略缺口，从 game 版移植标的）
    ("512880", "1.512880", "证券ETF国泰", 13.07, 18.49, 3.67, 0.41, 1.28),
    ("512800", "1.512800", "银行ETF华宝", 14.96, 23.01, 3.52, 0.76, 3.40),
    ("510230", "1.510230", "金融ETF国泰", 8.70, 21.61, 1.08, 1.07, 4.42),
]

# 同指数合并统计，阈值同样按 180 个交易日标定
GROUPS = [
    {"name": "沪深300",
     "codes": ["510300", "510310", "510330", "159919"],
     "median": 16.16, "p90": 44.04, "p90_5": 4.10,
     "flow_median": 0.73, "flow_p90": 4.57},
    {"name": "上证50", "codes": ["510050"],
     "median": 16.29, "p90": 30.92, "p90_5": 5.73,
     "flow_median": 2.01, "flow_p90": 6.39},
    {"name": "中证500", "codes": ["510500"],
     "median": 15.03, "p90": 26.25, "p90_5": 6.27,
     "flow_median": 2.09, "flow_p90": 7.31},
    {"name": "中证1000", "codes": ["512100", "159845"],
     "median": 13.93, "p90": 23.54, "p90_5": 3.75,
     "flow_median": 3.75, "flow_p90": 15.87},
    {"name": "科创50", "codes": ["588000", "588080"],
     "median": 11.21, "p90": 18.91, "p90_5": 3.09,
     "flow_median": 1.13, "flow_p90": 3.36},
    {"name": "创业板", "codes": ["159915"],
     "median": 10.77, "p90": 16.94, "p90_5": 2.72,
     "flow_median": 1.43, "flow_p90": 4.58},
    {"name": "大金融", "codes": ["512880", "512800", "510230"],
     "median": 13.95, "p90": 18.88, "p90_5": 3.28,
     "flow_median": 0.39, "flow_p90": 1.20},
]

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
SHARE_HIST_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
SHARE_HIST_REPORT = "RPT_FUND_ETF_SHARECHANGE"
SINA_KLINE_URL = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
TENCENT_KLINE_URL = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q=%s"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, "etf_tail_alert_log.csv")
SNAP_FILE = os.path.join(BASE_DIR, "etf_shares_snapshot.csv")
CONFIG_FILE = os.path.join(BASE_DIR, "etf_alert_config.json")
REPO_SLUG = "MUMUMU23333/Trae-"
RAW_BASE = "https://raw.githubusercontent.com/%s/main" % REPO_SLUG
STATE_DIR = os.path.join(BASE_DIR, "state")
LAST_RUN_FILE = os.path.join(STATE_DIR, "last_run.json")
LOCAL_PUSH_FILE = os.path.join(STATE_DIR, "local_push.json")

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://quote.eastmoney.com/",
})


def request_json(url, params, retries=3):
    last = None
    for i in range(retries):
        try:
            resp = SESSION.get(url, params=params, timeout=12)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            last = exc
            time.sleep(0.6 * (i + 1))
    raise last


def market_symbol(secid):
    num = secid.split(".")[1]
    return ("sh" if secid.startswith("1.") else "sz") + num


def parse_tencent_bars(block, key):
    bars = []
    for item in block.get(key, []):
        if len(item) < 6:
            continue
        raw = str(item[0])  # 202612011500
        dt = "%s-%s-%s %s:%s" % (raw[0:4], raw[4:6], raw[6:8],
                                 raw[8:10], raw[10:12])
        bars.append({
            "dt": dt,
            "close": float(item[2]),
            "volume": float(item[5]),
        })
    return bars


def fetch_tencent_bars(secid, minutes):
    """腾讯财经分钟 K 线，作为新浪/东财之外的第三路数据源。"""
    sym = market_symbol(secid)
    period = "m%d" % minutes
    # 腾讯单次上限约 800 根（100 个交易日）；再多会被截断回 320，故不贪多
    cnt = 800 if minutes == 30 else 320
    data = request_json(TENCENT_KLINE_URL, {
        "param": "%s,%s,,%d" % (sym, period, cnt)}, retries=2)
    block = ((data.get("data") or {}).get(sym) or {})
    return parse_tencent_bars(block, period)


def fetch_sina_bars(secid, minutes):
    # 30 分钟线要覆盖 180 个交易日 + 当日缓冲：每日 8 根 → 约 1500 根。
    # 旧版只取 200 根（25 个交易日），标定窗口因此被迫缩到 25 天。
    datalen = "1500" if minutes == 30 else "300"
    data = request_json(SINA_KLINE_URL, {
        "symbol": market_symbol(secid), "scale": str(minutes),
        "ma": "no", "datalen": datalen}, retries=2)
    bars = []
    for item in data or []:
        bars.append({
            "dt": item["day"],
            "close": float(item["close"]),
            "volume": float(item["volume"]),
        })
    return bars


def fetch_eastmoney_bars(secid, minutes):
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "klt": str(minutes),
        "fqt": "0",
        "beg": "0",
        "end": "20500101",
        "lmt": "300",
    }
    resp = request_json(KLINE_URL, params)
    data = resp.get("data") or {}
    bars = []
    for line in data.get("klines", []):
        p = line.split(",")
        if len(p) < 7:
            continue
        bars.append({
            "dt": p[0],
            "close": float(p[2]),
            "volume": float(p[5]),
        })
    return bars


def fetch_min(secid, minutes):
    """分钟K线：新浪 → 腾讯 → 东方财富；可用 ETF_KLINE_SOURCE 强制指定。"""
    providers = {
        "sina": lambda: fetch_sina_bars(secid, minutes),
        "tencent": lambda: fetch_tencent_bars(secid, minutes),
        "eastmoney": lambda: fetch_eastmoney_bars(secid, minutes),
    }
    forced = os.environ.get("ETF_KLINE_SOURCE", "").strip().lower()
    names = [forced] if forced in providers else list(providers.keys())
    label = "%dmin" % minutes
    for name in names:
        try:
            bars = providers[name]()
            print("[%s] %s %s bars=%d" % (label, secid, name, len(bars or [])),
                  file=sys.stderr)
            if bars:
                return bars
        except Exception as exc:
            print("[%s] %s %s error=%s" % (label, secid, name, exc),
                  file=sys.stderr)
    return []


def fetch_5min(secid):
    return fetch_min(secid, 5)


def fetch_30min(secid):
    return fetch_min(secid, 30)


def fetch_share(secid, code):
    """返回 (最新价, 总份额份数, 折溢价率%)。"""
    price, shares, premium = None, None, None
    try:
        d = request_json(QUOTE_URL, {"secid": secid, "fields": "f43,f84"},
                         retries=1).get("data") or {}
        price = float(d.get("f43")) / 1000.0
        shares = float(d.get("f84"))
    except Exception:
        pass
    try:
        resp = SESSION.get(TENCENT_QUOTE_URL % market_symbol(secid), timeout=8)
        resp.encoding = "gbk"
        parts = resp.text.split('"')[1].split("~")
        tprice = float(parts[3])
        tshares = float(parts[72])
        iopv = float(parts[78]) if parts[78] else 0.0
        if price is None:
            price = tprice
        if shares is None or shares <= 0:
            shares = tshares
        if iopv > 0:
            premium = (tprice - iopv) / iopv * 100
    except Exception:
        pass
    if shares and shares > 0:
        return price, shares, premium
    return price, None, premium


def fetch_share_hist(code, pages=1):
    """东财官方日度份额历史（RPT_FUND_ETF_SHARECHANGE）。

    这是权威口径：行情 f84 在收盘后并不立即更新，实测 510300 于 12-08
    读到的仍是 12-03 的份额，拿它跟上一份快照相减会算出完全不存在的
    「147 亿申购」。官方日度数据与 f84 在 T 日一致，且能回溯半年以上。

    返回 [(date, shares_in_share, price_ignored)]，按日期升序。
    """
    out = {}
    for page in range(1, pages + 1):
        try:
            resp = SESSION.get(SHARE_HIST_URL, params={
                "reportName": SHARE_HIST_REPORT,
                "columns": "SECURITY_CODE,CHANGE_DATE,TOTAL_SHARE",
                "filter": '(SECURITY_CODE="%s")' % code,
                "pageNumber": str(page), "pageSize": "260",
                "sortColumns": "CHANGE_DATE", "sortTypes": "-1",
                "source": "WEB", "client": "WEB",
            }, timeout=20)
            data = ((resp.json().get("result") or {}).get("data") or [])
        except Exception as exc:
            print("[share_hist] %s page%d 失败: %s" % (code, page, exc),
                  file=sys.stderr)
            continue
        for d in data:
            day = (d.get("CHANGE_DATE") or "")[:10]
            tot = d.get("TOTAL_SHARE")
            if day and tot:
                try:
                    # TOTAL_SHARE 单位为「万份」
                    out[day] = float(tot) * 1e4
                except Exception:
                    continue
        if len(data) < 260:
            break
    return sorted(out.items())


def flow_calib(hist, today, fallback):
    """用官方份额历史的最近 ROLL_DAYS 天，标定申赎比例的中位与 P90。

    比例 = |当日份额 - 前一日份额| / 前一日份额 * 100，天然与规模无关，
    比绝对金额公平得多：510230 规模 6 亿、510300 规模 2400 亿，
    同样的 1% 才是同一量级的信号。
    """
    days = [d for d, _ in hist]
    seq = dict(hist)
    ratios = []
    for i, d in enumerate(days):
        if d >= today:
            break
        if i == 0:
            continue
        prev = seq.get(days[i - 1])
        cur = seq.get(d)
        if not prev or not cur or prev <= 0:
            continue
        ratios.append(abs(cur - prev) / prev * 100)
    ratios = ratios[-ROLL_DAYS:]
    if len(ratios) < ROLL_MIN_DAYS:
        return fallback[0], fallback[1], len(ratios)
    return statistics.median(ratios), percentile(ratios, 0.9), len(ratios)


def share_at(hist, day):
    """取指定交易日的官方份额；当天缺失时回退到最近一个不晚于 day 的记录。"""
    best = None
    for d, s in hist:
        if d <= day:
            best = (d, s)
        else:
            break
    return best


def fetch_book(secid):
    """腾讯行情五档快照，返回买5/卖5 合计挂单量（手）与比值。

    收盘后取到的是最后成交时刻的挂单快照，用于判断收盘时买盘/卖盘深度。
    """
    try:
        resp = SESSION.get(TENCENT_QUOTE_URL % market_symbol(secid), timeout=8)
        resp.encoding = "gbk"
        parts = resp.text.split('"')[1].split("~")
        buy5 = 0.0
        sell5 = 0.0
        for i in (10, 12, 14, 16, 18):
            try:
                buy5 += float(parts[i])
            except Exception:
                pass
        for i in (20, 22, 24, 26, 28):
            try:
                sell5 += float(parts[i])
            except Exception:
                pass
        if buy5 <= 0 and sell5 <= 0:
            return None
        ratio = buy5 / sell5 if sell5 > 0 else None
        return {
            "buy5": buy5,
            "sell5": sell5,
            "ratio": ratio,
            "hit": ratio is not None and ratio >= BOOK_HIT_RATIO,
        }
    except Exception:
        return None


def load_prev_snapshots(today):
    prev = {}
    if not os.path.exists(SNAP_FILE):
        return prev
    try:
        with open(SNAP_FILE, "r", newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r["date"] < today:
                    if r["code"] not in prev or r["date"] > prev[r["code"]]["date"]:
                        prev[r["code"]] = r
    except Exception:
        return {}
    return prev


def save_snapshots(today, records):
    rows = []
    if os.path.exists(SNAP_FILE):
        try:
            with open(SNAP_FILE, "r", newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
        except Exception:
            rows = []
    rows = [r for r in rows if not (r["date"] == today and r["code"] in records)]
    for code, rec in records.items():
        rows.append({"date": today, "code": code,
                     "shares": "%.0f" % rec["shares"],
                     "price": "%.3f" % rec["price"]})
    with open(SNAP_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "code", "shares", "price"])
        writer.writeheader()
        writer.writerows(rows)


CUM_BASE_DATE = "2026-09-30"
FLOW_ALERT_PCT = 2.0  # 申赎比例达到 2% 才在正文里「提及」（与自身规模挂钩，绝对金额不再作门槛）
FLOW_TRIGGER_MULT = 1.0  # 申赎比例 >= 自身 180 日 P90 * 此倍数，即视为触发
BOOK_HIT_RATIO = 1.5  # 收盘买5/卖5 挂单量比 ≥ 此值视为买盘深度显著占优
FULLDAY_MULT = 2.5  # 全天成交量 >= 自身中位 * 此倍数，视为全天放量
ROLL_DAYS = 180  # 滚动标定窗口（交易日），与 180 日标定口径一致
ROLL_MIN_DAYS = 30  # 滚动标定最少样本天数，不足则退回常量兜底值
TRADING_LOOKBACK_DAYS = 10  # 回补最近交易日时向前探测的天数上限
# 各 ETF 在 2026-09-30 的份额（按三季报期末资产净值 / 期末份额净值计算）
BASE_SHARES = {
    "510300": 24119741093,
    "510310": 12031855657,
    "510330": 7489181349,
    "159919": 6866243871,
    "510050": 23022683694,
    "510500": 9436517841,
    "512100": 7565310372,
    "159845": 2276399657,
    "588000": 58237416333,
    "588080": 29068331008,
    "159915": 20615169245,
}


def percentile(values, q):
    """线性插值分位数，与 calibrate_thresholds.py 口径一致。"""
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    vs = sorted(values)
    idx = q * (len(vs) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(vs) - 1)
    frac = idx - lo
    return vs[lo] * (1 - frac) + vs[hi] * frac


def rolling_calib(days, today, fallback):
    """用 today 之前 ROLL_DAYS 个交易日，滚动重算 median / p90 / p90_5。

    返回 (median, p90, p90_5, sample_days)。样本不足 ROLL_MIN_DAYS 时
    原样返回 fallback，避免历史太短时把阈值算飞。
    """
    past = sorted(d for d in days if d < today)[-ROLL_DAYS:]
    ratios, totals = [], []
    for d in past:
        bs = sorted(days[d], key=lambda x: x["dt"])
        if len(bs) < 5:
            continue
        tot = sum(b["volume"] for b in bs)
        if tot <= 0:
            continue
        totals.append(tot)
        ratios.append(bs[-1]["volume"] / tot * 100)
    if len(ratios) < ROLL_MIN_DAYS:
        return fallback[0], fallback[1], fallback[2], len(ratios)
    return (statistics.median(ratios), percentile(ratios, 0.9),
            fallback[2], len(ratios))


def analyze(etf, today):
    code, secid, name, median, p90, p90_5, flow_med, flow_p90 = etf
    try:
        bars = fetch_30min(secid)
    except Exception as exc:
        return None, "fetch_error:%s" % exc

    days = {}
    for b in bars:
        days.setdefault(b["dt"][:10], []).append(b)
    if today not in days:
        return None, "no_data_today"
    today_bars = sorted(days[today], key=lambda x: x["dt"])
    if len(today_bars) < 5:
        return None, "incomplete_today"

    total = sum(b["volume"] for b in today_bars)
    if total <= 0:
        return None, "zero_volume"
    tail = today_bars[-1]["volume"]
    ratio = tail / total * 100
    median, p90, p90_5, calib_days = rolling_calib(days, today,
                                                   (median, p90, p90_5))
    past_totals = []
    for d in sorted(days):
        if d >= today:
            break
        bs = sorted(days[d], key=lambda x: x["dt"])
        if len(bs) < 5:
            continue
        tot_d = sum(b["volume"] for b in bs)
        if tot_d > 0:
            past_totals.append(tot_d)
    med_total = statistics.median(past_totals) if past_totals else 0.0
    full_mult = (total / med_total) if med_total else 0.0
    # 供组级合并标定使用：{date: (全天量, 尾盘量)}
    daily = {}
    for d in sorted(days):
        bs = sorted(days[d], key=lambda x: x["dt"])
        if len(bs) < 5:
            continue
        tot_d = sum(b["volume"] for b in bs)
        if tot_d > 0:
            daily[d] = (tot_d, bs[-1]["volume"])

    close = today_bars[-1]["close"]
    prev_dates = sorted(d for d in days if d < today)
    day_chg = None
    if prev_dates:
        prev_bars = sorted(days[prev_dates[-1]], key=lambda x: x["dt"])
        prev_close = prev_bars[-1]["close"]
        if prev_close:
            day_chg = (close - prev_close) / prev_close * 100

    tail_chg = None
    for b in today_bars:
        if b["dt"][11:16] == "14:30" and b["close"]:
            tail_chg = (close - b["close"]) / b["close"] * 100

    price, live_shares, premium = fetch_share(secid, code)
    book = fetch_book(secid)

    # 份额改用东财官方日度历史：行情 f84 收盘后不立即刷新，用它当「当日份额」
    # 会跟滞后数日的旧快照相减，凭空造出巨额申赎（2026-12-09 的假 147 亿即如此）。
    try:
        hist = fetch_share_hist(code)
    except Exception as exc:
        print("[share_hist] %s 获取失败: %s" % (code, exc), file=sys.stderr)
        hist = []
    cur = share_at(hist, today)
    shares = cur[1] if cur else live_shares
    share_date = cur[0] if cur else None
    prev_hist = None
    if hist:
        idx = [i for i, (d, _) in enumerate(hist) if d < (share_date or today)]
        if idx:
            prev_hist = hist[idx[-1]]
    flow_med, flow_p90, flow_calib_days = flow_calib(
        hist, today, (flow_med, flow_p90))
    flow_pct = None
    flow_prev_date = None
    if prev_hist and prev_hist[1] > 0 and shares:
        flow_pct = (shares - prev_hist[1]) / prev_hist[1] * 100
        flow_prev_date = prev_hist[0]

    ratio5 = None
    total5 = 0.0
    last5 = 0.0
    try:
        bars5 = fetch_5min(secid)
        days5 = {}
        for b in bars5:
            days5.setdefault(b["dt"][:10], []).append(b)
        today5 = sorted(days5.get(today, []), key=lambda x: x["dt"])
        # 不同数据源对收盘 5 分钟 K 线的时间戳可能是 14:55 或 15:00
        last_hm = today5[-1]["dt"][11:16] if today5 else ""
        if len(today5) >= 40 and last_hm in ("14:55", "15:00"):
            total5 = sum(b["volume"] for b in today5)
            if total5 > 0:
                last5 = today5[-1]["volume"]
                ratio5 = last5 / total5 * 100
    except Exception:
        ratio5 = None

    hit30 = ratio > p90
    hit5 = ratio5 is not None and ratio5 > p90_5
    # 全天放量：量能倍数够大，且尾盘没有明显弱于常态（>中位）
    hit_full = full_mult >= FULLDAY_MULT and ratio > median
    # 一级申赎：按「份额变动 / 自身规模」判定，彻底摆脱绝对金额与规模差异
    flow_hit = (flow_pct is not None
                and abs(flow_pct) >= flow_p90 * FLOW_TRIGGER_MULT)

    row = {
        "date": today,
        "code": code,
        "name": name,
        "ratio": ratio,
        "median": median,
        "p90": p90,
        "ratio5": ratio5,
        "p90_5": p90_5,
        "calib_days": calib_days,
        "daily": daily,
        "hit30": hit30,
        "hit5": hit5,
        "hit_full": hit_full,
        "full_mult": full_mult,
        "med_total": med_total,
        "vol_total": total,
        "vol_tail30": tail,
        "vol_total5": total5,
        "vol_tail5": last5,
        "day_chg": day_chg,
        "tail_chg": tail_chg,
        "price": price,
        "shares": shares,
        "share_date": share_date,
        "live_shares": live_shares,
        "flow_pct": flow_pct,
        "flow_median": flow_med,
        "flow_p90": flow_p90,
        "flow_calib_days": flow_calib_days,
        "flow_prev_date": flow_prev_date,
        "flow_hit": flow_hit,
        "premium": premium,
        "book": book,
        "triggered": hit30 or hit5 or hit_full or flow_hit,
    }
    return row, "ok"


def apply_flow_trigger(rows, prev_map):
    """兼容层：申赎判定已在 analyze() 内按官方份额历史完成。

    保留此函数是为了不打断 main() 的调用顺序；它只补一个「金额」字段，
    供正文与日志展示（金额 = 份额变动 * 价格），不再参与触发判定。
    """
    for r in rows:
        r["flow_amt_yi"] = None
        if r.get("shares") is None or r.get("price") is None:
            continue
        pct = r.get("flow_pct")
        if pct is None:
            continue
        prev = r["shares"] / (1 + pct / 100.0) if pct > -100 else None
        if prev:
            r["flow_delta_yi"] = (r["shares"] - prev) / 1e8
            r["flow_amt_yi"] = abs(r["shares"] - prev) / 1e8 * r["price"]
    return rows


def direction(chg):
    if chg is None:
        return "涨跌未知"
    if chg > 0.005:
        return "上涨"
    if chg < -0.005:
        return "下跌"
    return "平盘"


def share_delta_yi(row, prev):
    if not prev or not row.get("shares"):
        return None
    try:
        return (row["shares"] - float(prev["shares"])) / 1e8
    except Exception:
        return None


def infer_conclusion(row, group_count, delta):
    """基于尾盘方向、放量倍数、同指数联动、份额变化做量价特征推断。"""
    tail = row["tail_chg"]
    day = row["day_chg"]
    if tail is None:
        action = "尾盘大额成交（方向未知）"
    elif tail > 0.05:
        if day is not None and day < 0:
            action = "尾盘承接迹象（买盘占优，交易主体未确认）"
        else:
            action = "尾盘买盘占优（大额买入迹象，交易主体未确认）"
    elif tail < -0.05:
        if day is not None and day < 0:
            action = "尾盘打压迹象（卖盘占优，交易主体未确认）"
        else:
            action = "尾盘卖盘占优（大额卖出迹象，交易主体未确认）"
    else:
        action = "尾盘大额换手（方向不明）"

    score = 0
    if row.get("hit_full"):
        score += 1
    if row["ratio"] >= row["median"] * 2:
        score += 1
    if row["ratio"] >= row["median"] * 3:
        score += 1
    if row.get("hit5"):
        score += 1
    if group_count >= 2:
        score += 1
    book = row.get("book") or {}
    book_ratio = book.get("ratio")
    if book_ratio is not None:
        # 收盘盘口买5/卖5 深度与尾盘方向一致时加权，反向时扣分
        if "买" in action and book_ratio >= BOOK_HIT_RATIO:
            score += 1
        elif "卖" in action and book_ratio <= 1.0 / BOOK_HIT_RATIO:
            score += 1
        elif "买" in action and book_ratio <= 1.0 / BOOK_HIT_RATIO:
            score -= 1
        elif "卖" in action and book_ratio >= BOOK_HIT_RATIO:
            score -= 1
    if delta is not None:
        if "买入" in action and delta > 0:
            score += 1
        elif "卖出" in action and delta < 0:
            score += 1
        elif "买入" in action and delta < 0:
            score -= 1
        elif "卖出" in action and delta > 0:
            score -= 1

    conf = "高" if score >= 3 else ("中" if score >= 1 else "低")
    if "方向不明" in action or "方向未知" in action:
        conf = "低"
    return action, conf


RED = '<font color="red">%s</font>'
GREEN = '<font color="green">%s</font>'


def fmt_flow(row, md=True, force=False):
    """申赎方向标签：净申购=红加粗，净赎回=绿加粗（A股习惯，红涨绿跌）。

    这是「国家队在场」最直接的证据：份额增加说明真金白银申购进来，
    减少说明大额赎回。颜色让人一眼分辨方向，不必读数字。

    染色条件（任一）：
      - abs(变动比例) >= FLOW_ALERT_PCT（绝对幅度够大）
      - 该标的 flow_hit 成立（超过自身 180 日 P90，统计意义上的异常）
      - force=True（调用方已知这一行是异常标的）
    阈值不满足时只输出文字不染色，否则天天 +0.01% 也标红，颜色就失效了。
    """
    pct = row.get("flow_pct")
    if pct is None:
        return None
    up = pct > 0
    body = "%s %+.2f%%" % ("申购" if up else "赎回", pct)
    if not md:
        return body
    big = (abs(pct) >= FLOW_ALERT_PCT or row.get("flow_hit") or force)
    if not big:
        return body
    return (RED if up else GREEN) % ("**%s**" % body)


def flow_money_text(row):
    """申赎对应的金额（亿元），仅作辅助，不参与判定。"""
    amt = row.get("flow_amt_yi")
    if amt is None:
        return ""
    return "约%.0f亿" % amt


def share_text(row, prev):
    """单日份额确认：一行说清「总份额、变动比例、折溢价」。

    金额已在 chips 里跟申赎标签一起给出，这里不重复，避免同一行出现两次「约46亿」。
    """
    if not row.get("shares"):
        return "份额：数据获取失败"
    total_yi = row["shares"] / 1e8
    pct = row.get("flow_pct")
    if pct is None:
        return "份额：%.1f亿份" % total_yi
    prem = row.get("premium")
    if prem is None:
        prem_txt = ""
    elif prem >= 0.10:
        prem_txt = "，溢价%.2f%%" % prem
    elif prem <= -0.10:
        prem_txt = "，折价%.2f%%" % abs(prem)
    else:
        prem_txt = "，近平价"
    return "份额：%.1f亿份 %+.2f%%%s" % (total_yi, pct, prem_txt)


def book_text(row):
    """收盘盘口买5/卖5 深度对比（纯文本）。"""
    book = row.get("book")
    if not book:
        return ""
    ratio = book.get("ratio")
    if ratio is None:
        return "盘口：卖5 挂单为空"
    tag = "买盘占优" if book.get("hit") else (
        "卖盘占优" if ratio <= 1.0 / BOOK_HIT_RATIO else "中性")
    return "盘口 %.2f（%s）" % (ratio, tag)


def cumulative_text(row):
    """本轮累计：与 2026-09-30 的份额对比。"""
    base = row.get("base_shares") or 0
    if not base or not row.get("shares"):
        return ""
    delta = (row["shares"] - base) / 1e8
    pct = delta / (base / 1e8) * 100
    if abs(delta) < 0.05:
        return "本轮累计持平"
    return "本轮累计 %+.1f%%" % pct


def trigger_chips(row, md=True):
    """把成立的通路压成短标签（正文里最需要一眼看到的信息）。"""
    chips = []
    if row.get("hit_full"):
        chips.append("全天放量 %.1f×" % row["full_mult"])
    if row.get("hit30"):
        chips.append("尾盘占比 %.1f%%（P90 %.1f%%）" % (row["ratio"], row["p90"]))
    if row.get("hit5"):
        chips.append("末5分钟 %.2f%%（P90 %.1f%%）" % (row["ratio5"], row["p90_5"]))
    out = []
    for c in chips:
        out.append("**%s**" % c if md else c)
    return out


def member_line(row, md=True):
    """组内单只异动点名（避免 588080 这类被组级合并淹没）。

    单成员组（上证50/中证500/创业板）不重复输出——组就是那只 ETF，
    再点一次名只是噪音。
    """
    codes = row.get("members") or []
    if len(codes) <= 1:
        return ""
    items = []
    for m in row.get("member_triggers") or []:
        bits = []
        if m.get("hit_full"):
            bits.append("放量%.1f×" % (m.get("full_mult") or 0))
        if m.get("hit30"):
            bits.append("尾盘%.1f%%" % m["ratio"])
        if m.get("hit5"):
            bits.append("末5m%.2f%%" % m["ratio5"])
        if m.get("flow_hit"):
            bits.append("申赎%+.2f%%" % (m.get("flow_pct") or 0))
        if bits:
            items.append("%s %s" % (m["code"], "/".join(bits)))
    return " ・".join(items)


def head_text(row, md=True):
    """标题行：组名或单只名；申赎方向明显时整体染色，一眼分辨增持/减持。"""
    code = row["code"]
    name = row["name"]
    base = ("%s%s" % (code, name)) if row.get("members") else ("%s %s" % (code, name))
    if not md:
        return base
    bold = "**%s**" % base
    pct = row.get("flow_pct")
    if pct is not None and abs(pct) >= FLOW_ALERT_PCT:
        return (RED if pct > 0 else GREEN) % bold
    return bold


def conclusion_short(row):
    """一句话结论，替代旧版长串的「尾盘承接迹象（买盘占优，交易主体未确认）」。"""
    tail = row.get("tail_chg")
    day = row.get("day_chg")
    if tail is None:
        return "尾盘放量（方向未知）"
    if tail > 0.05:
        return "尾盘承接" if (day is not None and day < 0) else "尾盘买盘占优"
    if tail < -0.05:
        return "尾盘打压" if (day is not None and day < 0) else "尾盘卖盘占优"
    return "尾盘大额换手"


def build_line(row, prev, conclusion):
    """纯文本版（飞书降级 / 控制台输出）。"""
    chg = row["day_chg"]
    tail = row["tail_chg"]
    parts = [head_text(row, md=False)]
    chips = trigger_chips(row, md=False)
    fp = fmt_flow(row, md=False)
    if fp:
        chips.append(fp)
    if chips:
        parts.append("  " + " ・".join(chips))
    metrics = []
    if chg is not None:
        metrics.append("当日 %+.2f%%" % chg)
    if tail is not None:
        metrics.append("尾盘 %+.2f%%" % tail)
    bt = book_text(row)
    if bt:
        metrics.append(bt)
    if metrics:
        parts.append("  " + " ・".join(metrics))
    parts.append("  " + share_text(row, prev))
    ml = member_line(row, md=False)
    if ml:
        parts.append("  成员 " + ml)
    if row.get("missing"):
        parts.append("  缺数据 %s" % "/".join(row["missing"]))
    return "\n".join(parts)


def build_md_line(row, prev, conclusion):
    """飞书卡片版：三行以内，变异口径彩色加粗。"""
    chg = row["day_chg"]
    tail = row["tail_chg"]
    parts = [head_text(row, md=True)]
    chips = trigger_chips(row, md=True)
    fp = fmt_flow(row, md=True, force=True)
    if fp:
        money = flow_money_text(row)
        chips.append(fp + ("" if not money else "（%s）" % money))
    if chips:
        parts.append(" ・".join(chips))
    metrics = []
    if chg is not None:
        metrics.append("当日 %+.2f%%" % chg)
    if tail is not None:
        metrics.append("尾盘 %+.2f%%" % tail)
    book = row.get("book")
    if book and book.get("ratio") is not None:
        br = book["ratio"]
        tag = "买盘占优" if book.get("hit") else (
            "卖盘占优" if br <= 1.0 / BOOK_HIT_RATIO else "中性")
        metrics.append("盘口 %.2f %s" % (br, tag))
    if metrics:
        parts.append(" ・".join(metrics))
    parts.append(share_text(row, prev))
    ml = member_line(row, md=True)
    if ml:
        parts.append("成员 " + ml)
    if row.get("missing"):
        parts.append("缺数据 " + "/".join(row["missing"]))
    return "\n".join(parts)


def append_log(rows, prev_map):
    exists = os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        if not exists:
            writer.writerow(["date", "code", "name", "tail_ratio", "median",
                             "p90", "day_chg", "tail_chg", "triggered",
                             "shares_yi", "share_chg_yi", "share_chg_pct",
                             "full_mult", "flow_amt_yi", "flow_hit"])
        for r in rows:
            shares_yi = "" if not r.get("shares") else "%.2f" % (r["shares"] / 1e8)
            chg_yi = pct = ""
            prev = prev_map.get(r["code"])
            if prev and r.get("shares"):
                try:
                    d = (r["shares"] - float(prev["shares"])) / 1e8
                    chg_yi = "%.2f" % d
                    pct = "%.2f" % (d / (float(prev["shares"]) / 1e8) * 100)
                except Exception:
                    pass
            writer.writerow([
                r["date"], r["code"], r["name"], "%.2f" % r["ratio"],
                r["median"], r["p90"],
                "" if r["day_chg"] is None else "%.2f" % r["day_chg"],
                "" if r["tail_chg"] is None else "%.2f" % r["tail_chg"],
                int(r["triggered"]), shares_yi, chg_yi, pct,
                "%.2f" % r.get("full_mult", 0.0),
                "" if r.get("flow_amt_yi") is None else "%.1f" % r["flow_amt_yi"],
                int(bool(r.get("flow_hit"))),
            ])


def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def push_feishu(text, markdown=None, title=None):
    cfg = load_config()
    webhook = (os.environ.get("FEISHU_WEBHOOK") or cfg.get("feishu_webhook") or "").strip()
    if not webhook:
        print("[feishu] 未配置 webhook，跳过推送", file=sys.stderr)
        return False
    extra = {}
    secret = (os.environ.get("FEISHU_SECRET") or cfg.get("feishu_secret") or "").strip()
    if secret:
        ts = str(int(time.time()))
        string_to_sign = "%s\n%s" % (ts, secret)
        sign = base64.b64encode(hmac.new(
            string_to_sign.encode("utf-8"), b"", hashlib.sha256).digest()).decode()
        extra["timestamp"] = ts
        extra["sign"] = sign

    def send(payload):
        try:
            resp = requests.post(webhook, json=payload, timeout=10)
            try:
                body = resp.json()
            except Exception:
                body = {}
            return resp.status_code, body
        except Exception as exc:
            print("[feishu] 推送异常: %s" % exc, file=sys.stderr)
            return None, {}

    if markdown:
        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text",
                          "content": title or "ETF尾盘放量预警"},
                "template": "red",
            },
            "elements": [{"tag": "div",
                          "text": {"tag": "lark_md", "content": markdown}},
                         {"tag": "hr"},
                         {"tag": "note", "elements": [
                             {"tag": "plain_text",
                              "content": "红=净申购　绿=净赎回　口径：尾盘占比/全天放量/"
                                         "申赎比例三路并联，阈值按 180 日滚动标定"}]}],
        }
        payload = {"msg_type": "interactive", "card": card}
        payload.update(extra)
    else:
        payload = {"msg_type": "text", "content": {"text": text}}
        payload.update(extra)

    status, body = send(payload)
    code = body.get("code")
    if status == 200 and code in (0, None):
        return True
    print("[feishu] 卡片推送失败: http=%s body=%s" % (status, body),
          file=sys.stderr)

    if markdown:
        fallback = {"msg_type": "text", "content": {"text": text}}
        fallback.update(extra)
        fstatus, fbody = send(fallback)
        if fstatus == 200 and fbody.get("code") in (0, None):
            print("[feishu] 已降级为文本消息推送", file=sys.stderr)
            return True
        print("[feishu] 文本降级推送也失败: http=%s body=%s"
              % (fstatus, fbody), file=sys.stderr)
    return False


def cn_now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))


def cn_today():
    return cn_now().strftime("%Y-%m-%d")


def is_closed(now=None):
    """当天是否已收盘（15:05 之后）。"""
    now = now or cn_now()
    return now.hour > 15 or (now.hour == 15 and now.minute >= 5)


def resolve_target(now=None):
    """最近一个已收盘交易日。

    GitHub Actions 的 schedule 经常延迟 8~13 小时，跑到时已经是次日凌晨。
    旧版用「当前时间未到 15:05 就跳过」，延迟到达的批次会被整天跳过，造成漏推。
    这里改为始终回补最近一个已收盘交易日，延迟多久都能补上。
    """
    now = now or cn_now()
    today = now.strftime("%Y-%m-%d")
    closed_today = is_closed(now)
    try:
        bars = fetch_30min("1.510300")
        dates = sorted({b["dt"][:10] for b in bars})
        if dates:
            last = dates[-1]
            if last < today:
                return last
            if closed_today:
                return last
            if len(dates) >= 2:
                return dates[-2]
    except Exception:
        pass
    d = now if closed_today else now - datetime.timedelta(days=1)
    for _ in range(TRADING_LOOKBACK_DAYS):
        if d.weekday() < 5:
            return d.strftime("%Y-%m-%d")
        d -= datetime.timedelta(days=1)
    return (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")


def resolve_target_for_fallback(now=None, tries=4, gap=20):
    """15:11 线下兜底专用：优先把统计日锁定在「今天」。

    云端 15:10 刚跑完，新浪/腾讯的当日 30 分钟 K 线偶有几十秒到几分钟的滞后。
    这时 resolve_target() 会误判「今天还没收盘」而回退到上一个交易日，
    线下就会拿着昨天的数据去补推（而云端写的是今天，两边日期对不上，
    还会被判成 missing 触发补推）。
    所以「今天是工作日且已过 15:05」时多等几轮，直到拿到今天的 K 线；
    真拿不到（节假日）才接受回退结果。
    """
    now = now or cn_now()
    today = now.strftime("%Y-%m-%d")
    expect_today = now.weekday() < 5 and is_closed(now)
    target = today
    for i in range(max(1, tries)):
        target = resolve_target(now)
        if target == today or not expect_today:
            return target
        if i < tries - 1:
            print("[guard] 当日K线尚未更新（解析为 %s），%ds 后重试 %d/%d"
                  % (target, gap, i + 1, tries - 1), file=sys.stderr)
            time.sleep(gap)
    return target


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _fetch_remote_via_api():
    """走 GitHub API 取 state/last_run.json（绕过 CDN，实时）。

    优先用已登录的 gh CLI（认证额度 5000/h），没有再用匿名 contents API。
    """
    try:
        got = subprocess.run(
            ["gh", "api", "/repos/%s/contents/state/last_run.json" % REPO_SLUG],
            capture_output=True, text=True, timeout=20)
        if got.returncode == 0:
            content = json.loads(got.stdout).get("content") or ""
            if content:
                return json.loads(base64.b64decode(content).decode("utf-8"))
    except Exception:
        pass
    try:
        api = ("https://api.github.com/repos/%s/contents/state/last_run.json"
               "?t=%d" % (REPO_SLUG, int(time.time())))
        resp = requests.get(api, headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/vnd.github+json"}, timeout=10)
        if resp.status_code == 200:
            content = resp.json().get("content") or ""
            if content:
                return json.loads(base64.b64decode(content).decode("utf-8"))
    except Exception:
        pass
    return {}


def fetch_remote_last_run(authoritative=False):
    """读取云端 state/last_run.json。

    raw.githubusercontent.com 有 CDN 缓存（分钟级）。轮询期间用 raw 成本低，
    但如果只看 raw，刚跑完的云端状态可能还是几分钟前的旧值，
    会把「云端已推送」误判成「没推」而重复推送。
    因此在真正决定补推之前，用 authoritative=True 再走一次 GitHub API 取实时内容。
    """
    if not authoritative:
        try:
            url = RAW_BASE + "/state/last_run.json?t=%d" % int(time.time())
            resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"},
                                timeout=10)
            if resp.status_code == 200:
                obj = resp.json()
                if obj:
                    return obj
        except Exception:
            pass
    return _fetch_remote_via_api()


def commit_local_marker(obj):
    """本机兜底推送成功后，尽力把标记写回 GitHub，供云端跳过。"""
    write_json(LOCAL_PUSH_FILE, obj)
    try:
        path = "/repos/%s/contents/state/local_push.json" % REPO_SLUG
        sha = None
        got = subprocess.run(["gh", "api", path], capture_output=True,
                             text=True, timeout=20)
        if got.returncode == 0:
            try:
                sha = json.loads(got.stdout).get("sha")
            except Exception:
                sha = None
        content = base64.b64encode(
            json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode()
        cmd = ["gh", "api", "--method", "PUT", path,
               "-f", "message=chore: local fallback pushed",
               "-f", "content=" + content, "-f", "branch=main"]
        if sha:
            cmd += ["-f", "sha=" + sha]
        subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception:
        pass


def build_group_rows(rows, prev_map):
    """同一指数的多只ETF按成交量合并，计算组级占比。

    组级 median / p90 同样按 ROLL_DAYS 滚动重算，与单只口径保持一致。
    """
    by_code = {r["code"]: r for r in rows}
    out = []
    for g in GROUPS:
        members = [by_code[c] for c in g["codes"] if c in by_code]
        if not members:
            print("[group] %s 全部成员数据缺失，跳过" % g["name"],
                  file=sys.stderr)
            continue
        today = members[0]["date"]
        missing = [c for c in g["codes"] if c not in by_code]
        if missing:
            print("[group] %s 缺少成员: %s" % (g["name"], ",".join(missing)),
                  file=sys.stderr)
        total = sum(r["vol_total"] for r in members)
        tail = sum(r["vol_tail30"] for r in members)
        if total <= 0:
            continue
        ratio = tail / total * 100

        # 组级滚动标定：把各成员的日序列按日相加后重算
        agg = {}
        for m in members:
            for d, (tot_d, tail_d) in (m.get("daily") or {}).items():
                slot = agg.setdefault(d, [0.0, 0.0])
                slot[0] += tot_d
                slot[1] += tail_d
        past = sorted(d for d in agg if d < today)[-ROLL_DAYS:]
        gr, gt = [], []
        for d in past:
            tot_d, tail_d = agg[d]
            if tot_d > 0:
                gr.append(tail_d / tot_d * 100)
                gt.append(tot_d)
        if len(gr) >= ROLL_MIN_DAYS:
            g_median = statistics.median(gr)
            g_p90 = percentile(gr, 0.9)
        else:
            g_median, g_p90 = g["median"], g["p90"]
        g_med_total = statistics.median(gt) if gt else 0.0
        g_full_mult = (total / g_med_total) if g_med_total else 0.0

        total5 = sum(r["vol_total5"] for r in members)
        tail5 = sum(r["vol_tail5"] for r in members)
        ratio5 = (tail5 / total5 * 100) if total5 > 0 else None

        def wavg(key, weight_key):
            pairs = [(r[key], r[weight_key]) for r in members
                     if r.get(key) is not None and r.get(weight_key)]
            if not pairs:
                return None
            sw = sum(w for _, w in pairs)
            return sum(v * w for v, w in pairs) / sw if sw else None

        shares_sum = sum(r.get("shares") or 0 for r in members)
        price = 0.0
        if shares_sum:
            price = sum((r.get("shares") or 0) * (r.get("price") or 0)
                        for r in members) / shares_sum

        prev_shares = 0.0
        prev_date = None
        for c in g["codes"]:
            p = prev_map.get(c)
            if not p:
                continue
            try:
                prev_shares += float(p["shares"])
                prev_date = p["date"]
            except Exception:
                continue
        prev_group = ({"shares": prev_shares, "date": prev_date}
                      if prev_shares else None)

        member_triggers = []
        for m in members:
            if not (m["hit30"] or m["hit5"] or m.get("hit_full")
                    or m.get("flow_hit")):
                continue
            member_triggers.append({
                "code": m["code"],
                "ratio": m["ratio"],
                "p90": m["p90"],
                "ratio5": m["ratio5"],
                "p90_5": m["p90_5"],
                "hit30": m["hit30"],
                "hit5": m["hit5"],
                "hit_full": bool(m.get("hit_full")),
                "flow_hit": bool(m.get("flow_hit")),
                "full_mult": m.get("full_mult") or 0.0,
                "flow_pct": m.get("flow_pct"),
                "flow_amt_yi": m.get("flow_amt_yi"),
            })

        # 组级盘口：各成员买5/卖5 挂单量直接相加
        book_members = [m["book"] for m in members if m.get("book")]
        book = None
        if book_members:
            buy5 = sum(b["buy5"] for b in book_members)
            sell5 = sum(b["sell5"] for b in book_members)
            ratio_book = (buy5 / sell5) if sell5 > 0 else None
            book = {
                "buy5": buy5,
                "sell5": sell5,
                "ratio": ratio_book,
                "hit": ratio_book is not None and ratio_book >= BOOK_HIT_RATIO,
            }

        row = {
            "code": g["name"],
            "name": "（%s）" % "/".join(g["codes"]),            "members": g["codes"],
            "ratio": ratio,
            "ratio5": ratio5,
            "median": g_median,
            "p90": g_p90,
            "p90_5": g["p90_5"],
            "calib_days": len(gr),
            "hit30": ratio > g_p90,
            "hit5": ratio5 is not None and ratio5 > g["p90_5"],
            "hit_full": g_full_mult >= FULLDAY_MULT and ratio > g_median,
            "full_mult": g_full_mult,
            "med_total": g_med_total,
            "vol_total": total,
            "vol_tail30": tail,
            "vol_total5": total5,
            "vol_tail5": tail5,
            "day_chg": wavg("day_chg", "vol_total"),
            "tail_chg": wavg("tail_chg", "vol_tail30"),
            "price": price,
            "premium": wavg("premium", "vol_total"),
            "shares": shares_sum,
            "base_shares": sum(BASE_SHARES.get(c, 0)
                               for c in g["codes"] if c in by_code),
            "amount": sum((r.get("shares") or 0) * (r.get("price") or 0)
                          for r in members),
            "member_hits": len(member_triggers),
            "member_triggers": member_triggers,
            "missing": missing,
            "book": book,
        }

        # 组级申赎：按「成员份额合计的变化比例」判定，与单只口径一致。
        # 组内各成员只数不等、规模差异大，所以先用总份额加权出比例，
        # 再用组级 180 日 flow P90 当阈值。
        g_prev_total = 0.0
        g_cur_total = 0.0
        for m in members:
            pct_m = m.get("flow_pct")
            if pct_m is None or not m.get("shares"):
                continue
            cur_m = m["shares"]
            prev_m = cur_m / (1 + pct_m / 100.0) if pct_m > -100 else 0.0
            g_cur_total += cur_m
            g_prev_total += prev_m
        row["flow_pct"] = None
        row["flow_hit"] = False
        row["flow_median"] = g.get("flow_median")
        row["flow_p90"] = g.get("flow_p90")
        row["flow_calib_days"] = len(gr)
        if g_prev_total > 0 and g_cur_total > 0:
            row["flow_pct"] = (g_cur_total - g_prev_total) / g_prev_total * 100
            row["flow_amt_yi"] = (abs(g_cur_total - g_prev_total) / 1e8
                                  * (price or 0))
            g_p90 = g.get("flow_p90") or 0.0
            if g_p90 > 0 and abs(row["flow_pct"]) >= g_p90 * FLOW_TRIGGER_MULT:
                row["flow_hit"] = True
        row["triggered"] = (row["hit30"] or row["hit5"]
                            or row["hit_full"] or row["flow_hit"])
        row["prev"] = prev_group
        out.append(row)
    return out


def wait_for_cloud(today, wait_sec=None, poll_sec=15):
    """线下兜底：先等云端给出当日结论，再决定要不要补推。

    只有「云端确实推送了」或「云端跑完且判定当日无信号」才静默；
    云端抓取失败 / 推送失败 / 压根没跑（cron-job.org 挂了、仓库积压）
    才由线下补推。等待是有上限的，避免云端彻底失联时永远不推。

    返回 (verdict, remote)：
      pushed  —— 云端已推送，线下静默
      ok      —— 云端跑完，判定当日无预警信号，线下静默
      no_data —— 云端判定休市/无当日数据，线下静默
      failed  —— 云端跑过但失败（fetch_failed / push_failed），线下补推
      missing —— 等到上限仍没有当日记录，线下补推
    """
    if wait_sec is None:
        try:
            wait_sec = int(os.environ.get("ETF_WAIT_CLOUD_SEC", "900"))
        except Exception:
            wait_sec = 900
    silent = ("ok", "no_data", "skipped_local")
    deadline = time.time() + max(0, wait_sec)
    last = {}
    while True:
        remote = fetch_remote_last_run()
        if remote:
            last = remote
        if remote.get("date") == today:
            if remote.get("pushed"):
                return "pushed", remote
            status = remote.get("status") or ""
            if status in silent:
                return "ok", remote
            if status in ("fetch_failed", "push_failed"):
                return "failed", remote
            # partial / 其它中间态：继续等云端写完结论
        if time.time() >= deadline:
            break
        time.sleep(min(poll_sec, max(0.5, deadline - time.time())))
    # 决定补推之前，再取一次实时状态，避免被 raw 的 CDN 缓存骗成重复推送
    fresh = fetch_remote_last_run(authoritative=True)
    if fresh:
        last = fresh
    if last.get("date") == today:
        if last.get("pushed"):
            return "pushed", last
        if last.get("status") in silent:
            return "ok", last
        if last.get("status") in ("fetch_failed", "push_failed"):
            return "failed", last
    return "missing", last


def main(mode, target_date=None):
    now = cn_now()
    if target_date is not None:
        today = target_date
    elif mode == "fallback":
        # 线下兜底比云端晚 1 分钟，必须防「当日K线还没出」把自己回退到昨天
        today = resolve_target_for_fallback(now)
        if today != now.strftime("%Y-%m-%d"):
            print("[guard] 本次运行回补交易日 %s（当前 %s）"
                  % (today, now.strftime("%Y-%m-%d %H:%M")), file=sys.stderr)
    elif mode == "cloud":
        # 不再因为「未到 15:05」直接放弃，而是回补最近已收盘交易日
        today = resolve_target(now)
        if today != now.strftime("%Y-%m-%d"):
            print("[guard] 本次运行回补交易日 %s（当前 %s）"
                  % (today, now.strftime("%Y-%m-%d %H:%M")), file=sys.stderr)
    else:
        today = cn_today()

    # 显式 --date 视为人工核对/回放，跳过所有去重，保证能完整算出当日结果
    explicit = target_date is not None

    if mode == "cloud" and not explicit:
        last = read_json(LAST_RUN_FILE)
        if last.get("date") == today and (last.get("pushed")
                                          or last.get("processed")):
            print("[skip] 云端 %s 已处理（pushed=%s status=%s），跳过本次补跑"
                  % (today, last.get("pushed"), last.get("status")),
                  file=sys.stderr)
            return 0

    marker = read_json(LOCAL_PUSH_FILE)
    local_pushed = (not explicit) and marker.get("date") == today \
        and marker.get("pushed")

    if mode == "cloud" and local_pushed:
        write_json(LAST_RUN_FILE, {
            "date": today, "status": "skipped_local", "alerts": 0,
            "pushed": True, "mode": "cloud", "ts": cn_now().isoformat()})
        return 0
    if mode == "fallback":
        if local_pushed:
            print("[fallback] 本地 %s 已推送过，静默" % today, file=sys.stderr)
            return 0
        verdict, remote = wait_for_cloud(today)
        print("[fallback] 云端结论=%s（date=%s status=%s pushed=%s ts=%s）"
              % (verdict, remote.get("date"), remote.get("status"),
                 remote.get("pushed"), remote.get("ts")), file=sys.stderr)
        if verdict in ("pushed", "ok"):
            return 0
        print("[fallback] 云端未完成推送（%s），由线下补推 %s"
              % (verdict, today), file=sys.stderr)

    prev_map = load_prev_snapshots(today)
    rows = []
    statuses = {}
    snapshots = {}
    for etf in ETFS:
        row, status = analyze(etf, today)
        statuses[etf[0]] = status
        if row:
            rows.append(row)
            if row.get("shares") and row.get("price"):
                snapshots[row["code"]] = {"shares": row["shares"],
                                          "price": row["price"]}
        elif status != "no_data_today":
            print("[fetch] %s %s" % (etf[0], status), file=sys.stderr)
    # 份额变化需要对比上一份快照，analyze() 阶段拿不到，这里补算触发标记
    apply_flow_trigger(rows, prev_map)
    # 显式 --date 是历史回放：不回写日志/快照，避免把「当前最新」数据
    # 冒充成历史记录，也避免重复追加同一交易日
    if rows and not explicit:
        append_log(rows, prev_map)
    if snapshots and not explicit:
        save_snapshots(today, snapshots)

    group_rows = build_group_rows(rows, prev_map)
    triggered = [r for r in group_rows if r["triggered"]]
    missing_all = sorted({c for r in group_rows for c in r.get("missing", [])})

    def write_state(status, alerts=0, pushed=False):
        if mode != "cloud" or explicit:
            return
        # processed 与 pushed 分开：无信号日也要标记「当天已跑完」，
        # 否则隔夜兜底 / 重复 dispatch 会反复重抓、重复追加日志。
        write_json(LAST_RUN_FILE, {
            "date": today, "status": status, "alerts": alerts,
            "pushed": pushed,
            "processed": pushed or status in ("ok", "partial", "no_data"),
            "rows": len(rows), "missing": missing_all,
            "mode": "cloud", "ts": cn_now().isoformat()})

    if not triggered:
        if not rows:
            # 全部无当日数据：若都是“今天没K线”更像休市，否则是抓取失败
            holiday = all(s == "no_data_today" for s in statuses.values())
            write_state("no_data" if holiday else "fetch_failed")
            return 0 if holiday else 1
        write_state("partial" if len(rows) < len(ETFS) else "ok")
        return 0

    for r in triggered:
        action, conf = infer_conclusion(
            r, r["member_hits"], share_delta_yi(r, r.get("prev")))
        r["conclusion"] = "%s｜信号强度：%s" % (action, conf)

    # 按信号强度排序：尾盘占比超 P90 的倍数、申赎比例超 P90 的倍数、
    # 全天放量倍数，三者取最大。最异常的排最前，避免弱信号淹没强信号。
    def strength(r):
        s = 0.0
        if r.get("p90"):
            s = max(s, r["ratio"] / r["p90"])
        if r.get("flow_p90") and r.get("flow_pct") is not None:
            s = max(s, abs(r["flow_pct"]) / r["flow_p90"])
        if r.get("full_mult"):
            s = max(s, r["full_mult"] / FULLDAY_MULT)
        return s

    triggered.sort(key=strength, reverse=True)

    alerts = [build_line(r, r.get("prev"), r["conclusion"]) for r in triggered]
    md_alerts = [build_md_line(r, r.get("prev"), r["conclusion"]) for r in triggered]

    text = "【ETF尾盘放量预警】%s\n%s" % (today, "\n".join(alerts))
    print(text)
    dry = os.environ.get("ETF_DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    if dry:
        return 0

    pushed = push_feishu(text, "\n\n".join(md_alerts),
                         "ETF尾盘放量预警 %s" % today)
    if not pushed:
        write_state("push_failed", len(triggered), False)
        return 1

    write_state("partial" if len(rows) < len(ETFS) else "ok",
                len(triggered), True)
    if mode == "fallback":
        commit_local_marker({
            "date": today, "pushed": True, "alerts": len(triggered),
            "ts": cn_now().isoformat()})
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["cloud", "fallback", "local"],
                        default="local")
    parser.add_argument("--date", default=None,
                        help="指定统计日期 YYYY-MM-DD，用于测试历史数据")
    args = parser.parse_args()
    sys.exit(main(args.mode, args.date))
