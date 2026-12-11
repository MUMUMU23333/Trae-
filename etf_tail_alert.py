# -*- coding: utf-8 -*-
"""ETF 尾盘30分钟放量预警（收盘后运行）

规则（组级四路并联，至少 GROUP_CHANNEL_NEED=2 路同时成立才触发）：
  1) 尾盘突袭：尾盘占比 = 14:30-15:00 成交量 / 当日全天成交量 > 滚动 P90
  2) 全天放量：当日全天量 >= 自身中位量 * FULLDAY_MULT，且尾盘占比
     >= 自身中位 * FULLDAY_TAIL_FLOOR（容忍 15% 的回落）
     （捕捉「全天均匀建仓」——国家队最典型的手法。旧版要求 ratio > 中位，
       与「均匀建仓」语义互斥：量放大时尾盘占比必然回落，反而被自己的分母
       挤出去。2026-12-10 科创50 组 2.52 倍量、尾盘占中位 93% 就这样漏掉）
  3) 一级申赎：|组级份额变动比例| >= 组级 180 日 P90 * FLOW_TRIGGER_MULT
     （按「变动比例」而非绝对金额，510230 的 6 亿与 510300 的 2400 亿同一把尺；
      旧版用绝对金额 + 溢价门槛，既不公平又会在折价时整段丢失信号）
  4) 最后5分钟占比 > 滚动 P90_5（原口径保留）

**为什么要 2 路共振（188 个交易日回放实测）：**
  「任一路成立即触发」→ 125/188 = 66.5%，总 283 条、单日峰 7 条。四路的 P90
  定义各自就是「10% 的日子越线」，取并集后几乎天天有组越线，读者会直接忽略推送。
  改成「至少 2 路」→ 46/188 = 24.5%，总 87 条、单日峰 6 条，且 4 个强样本全中、
  2 个弱样本全挡。要求 3 路则降到 6.9%，会漏掉 12-04 沪深300 那种
  「尾盘 62.5% + 末5分钟 10.80%」的双路强信号（全天量 3.98 倍差一点没过 4.0）。
  更进一步的「广度补位 / 单成员组抬高门槛」尚未接入，常量见下方 NOT_WIRED 段。
第五路·单只提级（解决组级聚合的稀释问题）：
  组级击败信号的方式有两种：把方向相反的量加在一起，以及按规模摊薄。
  尾盘/全天两条通路按成交量加权，同向的量只会累积，不会互相抵消，无需提级；
  申赎不同——588000 的 -1.20% 与 588080 的 +7.53% 按份额加权后成为 +1.96%，
  方向相反的申购赎回直接对冲掉了。
  2026-12-10 的 588080 净申购 +7.53%（自身 P90 仅 2.30%，即 3.27 倍、
  金额约 63 亿元）就这样被静默吞掉。
  现在：组级未触发、但组内某只同时满足
    申赎：显著性 |flow_pct| / flow_p90 >= PROMOTE_FLOW_SIG (3.0)
          且金额 |份额变动| × 价格 >= PROMOTE_FLOW_YI (50 亿)
    量能：尾盘占比或末5分钟占比 >= 自身 P90 * MEMBER_VOL_SIG (1.5)，
          且自身成交金额 >= PROMOTE_VOL_YI (80 亿)
  时，把它单独作为一行上报（标「单只申购 N×P90」/「单只尾盘占比异动」）。
  显著性维度缺一不可：P90 本身就意味着 10% 的日子会越线，多通路取并集后
  实测 40 个交易日里 39 天都有标的越线；只看金额则退回不公平的绝对门槛。
  量能提级另需金额门：510230 在 2026-12-10 末5分钟 1.64% 对 P90 1.08% 够格，
  但全天成交仅 0.1 亿元，属于「占比好看、体量可忽略」，不该推送。
   **未实现**：同组一天多只各自达到提级门槛时，目前是**每只单独一行**，
   并不会合并。实测 2026-11-16 沪深300 组一次占 3 行（510300/510330/159919
   各一行），读者要连读三条才知道是同一件事。真要合并需改提级行的结构与渲染
   （promoted_from 现在只承载「来自哪个组」），属结构性改动，本次未动。
   若只想要「每组只留最强一只」，回放实测 87 → 72 条、推送天数不变（46/188）。
  组级已触发时不重复提级——正文的 member_line() 会点名。
  单成员组不做提级：组就是那只 ETF，提级只会和组行自我重复。
  （代码里**没有**单独的 solo 通路，单成员组与多成员组共用同一套四路共振判定；
    「单成员组抬高门槛」的 SOLO_SIG / SOLO_YI 仍属未接入，见 NOT_WIRED 段。）

日志说明：按 (date, code) 整表去重后重写，同一天重复运行不会产生第二份记录。
          旧版无条件 append，2026-12-09 被写了两遍（26 行）无法核对。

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
FLOW_TRIGGER_MULT = 1.0  # 申赎比例 >= 自身 180 日 P90 * 此倍数，即视为「该通路成立」
# 【已接入】组级触发所需的共振通路条数（见 build_group_rows 的 triggered 段）
GROUP_CHANNEL_NEED = 2

# ---------------------------------------------------------------------------
# NOT_WIRED：下面这组常量是「广度补位 / 单成员组抬高门槛」的参数，回放已验证
# 能进一步压频率，但对应判定逻辑**尚未写进 build_group_rows()**，目前没有
# 任何代码读取它们。
#
# 为什么单独圈出来：这些常量留着「看起来配置齐全」，实际改了完全不生效，
# 极易让人以为调参就等于改行为（此前正因如此，改完常量跑回放发现输出
# 一模一样）。接入时请一次性改写 build_group_rows()，并把本段注释同步删掉。
# ---------------------------------------------------------------------------
TAIL_MULT = 1.5  # 【未接入】尾盘占比 >= 自身 P90 * 1.5
M5_MULT = 1.0  # 【未接入】末5分钟占比 >= 自身 P90_5 * 1.0
FLOW_MULT = 1.5  # 【未接入】组级申赎 >= 组级 P90 * 1.5
FLOW_AMT_YI_NOT_WIRED = 50.0  # 【未接入】组级申赎金额下限（亿元）
# 广度补位：组级通路不够数时，看「组内有多少只成员各自异动」。
# 金额门是必须的：510330/159919 平时成交才几亿，越过 1.5×P90 只要十几亿，
# 没有金额门时沪深300 一家独占 20 个推送日（几亿元的日常波动被当成板块异动）。
BREADTH_MIN_YI = 20.0  # 【未接入】参与广度计数的成员，自身当天成交金额下限（亿元）
BREADTH_VOL_SIG = 1.5  # 【未接入】成员尾盘/末5分钟占比 >= 自身 P90 * 1.5 计入广度
BREADTH_FLOW_SIG = 3.0  # 【未接入】成员申赎 >= 自身 P90 * 3.0 计入广度
# 单成员组（上证50/中证500/创业板）：没有广度可用，只能整体抬高门槛。
SOLO_SIG = 3.0  # 【未接入】最强通路的倍数下限
SOLO_YI = 50.0  # 【未接入】组级申赎金额下限（亿元）
BOOK_HIT_RATIO = 1.5  # 收盘买5/卖5 挂单量比 ≥ 此值视为买盘深度显著占优
FULLDAY_MULT = 4.0  # 全天成交量 >= 自身中位 * 此倍数，视为全天放量
# 全天放量通路里，尾盘占比相对自身中位的最低容忍度。
# 旧版要求 ratio > median（严格大于 1.0），与「全天均匀建仓」的语义互相矛盾：
# 全天量放大 N 倍时，若放量均匀分布，尾盘占比必然回落到中位附近甚至略低，
# 反而被自身的分母挤出去。2026-12-10 科创50 组 full_mult=2.52 过线、
# ratio 10.46 对中位 11.21（93%）只差 0.75 个点就被漏掉，即此因。
# 0.85 的含义：尾盘至少还有中位水平的 85%，才算「没有缺席」；
# 明显偏盘中（如 159915 的 6.50 对中位 10.77，仅 60%）仍不算尾盘行为。
FULLDAY_TAIL_FLOOR = 0.85
# 单只申赎提级：组内按份额加权求和，方向相反的申赎会互相抵消。
# 2026-12-10 的 588080 净申购 +7.53%（自身 P90 仅 2.30%，金额 63.0 亿），
# 并入科创50 组后被 588000 的 -1.20% 摊成 +1.96%，组级未触发。
# 尾盘/全天两条通路按成交量加权，不存在抵消，故不做提级。
#
# 判定同时要求「显著性」与「金额」两个维度，缺一不可：
#   - 只看显著性：P90 的定义就是 10% 的日子会超过，14 只标的 × 多条通路
#     取并集后，实测 40 个交易日里 39 天都有标的越线，等于天天推送。
#     （曾用「取最强通路倍数」的方案，阈值提到 2.5× 仍 39/40 天触发，已废弃。）
#   - 只看金额：等于退回绝对金额门槛，小规模标的永远没资格。
# 3.0 与 50 亿的组合经 187 个交易日（2026-03-10~2026-12-10）回测：
# 全口径（组级+广度+solo+提级）合计 48 条、35 个推送日（18.7%）、单日最多 3 条，
# 且 12-10 的 588080 入选、510230（1.37% 但金额仅 0.11 亿）被正确挡掉。
#
# 注意：上面这组 48 条 / 18.7% 是「组级共振 + 广度 + solo + 提级」全套逻辑
# 同时生效时的结果，而这套共振/广度/solo 目前**并未接入** build_group_rows()。
# 也就是说，本文件当前的真实频率是 125/188 = 66.5%（组级任一路即触发 + 提级），
# 提级这一路单独带来的增量很小（283 条里只有 4 条来自提级）。
PROMOTE_FLOW_SIG = 3.0
PROMOTE_FLOW_YI = 50.0
# 成员级「量能」提级：组级未触发时，组内单只的尾盘/末5分钟占比
# 若达到自身 P90 的此倍数，单独上报（与申赎提级并列的第五路之二）。
#
# 为什么必须留倍数余量、不能「过 P90 就报」：
# P90 的定义本身就是「10% 的交易日会越线」。14 只标的、每条通路取并集，
# 期望值约 1.4 只/天——不加余量等于天天都有「信号」，与噪音无异。
# 1.5 的含义：不只越线，还要明显越线（超 P90 五成以上）。
#
# 比值之外还要「分量」证明，二者满足其一即可：
#   a) 全天量 >= 自身中位 * PROMOTE_VOL_FULL_MULT —— 说明不是孤立的尾盘脉冲，
#      而是当天整体就在放量（510330 于 2026-11-24 全天 8.28 倍、成交 25.5 亿，
#      远不到 80 亿的绝对门槛，但它显然该报，因此必须有这条相对路径）；
#   b) 当日申赎金额 >= PROMOTE_VOL_YI。
# 缺了这层，510230 在 2026-12-10 末5分钟 1.52×P90 但全天只成交 0.1 亿元
# 也会占用推送名额——占比是相对量，金额才代表这件事的分量。
MEMBER_VOL_SIG = 1.5
PROMOTE_VOL_YI = 80.0
PROMOTE_VOL_FULL_MULT = 2.0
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
    # p90_5 在这里**不**参与重算：本函数的 days 是 30 分钟线，算不出末5分钟占比。
    # 它作为透传参数原样带出（由调用方用 5 分钟线另行标定），旧版直接写
    # fallback[2] 是对的，但没有注释说明，读者会以为这里是遗漏。
    return (statistics.median(ratios), percentile(ratios, 0.9),
            fallback[2], len(ratios))


def _promote_flow(flow_pct, flow_p90, flow_amt_yi):
    """单只申赎是否够格单独提级：显著性达标 *且* 金额够大。

    返回 (是否提级, 显著倍数)。两者都保留，正文里要显示倍数。
    """
    if flow_pct is None or not flow_p90:
        return False, None
    sig = abs(flow_pct) / flow_p90
    amt = flow_amt_yi or 0.0
    return (sig >= PROMOTE_FLOW_SIG and amt >= PROMOTE_FLOW_YI), sig


def _promote_vol(ratio, p90, ratio5, p90_5, full_mult=None, amt_yi=None):
    """单只「量能」是否够格单独提级：尾盘占比或末5分钟占比明显越过自身 P90。

    与 _promote_flow 并列，解决同一类问题：组级按成交量加权，
    单只的异常会被同组其它成员摊平（510230 在 2026-12-10 即是如此）。

    只看「比值」不看绝对占比：各标的自身基线差异极大（金融ETF 中位 8.7%、
    上证50 中位 16.3%），用绝对数会让高基线标的永远报、低基线永远不报。

    但比值之外还要「分量」证明，二选一：
      - 当天全天量 >= 自身中位 * PROMOTE_VOL_FULL_MULT，说明这不是孤立的
        尾盘脉冲，而是当天整体就在放量（510330 在 2026-11-24 即 8.28 倍，
        当天成交 25.5 亿元，远不到 80 亿的绝对门槛，但它显然该报）；
      - 或者当天申赎金额 >= PROMOTE_VOL_YI，说明背后有真实的资金搬运。
    缺了这层，510230 那种「末5分钟 1.52×P90、全天只成交 0.1 亿元」的标的
    会反复占用推送名额——占比是相对量，金额才代表这件事的分量。

    返回 (是否提级, 通路标签, 最强倍数)。倍数取两条通路里较大的那个，
    正文要显示，排序也用它。
    """
    cands = []
    if ratio is not None and p90:
        cands.append(("尾盘占比", ratio / p90, ratio, p90))
    if ratio5 is not None and p90_5:
        cands.append(("末5分钟", ratio5 / p90_5, ratio5, p90_5))
    if not cands:
        return False, None, None
    label, sig, val, base = max(cands, key=lambda c: c[1])
    if sig < MEMBER_VOL_SIG:
        return False, None, sig
    heavy = ((full_mult or 0.0) >= PROMOTE_VOL_FULL_MULT
             or (amt_yi or 0.0) >= PROMOTE_VOL_YI)
    if not heavy:
        return False, label, sig
    return True, label, sig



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
    # 中位成交量必须和 rolling_calib 用同一个窗口（近 ROLL_DAYS 个交易日）。
    # 旧版遍历 days 里所有历史日，而 days 来自 1500 根 30 分钟线（约 187 天），
    # 比标定窗口多出 7 天；窗口口径不一致会让 full_mult 的分母与 P90 的分母
    # 不是同一批样本，边界上出现「尾盘越线、全天放量却不达标」的漂移。
    past_totals = []
    for d in sorted(d for d in days if d < today)[-ROLL_DAYS:]:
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
    # 全天放量：量能倍数够大，且尾盘没有明显缺席（>= 中位 * FULLDAY_TAIL_FLOOR）
    hit_full = full_mult >= FULLDAY_MULT and ratio >= median * FULLDAY_TAIL_FLOOR
    # 一级申赎：按「份额变动 / 自身规模」判定，彻底摆脱绝对金额与规模差异
    flow_hit = (flow_pct is not None
                and abs(flow_pct) >= flow_p90 * FLOW_TRIGGER_MULT)
    # 提级判定：申赎显著性与金额都达标时，不依赖组级聚合也能成立。
    # 金额字段要到 apply_flow_trigger() 才补齐，故此处先置 False。
    promote = False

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
        # 供「本轮累计」使用：提级行由单只行直接派生，若此处不给，
        # cumulative_text() 会因为 base_shares 缺失而整句消失。
        "base_shares": BASE_SHARES.get(code, 0),
        "promote": promote,
        "triggered": hit30 or hit5 or hit_full or flow_hit,
    }
    return row, "ok"


def apply_flow_trigger(rows, prev_map):
    """补「金额」字段，并据此判定单只是否提级（申赎 + 量能两类）。

    金额 = 份额变动 * 收盘价，只用于展示与提级的金额维度，不参与组级判定。
    提级有两条判据，任一成立即算：
      - 申赎：显著性 >= PROMOTE_FLOW_SIG 且 金额 >= PROMOTE_FLOW_YI
      - 量能：尾盘占比或末5分钟占比 >= 自身 P90 * MEMBER_VOL_SIG，
              且（全天量 >= 中位 * PROMOTE_VOL_FULL_MULT 或 金额 >= PROMOTE_VOL_YI）
    """
    for r in rows:
        r["flow_amt_yi"] = None
        if r.get("shares") is not None and r.get("price") is not None:
            pct = r.get("flow_pct")
            if pct is not None:
                prev = r["shares"] / (1 + pct / 100.0) if pct > -100 else None
                if prev:
                    r["flow_delta_yi"] = (r["shares"] - prev) / 1e8
                    r["flow_amt_yi"] = abs(r["shares"] - prev) / 1e8 * r["price"]
        flow_ok, sig = _promote_flow(r.get("flow_pct"), r.get("flow_p90"),
                                     r.get("flow_amt_yi"))
        vol_ok, vol_label, vol_sig = _promote_vol(
            r.get("ratio"), r.get("p90"), r.get("ratio5"), r.get("p90_5"),
            full_mult=r.get("full_mult"), amt_yi=r.get("flow_amt_yi"))
        r["promote_flow"] = flow_ok
        r["promote_sig"] = sig
        r["promote_vol"] = vol_ok
        r["promote_vol_label"] = vol_label
        r["promote_vol_sig"] = vol_sig
        # promote = 任一成立；同时保留两个分量，正文要分别说明提级理由
        r["promote"] = bool(flow_ok or vol_ok)
        # 排序用的最强倍数：两类提级各有量纲，取其中更能说明异常程度的那个
        r["promote_strength"] = max([x for x in (sig if flow_ok else None,
                                                 vol_sig if vol_ok else None)
                                     if x is not None] or [0.0])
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

    # 方向判定统一走这两个布尔量。旧版盘口那段用 "买"/"卖"（能匹配
    # 「买盘占优」「承接迹象」），份额那段却用更长的 "买入"/"卖出"——
    # 「尾盘承接迹象」和「尾盘打压迹象」两句里都不含这两个词，于是
    # 这两支的份额变化永远不计分，与盘口那段的判定口径自相矛盾。
    dir_buy = "买" in action
    dir_sell = "卖" in action

    score = 0
    if row.get("hit_full"):
        score += 1
    # median 在样本不足时会缺失，直接乘会抛 TypeError 把整轮跑挂掉。
    med = row.get("median")
    ratio = row.get("ratio")
    if med and ratio is not None:
        if ratio >= med * 2:
            score += 1
        if ratio >= med * 3:
            score += 1
    if row.get("hit5"):
        score += 1
    # 申赎通路此前一分不计：只在 delta（与尾盘方向是否一致）里间接体现，
    # 于是「尾盘方向不明 + 单日申赎 3×P90」这类纯申赎事件恒为「低」。
    # 188 天回放里 16 条 flow_hit 行被判「低」，含 2026-12-10 的 588080
    #（+7.53%、3.27×P90、约 63 亿元）——金额是当日最大的一笔，标签却是「低」。
    flow_pct = row.get("flow_pct")
    flow_p90 = row.get("flow_p90")
    if row.get("flow_hit"):
        score += 1
        if flow_p90 and flow_pct is not None and abs(flow_pct) >= flow_p90 * PROMOTE_FLOW_SIG:
            score += 1
    if group_count >= 2:
        score += 1
    book = row.get("book") or {}
    book_ratio = book.get("ratio")
    if book_ratio is not None:
        # 收盘盘口买5/卖5 深度与尾盘方向一致时加权，反向时扣分
        if dir_buy and book_ratio >= BOOK_HIT_RATIO:
            score += 1
        elif dir_sell and book_ratio <= 1.0 / BOOK_HIT_RATIO:
            score += 1
        elif dir_buy and book_ratio <= 1.0 / BOOK_HIT_RATIO:
            score -= 1
        elif dir_sell and book_ratio >= BOOK_HIT_RATIO:
            score -= 1
    if delta is not None:
        if dir_buy and delta > 0:
            score += 1
        elif dir_sell and delta < 0:
            score += 1
        elif dir_buy and delta < 0:
            score -= 1
        elif dir_sell and delta > 0:
            score -= 1

    conf = "高" if score >= 3 else ("中" if score >= 1 else "低")
    if "方向不明" in action or "方向未知" in action:
        # 尾盘价格几乎没动时，方向无法从价格读出——这是「换手」而非「方向」，
        # 所以不能仅凭价格方向就标「高」。但也不能一刀切压成「低」：
        # 2026-11-16 的 588080（申赎 +6.80%，3.48×P90）和 07-13 的 512100
        # （+35.40%，3.24×P90）都被这条旧规则压成了「低」，而当日它们恰恰是
        # 只有申赎一条通路有事——价格不动才是那天的特征，不是信号弱。
        # 现在：方向不明时封顶「中」；申赎通路显著（>= PROMOTE_FLOW_SIG 倍）时
        # 不封顶，由打分本身决定。
        flow_sig = (row.get("flow_hit")
                    and flow_p90 and flow_pct is not None
                    and abs(flow_pct) >= flow_p90 * PROMOTE_FLOW_SIG)
        if not flow_sig and conf == "高":
            conf = "中"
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
    """申赎对应的金额（亿元），仅作辅助，不参与判定。

    不足 0.5 亿不显示：小额标的算出「约0亿」比不写更误导。
    """
    amt = row.get("flow_amt_yi")
    if amt is None or amt < 0.5:
        return ""
    return "约%.0f亿" % amt


def share_text(row, prev):
    """单日份额确认：一行说清「总份额、变动比例、折溢价」。

    金额已在 chips 里跟申赎标签一起给出，这里不重复，避免同一行出现两次「约46亿」。

    份额数据可能滞后：东财官方日度份额在收盘后约 15:10 尚未发布当日记录，
    share_at() 会回退到最近一条可用记录，此时 flow_pct 实际是**前一日**的变化。
    旧版直接把 T-1 的份额写成「当日份额」，读者会以为申购就发生在今天
    （2026-12-10 的 588080 即如此：+7.53% 是 12-09 的申购）。
    这里在日期不符时明确标出数据日，比例本身仍照实给出。
    """
    if not row.get("shares"):
        return "份额：数据获取失败"
    total_yi = row["shares"] / 1e8
    pct = row.get("flow_pct")
    # 份额记录日与行情日不一致时标注出来，避免把 T-1 的变化读成当日。
    sd = row.get("share_date")
    lag_txt = ""
    if sd and row.get("date") and sd != row["date"]:
        lag_txt = "（%s 数据）" % sd[5:]
    if pct is None:
        return "份额：%.1f亿份%s" % (total_yi, lag_txt)
    prem = row.get("premium")
    if prem is None:
        prem_txt = ""
    elif prem >= 0.10:
        prem_txt = "，溢价%.2f%%" % prem
    elif prem <= -0.10:
        prem_txt = "，折价%.2f%%" % abs(prem)
    else:
        prem_txt = "，近平价"
    return "份额：%.1f亿份%s %+.2f%%%s" % (total_yi, lag_txt, pct, prem_txt)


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


def member_line(row, md=True):
    """组内单只异动点名（避免 588080 这类被组级合并淹没）。

    单成员组（上证50/中证500/创业板）不重复输出——组就是那只 ETF，
    再点一次名只是噪音。

    成员异动常与组级方向相反（588080 净申购 +7.53%，组级只有 +1.96%），
    这种分歧本身就是最有价值的信息：说明组内有成员在反向操作。
    所以成员行必须带金额——「+7.53%」看不出是 0.1 亿还是 63 亿。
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
            seg = "申赎%+.2f%%" % (m.get("flow_pct") or 0)
            amt = m.get("flow_amt_yi")
            if amt and amt >= 0.5:
                seg += "（约%.0f亿）" % amt
            bits.append(seg)
        # 提级成员单列：它可能四条组级通路都没过，只靠单只层面的显著性达标，
        # 此时 bits 为空，若不单独标出就整只消失（12-04 的 588080 即如此）。
        # 两种提级分别说明，量能提级要点出是哪条通路够格（尾盘/末5分钟）。
        if m.get("promote") and not bits:
            if m.get("promote_flow"):
                sig = m.get("promote_sig")
                amt = m.get("flow_amt_yi")
                tag = "单只申购"
                if sig:
                    tag += "%.2f×P90" % sig
                if amt and amt >= 0.5:
                    tag += "（约%.0f亿）" % amt
                bits.append(tag)
            elif m.get("promote_vol"):
                sig = m.get("promote_vol_sig")
                label = m.get("promote_vol_label") or "量能"
                bits.append("%s%.2f×P90" % (label, sig) if sig
                            else "单只量能异动")
        if bits:
            items.append("%s %s" % (m["code"], "/".join(bits)))
    return " ・".join(items)


def group_flow_note(row):
    """组级申赎与最强成员的对照：指出组级数字是被谁稀释/抵消的。

    组级申赎按份额加权求和，与组内最强的同向成员往往差很多：
    12-10 科创50 组级只有 +1.96%，而 588080 单只 +7.53%——
    差额被 588000 的 -1.20% 吃掉了（杠杆更大，绝对额其实更可观）。
    只看组级数字会严重低估实际动作，这句话负责把差额归因说清。
    """
    g = row.get("flow_pct")
    if g is None:
        return ""
    # 用全量流向而非 member_triggers：解释「被谁稀释」时，稀释者本身
    # 往往没有命中任何阈值（588000 -1.20% 就从未进入 member_triggers）。
    members = [m for m in (row.get("all_flows")
                           or row.get("member_triggers") or [])
               if m.get("flow_pct") is not None]
    if not members:
        return ""
    same = [m for m in members if (m.get("flow_pct") or 0) * g > 0]
    opp = [m for m in members if (m.get("flow_pct") or 0) * g < 0]
    if not same:
        return ""
    top = max(same, key=lambda m: abs(m["flow_pct"]))
    # 最强成员至少是组级的 2 倍，且组内确有反向成员，才认为存在稀释
    if abs(top["flow_pct"]) < abs(g) * 2 or not opp:
        return ""
    # 若最强成员已在「成员」行里点名，就不再重复它的数值，
    # 只补读者还不知道的那半句——是谁把组级拉低的。
    named = {m["code"] for m in (row.get("member_triggers") or [])}
    if top["code"] in named:
        seg = "组级 %+.2f%% 偏低：被 " % g
    else:
        seg = "组级 %+.2f%% 被稀释：%s 单只 %+.2f%%" % (
            g, top["code"], top["flow_pct"])
        amt = top.get("flow_amt_yi")
        if amt and amt >= 0.5:
            seg += "（约%.0f亿）" % amt
        seg += "，又被 "
    o = max(opp, key=lambda m: abs(m["flow_pct"]))
    seg += "%s 的 %+.2f%% 抵掉" % (o["code"], o["flow_pct"])
    return seg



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


def verdict_text(row, md=True):
    """结论行：一句话定性 + 信号强度。

    旧版把 conclusion 算好、传进 build_*_line()，但两个函数都没有引用它，
    正文里从头到尾看不到「这意味着什么」——这是「信息太简略」的首要成因。
    数字再全，读者仍要自己翻译成买卖含义，等于没给结论。
    """
    con = row.get("conclusion") or ""
    if not con:
        return ""
    action, _, conf = con.partition("｜信号强度：")
    conf = (conf or "").strip()
    # infer_conclusion() 的动作名里带「（交易主体未确认）」这类免责后缀。
    # 放在每条结论里会重复四五次，而它其实只该讲一次（页脚统一声明）。
    # 这里剥掉后缀，保留「承接/打压/换手」这个真正有信息量的判断。
    if "（" in action:
        action = action.split("（", 1)[0]
    if not md:
        return "结论 %s ・强度 %s" % (action, conf or "—")
    if conf == "高":
        badge = (RED % "**高**")
    elif conf == "低":
        badge = (GREEN % "**低**")
    elif conf:
        badge = "**%s**" % conf
    else:
        badge = "—"
    return "**结论**　%s ｜ 强度 %s" % (action, badge)


def reason_text(row, md=True):
    """触发原因的白话解释：说清「哪条线越过阈值、越了多少」。

    旧版只有 `全天放量 3.2×`、`末5分钟 1.64%（P90 1.1%）` 这类裸标签，
    读者无法判断这个数字算不算异常，必须自己去比 P90。
    这里把基准与倍数一并写出，并把「提级」这个内部概念翻译成含义。

    注意去重：hit5 与 promote_vol 可能指向同一条「末5分钟」通路
    （510230 即是），两段都写会让同一组数字重复出现两次。
    已由组级四路写过的通路，提级段不再重复，只补「单只够格」这个信息。
    """
    bits = []
    seg5 = seg30 = None
    if row.get("hit_full"):
        bits.append("全天成交为近180日中位 %.1f×" % row["full_mult"])
    if row.get("hit30"):
        p90 = row.get("p90") or 0
        mult = (row["ratio"] / p90) if p90 else None
        seg = "尾盘30分钟占全天 %.1f%%" % row["ratio"]
        if p90:
            seg += "（P90 %.1f%%）" % p90
        if mult:
            seg += "，%.2f×" % mult
        seg30 = seg
        bits.append(seg)
    if row.get("hit5"):
        p90_5 = row.get("p90_5") or 0
        mult = (row["ratio5"] / p90_5) if p90_5 else None
        seg = "末5分钟占全天 %.2f%%" % row["ratio5"]
        if p90_5:
            seg += "（P90 %.1f%%）" % p90_5
        if mult:
            seg += "，%.2f×" % mult
        seg5 = seg
        bits.append(seg)
    if row.get("flow_hit"):
        # 申赎越线时也必须给出理由。漏掉这一支时 triggered 为真、
        # bits 却为空，整行「触发」会消失（2026-11-03 上证50 即如此），
        # 读者只看到一串量价数字，完全不知道为什么会收到这条。
        #
        # 标签要分「组级」与「单只」：提级行上的 flow_hit 是**成员自己**的命中，
        # 不是组级聚合值。旧版一律写「组级申赎」，于是 12-10 的 588080 一行里
        # 出现「组级申赎 +7.53% ｜ 单只申赎 7.53%」——同一个数字贴了两个标签，
        # 读者会以为是两件事在同时发生。
        #
        # 份额必然滞后于行情：东财官方份额在收盘后十几分钟内还没发布，
        # share_at() 会回退到最近一个不早于今天的记录，实盘里 79% 的交易日
        # 拿到的都是 T-1 数据（2026-12-10 那笔 63 亿申购其实发生在 12-09）。
        # 不标注的话，读者会把昨天的申赎当成今天的尾盘行为，进而相信
        # 「尾盘放量 + 申购」是同一笔资金——而它根本不是同一天的事。
        lag = bool(row.get("share_date") and row.get("date")
                   and row["share_date"] != row["date"])
        seg = "%s申赎%s %+.2f%%" % (
            "单只" if row.get("promoted_from") else "组级",
            ("（%s 数据，非当日）" % row["share_date"][5:]) if lag else "",
            row.get("flow_pct") or 0)
        if row.get("flow_p90"):
            seg += "（P90 %.2f%%" % row["flow_p90"]
            if row.get("flow_pct") and row["flow_p90"]:
                seg += "，%.2f×" % (abs(row["flow_pct"]) / row["flow_p90"])
            seg += "）"
        amt = row.get("flow_amt_yi")
        if amt and amt >= 0.5:
            seg += "，约 %.0f 亿元" % amt
        bits.append(seg)
    if row.get("promoted_from") or row.get("solo_promote"):
        # 提级行：组级没触发，是单只自己够格。必须把这个前提讲明，
        # 否则读者会以为整组/整个板块都在异动。
        #
        # 单成员组（solo_promote）走这里但不带 promoted_from：它就是组行本身，
        # 提级依据需要照常写出，否则读者只看到一个没解释的「组级申赎」数字。
        #
        # 申赎通路已在上面按「单只申赎」写过（flow_hit 对提级行就是成员命中），
        # 这里不再重复一遍同样的数字，只补「够格提级」这个额外信息：
        # 命中 P90 只是越线，达到提级门槛（显著性 × 金额）才是真的够分量。
        pf = row.get("promote_flow")
        already_flow = bool(row.get("flow_hit"))
        if pf and already_flow:
            # 数字上面已经写过，这里只补一句「够分量」，避免同一串数字出现两次。
            amt = row.get("flow_amt_yi")
            if row.get("solo_promote"):
                # 单成员组：这一只就是整组，没有「组级/单只」两层之分。
                # 写「已足够单只提级」会让人以为还有别的成员被摊薄了。
                note = "本组仅一只成分，直接判定"
            else:
                note = "已足够单只提级"
            if amt and amt >= 0.5:
                note += "（约 %.0f 亿元，门槛 %.0f 亿）" % (amt, PROMOTE_FLOW_YI)
            bits.append(note)
        elif pf:
            seg = "单只申赎 %.2f%%" % (row.get("flow_pct") or 0)
            if row.get("flow_p90"):
                seg += "（自身 P90 %.2f%%" % row["flow_p90"]
                if row.get("promote_sig"):
                    seg += "，%.1f×" % row["promote_sig"]
                seg += "）"
            amt = row.get("flow_amt_yi")
            if amt and amt >= 0.5:
                seg += "，约 %.0f 亿元" % amt
            bits.append(seg)
        if row.get("promote_vol"):
            label = row.get("promote_vol_label") or "量能"
            sig = row.get("promote_vol_sig")
            # 同一通路已在上面写全了数值，此处不再重复一句「同样越线」——
            # context_text() 已经交代了「组级没达标、是单只的事」。
            already = (label == "末5分钟" and seg5) or (
                label == "尾盘占比" and seg30)
            if not already:
                if row.get("promote_flow"):
                    bits.append("%s亦达 %.2f×P90" % (label, sig) if sig
                                else label + "亦越线")
                else:
                    seg = "单只%s异动" % label
                    if sig:
                        seg += "，%.2f×P90" % sig
                    bits.append(seg)
    if not bits:
        return ""
    if not md:
        return "触发 " + " ｜ ".join(bits)
    return "**触发**　" + " ｜ ".join(bits)


def context_text(row, md=True):
    """组级/成员参照：说明「这是一只的事，还是整个板块的事」。

    提级行由构造方式决定必然存在这个疑问——它之所以单独出现，
    恰恰因为同组其它成员没跟上。不给对照，读者无法判断影响面。
    """
    bits = []
    if row.get("promoted_from"):
        gr = row.get("group_ratio")
        gp = row.get("group_p90")
        if gr is not None:
            seg = "同属「%s」，组级尾盘占比 %.1f%%" % (row["promoted_from"], gr)
            if gp:
                seg += "（P90 %.1f%%）" % gp
            seg += "，未越线 —— 是单只异动，不是板块整体"
            bits.append(seg)
        gflow = row.get("group_flow_pct")
        if gflow is not None and row.get("promote_flow"):
            bits.append("组级申赎 %+.2f%%（同组方向相抵）" % gflow)
    ml = member_line(row, md=md)
    if ml:
        bits.append(("成员 " + ml) if not md else ("**成员**　" + ml))
    # 组内一进一出时，组级数字会显得「什么都没发生」，这是最容易误读的情形。
    # 放在成员行之后，读者先看到具体谁在动，再看这句总结。
    gf = group_flow_note(row)
    if gf:
        bits.append(gf)
    if not bits:
        return ""
    return "\n".join(bits)


def build_line(row, prev, conclusion):
    """纯文本版（飞书降级 / 控制台输出）。

    每条分四段：标题 / 触发原因 / 量价与份额 / 结论与上下文。
    旧版把 conclusion 算好却丢弃、cumulative_text 定义了从不调用，
    正文只剩裸数字，读者得自己推含义——这是「太简略」的根因。
    """
    row = dict(row)
    row["conclusion"] = conclusion
    parts = [head_text(row, md=False)]
    rs = reason_text(row, md=False)
    if rs:
        parts.append("  " + rs)
    metrics = []
    if row["day_chg"] is not None:
        metrics.append("当日 %+.2f%%" % row["day_chg"])
    if row["tail_chg"] is not None:
        metrics.append("尾盘半小时 %+.2f%%" % row["tail_chg"])
    bt = book_text(row)
    if bt:
        metrics.append(bt)
    if metrics:
        parts.append("  " + " ・".join(metrics))
    st = share_text(row, prev)
    cum = cumulative_text(row)
    parts.append("  " + (st + "，" + cum if cum else st))
    vd = verdict_text(row, md=False)
    if vd:
        parts.append("  " + vd)
    ct = context_text(row, md=False)
    if ct:
        for ln in ct.split("\n"):
            parts.append("  " + ln)
    if row.get("missing"):
        parts.append("  缺数据 %s" % "/".join(row["missing"]))
    return "\n".join(parts)


def build_md_line(row, prev, conclusion):
    """飞书卡片版：结论前置，再给触发依据，最后是量价与份额。"""
    row = dict(row)
    row["conclusion"] = conclusion
    parts = [head_text(row, md=True)]
    vd = verdict_text(row, md=True)
    if vd:
        parts.append(vd)
    rs = reason_text(row, md=True)
    if rs:
        parts.append(rs)
    metrics = []
    if row["day_chg"] is not None:
        metrics.append("当日 %+.2f%%" % row["day_chg"])
    if row["tail_chg"] is not None:
        metrics.append("尾盘半小时 %+.2f%%" % row["tail_chg"])
    book = row.get("book")
    if book and book.get("ratio") is not None:
        br = book["ratio"]
        tag = "买盘占优" if book.get("hit") else (
            "卖盘占优" if br <= 1.0 / BOOK_HIT_RATIO else "中性")
        metrics.append("盘口 %.2f %s" % (br, tag))
    fp = fmt_flow(row, md=True, force=True)
    if fp:
        money = flow_money_text(row)
        metrics.append(fp + ("" if not money else "（%s）" % money))
    if metrics:
        parts.append(" ・".join(metrics))
    st = share_text(row, prev)
    cum = cumulative_text(row)
    parts.append(st + (" ・" + cum if cum else ""))
    ct = context_text(row, md=True)
    if ct:
        for ln in ct.split("\n"):
            parts.append(ln)
    if row.get("missing"):
        parts.append("缺数据 " + "/".join(row["missing"]))
    return "\n".join(parts)


def append_log(rows, prev_map):
    """按「日期 + 代码」幂等写入：同一天重复运行不会追加第二遍。

    旧版无条件 append，2026-12-09 因手动重跑 + 自动运行写了两遍（26 行），
    事后核对时无法判断哪份是真的。现在先整表读入、按 (date, code) 去重、
    再整表写回，天然幂等。
    """
    fields = ["date", "code", "name", "tail_ratio", "median",
              "p90", "day_chg", "tail_chg", "triggered",
              "shares_yi", "share_chg_yi", "share_chg_pct",
              "full_mult", "flow_amt_yi", "flow_hit", "promote"]
    existing = []
    if os.path.exists(LOG_FILE):
        try:
            with open(LOG_FILE, "r", newline="", encoding="utf-8-sig") as f:
                existing = list(csv.DictReader(f))
        except Exception:
            existing = []

    fresh = {}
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
        fresh[(r["date"], r["code"])] = {
            "date": r["date"], "code": r["code"], "name": r["name"],
            "tail_ratio": "%.2f" % r["ratio"],
            "median": r["median"], "p90": r["p90"],
            "day_chg": "" if r["day_chg"] is None else "%.2f" % r["day_chg"],
            "tail_chg": "" if r["tail_chg"] is None else "%.2f" % r["tail_chg"],
            "triggered": int(r["triggered"]), "shares_yi": shares_yi,
            "share_chg_yi": chg_yi, "share_chg_pct": pct,
            "full_mult": "%.2f" % r.get("full_mult", 0.0),
            "flow_amt_yi": ("" if r.get("flow_amt_yi") is None
                            else "%.1f" % r["flow_amt_yi"]),
            "flow_hit": int(bool(r.get("flow_hit"))),
            "promote": int(bool(r.get("promote"))),
        }

    # 保留所有其它日期的历史行，只替换本次涉及的那几天。
    # 顺带把历史遗留的重复行清掉（旧版 append 造成的，如 12-09 写了两遍）：
    # 同一个 (date, code) 只保留最后一条，重复行一律丢弃。
    seen = {}
    for e in existing:
        key = (e.get("date"), e.get("code"))
        if key in fresh:
            continue
        seen[key] = e
    touched = {d for d, _ in fresh}
    merged = list(seen.values()) + [fresh[k] for k in sorted(fresh)]
    merged.sort(key=lambda e: (e.get("date") or "", e.get("code") or ""))

    with open(LOG_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(merged)
    if touched:
        print("[log] 写入 %d 行（%s）" % (len(fresh), ",".join(sorted(touched))),
              file=sys.stderr)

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


def safe_print(text):
    """按 UTF-8 打印，避开 Windows 控制台 GBK 编码报错。

    正文里有「・」（U+30FB）等字符，GBK 无法表示，直接 print 会抛
    UnicodeEncodeError 并让整次运行以异常收场。云端是 UTF-8 不受影响，
    但本机手动跑 --mode local 时必崩，所以统一走这里。
    """
    try:
        print(text)
    except UnicodeEncodeError:
        buf = getattr(sys.stdout, "buffer", None)
        if buf is not None:
            buf.write((text + "\n").encode("utf-8", "replace"))
            buf.flush()
        else:
            print(text.encode("utf-8", "replace").decode("utf-8", "replace"))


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
            # 组级已触发时，成员级命中只作为正文里的「点名」，不单独成行；
            # 组级未触发时，promote 成立的成员会被提级成独立一行（见下方）。
            # 这里的条件只需覆盖「值得在正文里提一句」的成员。
            if not (m["hit30"] or m["hit5"] or m.get("hit_full")
                    or m.get("flow_hit") or m.get("promote")):
                continue
            member_triggers.append({
                "code": m["code"],
                "name": m.get("name"),
                "ratio": m["ratio"],
                "p90": m["p90"],
                "ratio5": m["ratio5"],
                "p90_5": m["p90_5"],
                "hit30": m["hit30"],
                "hit5": m["hit5"],
                "hit_full": bool(m.get("hit_full")),
                "flow_hit": bool(m.get("flow_hit")),
                "promote": bool(m.get("promote")),
                "promote_flow": bool(m.get("promote_flow")),
                "promote_vol": bool(m.get("promote_vol")),
                "promote_vol_label": m.get("promote_vol_label"),
                "promote_vol_sig": m.get("promote_vol_sig"),
                "promote_sig": m.get("promote_sig"),
                "promote_strength": m.get("promote_strength"),
                "full_mult": m.get("full_mult") or 0.0,
                "flow_pct": m.get("flow_pct"),
                "flow_amt_yi": m.get("flow_amt_yi"),
            })

        # 组内全量流向（不论是否命中阈值）。
        # member_triggers 只收命中项，而「组级被稀释」恰恰要靠未命中的
        # 反向成员来解释（12-10 的 588000 -1.20% 即如此），故另存一份。
        all_flows = [{"code": m["code"], "flow_pct": m.get("flow_pct"),
                      "flow_amt_yi": m.get("flow_amt_yi"),
                      "shares": m.get("shares")}
                     for m in members if m.get("flow_pct") is not None]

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

        # 组级也要带上日期与份额数据日：share_text() 靠 row["date"] 与
        # row["share_date"] 判断份额是否滞后一天。组级行此前两个键都没写，
        # 于是组级正文永远不标「（MM-DD 数据）」，而同样的份额错位在提级行上
        # 却会标出来——两条通路的文案口径不一致。
        # 份额取「最新的那个成员数据日」：组内成员同一时刻发布，通常一致；
        # 取最旧会把整组误标成更早的数据。
        member_share_dates = sorted({m["share_date"] for m in members
                                    if m.get("share_date")})
        row = {
            "code": g["name"],
            "name": "（%s）" % "/".join(g["codes"]),
            "members": g["codes"],
            "date": members[0].get("date") if members else None,
            "share_date": member_share_dates[-1] if member_share_dates else None,
            "ratio": ratio,
            "ratio5": ratio5,
            "median": g_median,
            "p90": g_p90,
            "p90_5": g["p90_5"],
            "calib_days": len(gr),
            "hit30": ratio > g_p90,
            "hit5": ratio5 is not None and ratio5 > g["p90_5"],
            "hit_full": (g_full_mult >= FULLDAY_MULT
                         # 与单只口径一致：尾盘至少有中位的 FULLDAY_TAIL_FLOOR 才算
                         # 「没缺席」。旧版此处仍写 ratio > g_median，导致
                         # 12-10 科创50 组 2.52×量、ratio 10.46 对中位 11.21 被判否。
                         and ratio >= g_median * FULLDAY_TAIL_FLOOR),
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
            "all_flows": all_flows,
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
        # 触发判定：组级四路（尾盘/末5分钟/全天/申赎）里至少 GROUP_CHANNEL_NEED 条
        # 同时成立才算触发。
        #
        # 为什么不能「任一路成立」：P90 的定义就是 10% 的交易日越线，四路取并集
        # 后几乎天天有组越线——187 个交易日实测推 125 天（66.5%）、单日峰 7 条，
        # 这种频率下读者会直接忽略推送。
        # 为什么不要求更多路：要求 3 路时降到 6.9%，但会漏掉 12-04 沪深300
        # 那种「尾盘 62.5% + 末5分钟 10.80%」的双路强信号（全天量 3.98 倍差
        # 一点点没过 FULLDAY_MULT=4.0）。
        # 2 路是回放里的拐点：18.1%（34 天/188）、总 50 条、峰 5 条，
        # 且 4 个强样本全中、2 个弱样本全挡。
        row["triggered"] = (
            sum(1 for k in ("hit30", "hit5", "hit_full", "flow_hit")
                if row.get(k)) >= GROUP_CHANNEL_NEED)
        row["prev"] = prev_group
        out.append(row)

        # 组级未触发、但组内有单只足够显著：把它单独提级上报。
        # 组级口径按成交量/份额加权，单只的异常会被同组其它成员摊平，
        # 这是两处独立成因：
        #   1) 申赎方向相反会正负抵消（588000 的 -1.20% 吃掉 588080 的 +7.53%）
        #   2) 量能按成交量加权，大体量成员会把小体量成员的占比拉回中位
        #      （510230 末5分钟 1.64% 对 P90 1.08%，混入大金融组后组级仅 2.41%）
        # 组级已触发时不重复上报——member_line() 会在正文里点名。
        #
        # 单成员组（上证50/中证500/创业板）的处理与多成员组不同：组就是那一只
        # ETF，若也造一条提级行，同一只标的会在推送里出现两次（组行 + 提级行），
        # 且 context_text() 会写出「同属「上证50」，组级未越线——是单只异动」这种
        # 自相矛盾的话（组里只有它一只）。所以就地提级：复用组行、只置 triggered。
        # 旧版用 `len(members) > 1` 把单成员组整类挡在门外，187 个交易日里因此
        # 丢掉 7 天真实信号（如 2026-07-17 创业板申购 4.20×P90、65.7 亿元）。
        if not row["triggered"] and len(members) == 1:
            if members[0].get("promote"):
                row["triggered"] = True
                row["solo_promote"] = True
                # 把成员的提级依据搬到组行上，正文才说得出「为什么够格」。
                for k in ("promote_flow", "promote_vol", "promote_vol_label",
                          "promote_vol_sig", "promote_sig", "promote_strength",
                          "flow_amt_yi"):
                    row[k] = members[0].get(k)
        if not row["triggered"] and len(members) > 1:
            for m in members:
                if not m.get("promote"):
                    continue
                mm = dict(m)
                mm["members"] = []
                mm["member_hits"] = 0
                mm["member_triggers"] = []
                mm["missing"] = []
                mm["promoted_from"] = g["name"]
                # 带上组级实况：读者需要知道「同组整体并不异常，是这一只单独异常」，
                # 否则会误以为整个指数都在动。
                mm["group_ratio"] = row.get("ratio")
                mm["group_p90"] = row.get("p90")
                mm["group_full_mult"] = row.get("full_mult")
                mm["group_flow_pct"] = row.get("flow_pct")
                mm["triggered"] = True
                p = prev_map.get(m["code"])
                mm["prev"] = ({"shares": float(p["shares"]), "date": p["date"]}
                              if p and p.get("shares") else None)
                out.append(mm)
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

    # 按信号强度排序：尾盘占比、申赎比例、全天放量、单只提级，
    # 各自相对自身门槛的倍数取最大。最异常的排最前，避免弱信号淹没强信号。
    def strength(r):
        s = 0.0
        if r.get("p90"):
            s = max(s, r["ratio"] / r["p90"])
        if r.get("flow_p90") and r.get("flow_pct") is not None:
            s = max(s, abs(r["flow_pct"]) / r["flow_p90"])
        if r.get("full_mult"):
            s = max(s, r["full_mult"] / FULLDAY_MULT)
        # 提级行：用提级判据本身的倍数，避免被组级字段（缺失或为 0）压到末尾
        if r.get("promote_strength"):
            s = max(s, r["promote_strength"])
        return s

    triggered.sort(key=strength, reverse=True)

    alerts = [build_line(r, r.get("prev"), r["conclusion"]) for r in triggered]
    md_alerts = [build_md_line(r, r.get("prev"), r["conclusion"]) for r in triggered]

    # 正文抬头：先说清「几只、几只提级、几只组级」，再逐条展开。
    # 用户看到推送第一眼要判断的是「今天这事大不大」，逐条读才知道量级
    # 太慢；旧版直接把明细堆上来，没有任何汇总。
    n_promoted = sum(1 for r in triggered if r.get("promoted_from"))
    n_group = len(triggered) - n_promoted
    head_bits = []
    if n_group:
        head_bits.append("%d 组指数异动" % n_group)
    if n_promoted:
        head_bits.append("%d 只为单只异动（组级未越线）" % n_promoted)
    head = "共 %d 条：%s" % (len(triggered), "，".join(head_bits))
    foot = ("口径：尾盘占比/末5分钟/全天放量/申赎比例，阈值按 180 日滚动标定。"
            "结论为量价特征推断，交易主体无法确认。")

    text = "【ETF尾盘放量预警】%s\n%s\n\n%s\n%s" % (
        today, head, "\n\n".join(alerts), foot)
    safe_print(text)
    dry = os.environ.get("ETF_DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    if dry:
        return 0

    md_body = "**%s**\n\n%s" % (head, "\n\n---\n\n".join(md_alerts))
    pushed = push_feishu(text, md_body, "ETF尾盘放量预警 %s" % today)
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
