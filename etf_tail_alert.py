# -*- coding: utf-8 -*-
"""ETF 尾盘30分钟放量预警（收盘后运行）

规则（组级四路并联，任一路成立即触发；GROUP_CHANNEL_NEED 默认 1）：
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

**为什么最终定在 1 路（2026-12-11 用户决定）：**
  2 路共振版本（GROUP_CHANNEL_NEED = 2）实测 46/188 = 24.5%、总 87 条、单日峰 6 条，
  4 个强样本全中、2 个弱样本全挡；接入单成员组就地提级后是 49/188 = 26.1%、
  总 95 条。从「别刷屏」的角度它是对的，但实盘体验是「优化完就再也收不到消息」：
  2026-12-10、12-11 连续两天 0 条，而那会儿中证500、创业板各只有 1 只 ETF，
  结构上凑不出 2 路，几乎全靠提级兜底。用户明确要求改回 1 路。
  配套改动（这是 1 路能成立的前提，不是单纯放宽阈值）：中证500 由 1 只扩到 3 只
  （510500 南方 + 159922 嘉实 + 512500 华夏，国家队做中盘护盘时常同时申购）、
  创业板由 1 只扩到 2 只（159915 易方达 + 159952 广发）。组内成员变多后组级聚合
  更稳——单只的偶然越线会被同组其它成员摊平——1 路的噪音也就没那么尖锐。
  当前实测：127/189 = 67.2%、总 285 条、单日峰 7 条，4 强样本全中、弱样本挡掉
  1 个（2026-09-14 的 510310，尾盘 1.54×P90 但全天仅 0.88×中位、金额 1.15 亿）。
  要求 3 路会降到 6.9%，并漏掉 12-04 沪深300 那种「尾盘 62.5% + 末5分钟 10.80%」
  的双路强信号（全天量 3.98 倍差一点没过 4.0）。若日后嫌吵，把 GROUP_CHANNEL_NEED
  调回 2 即可。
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
  单成员组就地提级：旧版 len(members) > 1 把这类组整片挡在门外，187 个交易日
  因此丢掉 7 天真实信号。现在单成员组（只剩上证50 是这种结构）就地复用组行、
  只置 solo_promote=True（见 build_group_rows 的 triggered 段）。
  中证500（3 只）、创业板（2 只）扩建后不再走这条路，改为与多成员组同样的
  组级聚合 + 单只提级。

日志说明：按 (date, code) 整表去重后重写，同一天重复运行不会产生第二份记录。
          旧版无条件 append，2026-12-09 被写了两遍（26 行）无法核对。

  - median / p90 / 30 分钟组级占比按 ROLL_DAYS=180 个交易日滚动重算
  - p90_5（末5分钟）与组级 flow_p90 仍用 ETFS 常量兜底，**不滚动**：
    30 分钟线算不出末5分钟占比，5 分钟线历史样本不足 ROLL_MIN_DAYS
    （实测只有 6~7 个交易日），硬要滚动反而会把阈值算飞。
    正文里凡引用这两者的倍数，标注为参考值。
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
    # 中证500 三只：国家队/大资金用中证500 做中盘对冲与护盘时，通常同时申购
    # 南方(510500, 940 亿)、嘉实(159922, 134 亿)、华夏(512500, 76 亿)三只。
    # 2026-12-09 嘉实单日份额 +49%（32.8→48.9 亿份），当天成交 19.7 亿份，
    # 属真实申购而非数据异常；只盯南方会把这类组级别的同步申购误判成单只异动。
    ("510500", "1.510500", "中证500ETF南方", 14.99, 26.25, 4.76, 2.09, 7.31),
    ("159922", "0.159922", "中证500ETF嘉实", 12.87, 26.79, 2.41, 1.71, 5.53),
    ("512500", "1.512500", "中证500ETF华夏", 10.31, 19.21, 1.65, 0.88, 3.34),
    ("512100", "1.512100", "中证1000ETF南方", 15.63, 26.58, 4.71, 3.17, 15.18),
    ("159845", "0.159845", "中证1000ETF华夏", 10.86, 19.18, 2.05, 5.75, 19.49),
    # 广发 560010：中证1000第三主力（百亿级规模、日成交24亿+）。
    ("560010", "1.560010", "中证1000ETF广发", 9.66, 19.55, 2.10, 3.36, 13.10),
    ("588000", "1.588000", "科创50ETF华夏", 11.27, 18.40, 3.31, 1.19, 3.90),
    ("588080", "1.588080", "科创50ETF易方达", 10.36, 18.11, 2.48, 0.83, 2.30),
    # 广发 588060：2026-12-25 成交 89.85 亿、换手 100.02%，补齐科创50第二梯队盲区。
    ("588060", "1.588060", "科创50ETF广发", 10.46, 18.85, 2.59, 0.90, 2.80),
    # 创业板两只：易方达 159915(1395 亿) + 广发 159952(238 亿)。
    # 广发这只日成交 11 亿量级，不是凑数的陪衬，创业板整体异动时它同步放量。
    ("159915", "0.159915", "创业板ETF易方达", 10.66, 16.94, 5.39, 1.42, 4.58),
    ("159952", "0.159952", "创业板ETF广发", 10.55, 20.59, 4.28, 1.19, 3.76),
    # 大金融三只（原策略缺口，从 game 版移植标的）
    ("512880", "1.512880", "证券ETF国泰", 13.07, 18.49, 3.67, 0.41, 1.28),
    ("512800", "1.512800", "银行ETF华宝", 14.96, 23.01, 3.52, 0.76, 3.40),
    ("510230", "1.510230", "金融ETF国泰", 8.70, 21.61, 1.08, 1.07, 4.42),
    # 华宝券商 512000：300亿级龙头，补齐大金融代表性。
    ("512000", "1.512000", "券商ETF华宝", 12.60, 20.28, 3.30, 0.32, 0.92),
    # 中证A500三巨头：合计日成交超160亿、总规模近千亿。
    ("563360", "1.563360", "A500ETF华泰柏瑞", 6.53, 11.70, 1.80, 0.77, 2.30),
    ("159338", "0.159338", "中证A500ETF国泰", 5.99, 11.00, 1.50, 0.88, 2.77),
    ("159352", "0.159352", "A500ETF南方", 5.36, 9.61, 1.50, 0.55, 1.77),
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
    {"name": "中证500",
     "codes": ["510500", "159922", "512500"],
     "median": 14.17, "p90": 24.55, "p90_5": 3.72,
     "flow_median": 1.69, "flow_p90": 6.54},
    {"name": "中证1000", "codes": ["512100", "159845", "560010"],
     "median": 13.93, "p90": 23.54, "p90_5": 3.75,
     "flow_median": 3.75, "flow_p90": 15.87},
    {"name": "科创50", "codes": ["588000", "588080", "588060"],
     "median": 11.21, "p90": 18.91, "p90_5": 2.94,
     "flow_median": 1.13, "flow_p90": 3.36},
    {"name": "创业板", "codes": ["159915", "159952"],
     "median": 10.89, "p90": 16.74, "p90_5": 5.15,
     "flow_median": 1.42, "flow_p90": 4.31},
    {"name": "大金融", "codes": ["512880", "512800", "510230", "512000"],
     "median": 13.95, "p90": 18.88, "p90_5": 3.28,
     "flow_median": 0.39, "flow_p90": 1.20},
    {"name": "中证A500", "codes": ["563360", "159338", "159352"],
     "median": 5.96, "p90": 10.77, "p90_5": 1.60,
     "flow_median": 0.73, "flow_p90": 2.28},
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
        close_p = float(item[2])
        vol = float(item[5])
        bars.append({
            "dt": dt,
            "close": close_p,
            "volume": vol,
            # 腾讯分钟K线 volume 单位为「手」（1手=100份）
            "amount": vol * 100.0 * close_p,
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
        close_p = float(item["close"])
        vol = float(item["volume"])
        bars.append({
            "dt": item["day"],
            "close": close_p,
            "volume": vol,
            # 新浪分钟K线 volume 单位为「股/份」
            "amount": vol * close_p,
        })
    return bars


def fetch_eastmoney_bars(secid, minutes):
    # 30 分钟线需覆盖 180 个交易日（约 1440 根），与新浪口径一致
    lmt = "1500" if minutes == 30 else "300"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "klt": str(minutes),
        "fqt": "0",
        "beg": "0",
        "end": "20500101",
        "lmt": lmt,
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
            "amount": float(p[6]),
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


def _parse_tencent_quote(secid):
    """一次请求同时提取腾讯实时价/总份额/IOPV 与五档盘口，避免重复拉取。"""
    resp = SESSION.get(TENCENT_QUOTE_URL % market_symbol(secid), timeout=8)
    resp.encoding = "gbk"
    parts = resp.text.split('"')[1].split("~")
    tprice = float(parts[3])
    tshares = float(parts[72])
    iopv = float(parts[78]) if parts[78] else 0.0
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
    book = None
    if buy5 > 0 or sell5 > 0:
        ratio = buy5 / sell5 if sell5 > 0 else None
        book = {
            "buy5": buy5,
            "sell5": sell5,
            "ratio": ratio,
            "hit": ratio is not None and ratio >= BOOK_HIT_RATIO,
        }
    return tprice, tshares, iopv, book


def fetch_share(secid, code, return_book=False):
    """返回 (最新价, 总份额份数, 折溢价率%)；return_book=True 时附带五档盘口。"""
    price, shares, premium, book = None, None, None, None
    try:
        d = request_json(QUOTE_URL, {"secid": secid, "fields": "f43,f84"},
                         retries=1).get("data") or {}
        price = float(d.get("f43")) / 1000.0
        shares = float(d.get("f84"))
    except Exception:
        pass
    try:
        tprice, tshares, iopv, book = _parse_tencent_quote(secid)
        if price is None:
            price = tprice
        if shares is None or shares <= 0:
            shares = tshares
        if iopv > 0:
            premium = (tprice - iopv) / iopv * 100
    except Exception:
        pass
    if not (shares and shares > 0):
        shares = None
    if return_book:
        return price, shares, premium, book
    return price, shares, premium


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
#
# 1 = 任一路成立即推送（宽松，2026-12-11 按用户要求从 2 调回 1）。
#   187 个交易日实测：任一路 66.5%（125 天）、283 条、单日峰 7 条。
# 2 = 需两条同时成立。实测 24.5%（46 天）、87 条、峰 6。
#
# 为什么用户选 1：2 路太安静。2026-12-10、12-11 连续两天 0 条，单成员组
# （那会儿中证500/创业板各只有 1 只）结构上凑不出 2 路，几乎全靠提级在保，
# 实盘体验是「优化完就再也收不到消息」。
# 配套改动：中证500 由 1 只扩到 3 只、创业板由 1 只扩到 2 只（见 ETFS/GROUPS
# 注释）。组内成员多了，组级聚合本身更稳，1 路共振的噪音也就没那么尖锐。
GROUP_CHANNEL_NEED = 1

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
# 3.0 与 50 亿的组合经 189 个交易日（2026-03-10~2026-12-11）回放：
# 本文件当前的**真实频率是 127/189 = 67.2%、总 285 条、单日峰 7 条**
# （组级 1 路并联 + 单成员组就地提级 + 单只提级全部生效，池内 17 只标的）。
# 4 个强样本全中；2 个弱样本挡掉 1 个（2026-09-14 的 510310 误报，
# 尾盘 1.54×P90 但全天仅 0.88×中位、金额 1.15 亿）。
# 12-10 的 588080 入选、510230（1.37% 但金额仅 0.11 亿）被金额门正确挡掉。
#
# （历史上「组级共振 + 广度补位 + solo 抬高门槛」全套跑出过 48 条 / 35 天 / 18.7%，
#  但那套广度与 solo 抬高门槛并未接入；现在接入的是「就地提级」这个更轻的版本，
#  因为它不会把同一指数的一次异动拆成 3~4 条单只行。）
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
# 折溢价（IOPV）显著性门槛，单位 %。
# ETF 日常折溢价多在 ±0.1% 内，超过 ±0.15% 才算套利盘在动。
# 它的价值在于「实时」：份额是 T+1 官方数据，溢价收盘就能读到，
# 所以既是方向证据，也是「份额当日数据缺失」时唯一的替代信号。
# 实测 2026-12-11 收盘 17 只标的折溢价落在此区间的仅 3 只
#（159922 +0.20、512500 -0.29、159845 -0.12），不会随手给分。
PREMIUM_SIG = 0.15
ROLL_DAYS = 180  # 滚动标定窗口（交易日），与 180 日标定口径一致
ROLL_MIN_DAYS = 30  # 滚动标定最少样本天数，不足则退回常量兜底值
# 尾盘「算不算动了」的 tick 余量，见 _flat_threshold() 的说明：
# <1 让恰好 1 个报价单位（0.001 元）的涨跌两边都判为「有方向」。
TICK_MARGIN = 0.95
TRADING_LOOKBACK_DAYS = 10  # 回补最近交易日时向前探测的天数上限
# 各 ETF 在 2026-09-30 的份额（按三季报期末资产净值 / 期末份额净值计算）
BASE_SHARES = {
    "510300": 24119741093,
    "510310": 12031855657,
    "510330": 7489181349,
    "159919": 6866243871,
    "510050": 23022683694,
    "510500": 9436517841,
    "159922": 2802676765,
    "512500": 1813608794,
    "512100": 7565310372,
    "159845": 2276399657,
    "560010": 2412621726,
    "588000": 58237416333,
    "588080": 29068331008,
    "588060": 8455140000,
    "159915": 20615169245,
    "159952": 6058284929,
    "512880": 56632291482,
    "512800": 11669079906,
    "510230": 672808035,
    "512000": 71631635366,
    "563360": 29980987426,
    "159338": 21128086664,
    "159352": 26466101746,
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


def _promote_vol(ratio, p90, ratio5, p90_5, full_mult=None, amt_yi=None,
                 turnover_yi=None):
    """单只「量能」是否够格单独提级：尾盘占比或末5分钟占比明显越过自身 P90。

    与 _promote_flow 并列，解决同一类问题：组级按成交量加权，
    单只的异常会被同组其它成员摊平（510230 在 2026-12-10 即是如此）。

    只看「比值」不看绝对占比：各标的自身基线差异极大（金融ETF 中位 8.7%、
    上证50 中位 16.3%），用绝对数会让高基线标的永远报、低基线永远不报。

    但比值之外还要「分量」证明，满足其一即可：
      - 当天全天量 >= 自身中位 * PROMOTE_VOL_FULL_MULT，说明这不是孤立的
        尾盘脉冲，而是当天整体就在放量（510330 在 2026-11-24 即 8.28 倍，
        当天成交 25.5 亿元，远不到 80 亿的绝对门槛，但它显然该报）；
      - 或者当天二级市场成交额 / 当日申赎金额 >= PROMOTE_VOL_YI，
        说明背后有真实的资金体量。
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
             or (turnover_yi or 0.0) >= PROMOTE_VOL_YI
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
    if len(today_bars) < 5 or today_bars[-1]["dt"][11:16] != "15:00":
        return None, "incomplete_today"

    total = sum(b["volume"] for b in today_bars)
    if total <= 0:
        return None, "zero_volume"
    turnover_yi = sum(b.get("amount") or 0.0 for b in today_bars) / 1e8
    tail = today_bars[-1]["volume"]
    ratio = tail / total * 100
    pretail = 0.0
    for b in today_bars:
        if b["dt"][11:16] == "14:30":
            pretail = b["volume"]
    pretail_ratio = pretail / total * 100
    tail60_ratio = (pretail + tail) / total * 100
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

    price, live_shares, premium, book = fetch_share(secid, code, return_book=True)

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

    # 份额数据是否为「当日」：东财官方日度份额在收盘后约 15:10 尚未发布，
    # share_at() 会回退到最近一条可用记录（实测 3162/3179 = 99.5% 是当日，
    # 但 2026-12-10 全 14 只都缺当日记录）。此时 flow_pct 实际是**前一日**的
    # 申赎，却被并入 T 日的四路共振判定——等于用昨天的资金流给今天的量价事件
    # 投票。强制 T-1 口径重跑 189 天：推送天数 67.2%→67.7% 几乎不变，但
    # 「哪几天推」变了 29 天（14 天只在当日口径出现、15 天只在滞后口径出现），
    # 且强样本 4/4→3/4（2026-11-03 上证50 +27.94%、4.37×P90 的丢失就是它）。
    # 所以申赎通路一律要求当日数据；滞后的份额只用于展示（share_text 会标数据日）。
    flow_is_today = bool(share_date and share_date == today)

    hit30 = ratio > p90
    hit5 = ratio5 is not None and ratio5 > p90_5
    # 全天放量：量能倍数够大，且尾盘没有明显缺席（>= 中位 * FULLDAY_TAIL_FLOOR）
    hit_full = full_mult >= FULLDAY_MULT and ratio >= median * FULLDAY_TAIL_FLOOR
    # 一级申赎：按「份额变动 / 自身规模」判定，彻底摆脱绝对金额与规模差异。
    # 必须同时满足「份额是当日数据」，否则会把 T-1 的申购记到 T 日头上。
    flow_hit = (flow_is_today and flow_pct is not None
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
        "vol_pretail": pretail,
        "pretail_ratio": pretail_ratio,
        "tail60_ratio": tail60_ratio,
        "turnover_yi": turnover_yi,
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
        # 份额是否当日数据：flow_hit / promote_flow 都靠它把关，正文也要
        # 据此说明「申赎通路今天不可用」，所以必须显式落进 row。
        "flow_is_today": flow_is_today,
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

    申赎提级不要求「份额是当日数据」，但滞后时只降级不关闭：实盘 15:10 运行时
    官方日度份额几乎必然还是 T-1（实测 2026-12-11 16:01，17 只全部 share_date
    为 12-10），若此处直接关掉，申赎提级在线上等于永久失效。滞后时金额是拿
    当日收盘价乘前一日份额差，仍是有效近似，故照算并置 promote_flow_stale=True，
    由 reason_text() 在正文里标注「T-1」，读者能看出这条申赎是哪一天的。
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
        is_today = bool(r.get("flow_is_today"))
        # 申赎提级**不**因份额滞后而关闭，只降级标注：实盘 15:10 运行时官方
        # 日度份额几乎必然还没出（实测 2026-12-11 16:01 仍是 T-1），若这里直接
        # 关掉，申赎提级通路在线上等于永久失效——12-10 科创50 的 588080
        #（+7.53%、约 63 亿）会被一并丢掉。所以：当日数据按「当日申赎」计，
        # 滞后数据按「T-1 申赎」计并打标，正文明确写清是哪一天的。
        flow_ok, sig = _promote_flow(r.get("flow_pct"), r.get("flow_p90"),
                                     r.get("flow_amt_yi"))
        r["promote_flow_stale"] = bool(flow_ok and not is_today)
        vol_ok, vol_label, vol_sig = _promote_vol(
            r.get("ratio"), r.get("p90"), r.get("ratio5"), r.get("p90_5"),
            full_mult=r.get("full_mult"),
            amt_yi=r.get("flow_amt_yi") if is_today else None,
            turnover_yi=r.get("turnover_yi"))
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


def _flat_threshold(price, tail_chg=None):
    """尾盘涨跌「算不算动了」的最小阈值（%），单位是「一个报价单位 ticks」。

    固定 0.05% 对 1 元附近的标的过严：ETF 最小报价单位是 0.001 元，
    单价 0.90 元跳 1 个 tick 就是 0.11%，1 元附近是 0.07~0.10%——
    正常横盘里一两次随机跳价就够触发「买盘/卖盘占优」，
    而 9 元的标的跳 1 个 tick 只有 0.011%，同样的 0.05% 又很难达到。
    所以阈值取「一个报价单位」与 0.05% 里较大的那个，
    让不同价位的标的都在「至少动了 1 个 tick」这个共同口径上比较。

    **分母必须用 14:30 的基准价，不能用收盘价。**
    tail_chg = (close - base) / base * 100，是相对 base 的涨幅；
    若 thr 用 close 当分母，涨 1 tick 时分母偏大 → tick% 被算小 → 过线；
    跌 1 tick 时分母偏小 → tick% 被算大 → 不过线。实测 0.999 元标的：
      涨 1 tick tail=+0.10010% vs thr(close=1.000)=0.10000 → 算动
      跌 1 tick tail=-0.10010% vs thr(close=0.998)=0.10020 → 不算
    同样的 1 个 tick，涨跌判定相反。故由 tail_chg 反解 base = close/(1+tail/100)
    再用它算 tick 占比，涨跌两边恢复对称。

    TICK_MARGIN=0.95 是给「1 个 tick 也是动」留的余量：
    ETF 报价恒为 0.001 的整数倍，0 个 tick 的变动恒为 0%，任何
    margin>0 都不会把「没动」误判成「动了」；margin<1 则让恰好 1 tick
    的涨跌都算动（margin=1 时两边都刚好卡在边界外，沦为「1 tick 不算动」）。

    188 个交易日实测：只有单价 < 2 元的 5 只标的受影响，
    2618 条成员日记录里有 115 条（4.4%）会从「有方向」改判为「方向不明」；
    若一律抬到 0.15%，则要翻掉 782 条（29.9%），明显过度。
    改用基准价 + 0.95 后，312 条已推送行里只有 1 条结论发生变化
    （2026-09-30 科创50：大额换手 → 尾盘打压）。
    """
    if not price:
        return 0.05
    base = price
    if tail_chg is not None and (1 + tail_chg / 100.0) > 0:
        base = price / (1 + tail_chg / 100.0)
    return max(0.05, 0.001 / base * 100 * TICK_MARGIN)


def infer_conclusion(row, group_count, delta):
    """基于尾盘方向、放量倍数、同指数联动、份额变化做量价特征推断。"""
    tail = row["tail_chg"]
    day = row["day_chg"]
    thr = _flat_threshold(row.get("price"), tail)
    if tail is None:
        action = "尾盘大额成交（方向未知）"
    elif tail > thr:
        if day is not None and day < 0:
            action = "尾盘承接迹象（买盘占优，交易主体未确认）"
        else:
            action = "尾盘买盘占优（大额买入迹象，交易主体未确认）"
    elif tail < -thr:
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
    # 提级行（promote_flow）与组级 flow_hit 是同一套判据的两个出口：前者在
    # 组级被稀释时单独立案，后者走组级。此前只给 flow_hit 计分，于是
    # 12-10 的 588080（申赎 3.3×P90、约 63 亿、走提级通路）整行强度仍是「低」——
    # 明明触发理由就是这笔申赎，打分却当它不存在。
    if row.get("flow_hit") or row.get("promote_flow"):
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

    # 折溢价（premium）：此前只用在 share_text() 的一行文案里，判定完全没参与。
    # 它是本系统里**唯一实时**的资金信号——份额是 T+1 官方数据，而 IOPV 溢价
    # 收盘时就能读到。国家队二级市场扫货会先把 ETF 买出正溢价，套利盘随后
    # 申购，次日才体现为份额暴增（12-10 的 588080 +7.53% 即 12-09 事件）。
    # 所以溢价方向与尾盘方向一致时加权，相反时扣分：
    #   尾盘偏买 + 溢价走阔 → 承接是被人买出来的，不是随机成交；
    #   尾盘偏买 + 折价加深 → 尾盘的量更像抛压被吃，方向存疑。
    # 阈值取 ±0.15%：ETF 日常折溢价多在 ±0.1% 内，超过才说明套利盘在动。
    # 同时把它作为「申赎不可用」时的替代证据（见下方 conf 的封顶逻辑）。
    prem = row.get("premium")
    prem_hit = 0
    if prem is not None:
        if dir_buy and prem >= PREMIUM_SIG:
            score += 1
            prem_hit = 1
        elif dir_sell and prem <= -PREMIUM_SIG:
            score += 1
            prem_hit = 1
        elif dir_buy and prem <= -PREMIUM_SIG:
            score -= 1
            prem_hit = -1
        elif dir_sell and prem >= PREMIUM_SIG:
            score -= 1
            prem_hit = -1
    row["premium_hit"] = prem_hit

    conf = "高" if score >= 3 else ("中" if score >= 1 else "低")
    if "方向不明" in action or "方向未知" in action:
        # 尾盘价格几乎没动时，方向无法从价格读出——这是「换手」而非「方向」，
        # 所以不能仅凭价格方向就标「高」。但也不能一刀切压成「低」：
        # 2026-11-16 的 588080（申赎 +6.80%，3.48×P90）和 07-13 的 512100
        # （+35.40%，3.24×P90）都被这条旧规则压成了「低」，而当日它们恰恰是
        # 只有申赎一条通路有事——价格不动才是那天的特征，不是信号弱。
        # 现在：方向不明时封顶「中」；申赎通路显著（>= PROMOTE_FLOW_SIG 倍）时
        # 不封顶，由打分本身决定。
        flow_sig = ((row.get("flow_hit") or row.get("promote_flow"))
                    and flow_p90 and flow_pct is not None
                    and abs(flow_pct) >= flow_p90 * PROMOTE_FLOW_SIG)
        if not flow_sig and conf == "高":
            conf = "中"
    # 份额当日数据缺失时，申赎通路整条不可用（见 analyze 里 flow_is_today）。
    # 此时「低」是「看不到资金流」而不是「资金流平淡」，不能等同对待——
    # 溢价（premium_hit）是唯一实时的替代证据：溢价与尾盘方向一致时提到「中」，
    # 因为二级市场当场被买出溢价，往往就是次日份额暴增的前兆。
    # 反之方向相反则维持「低」：连溢价都不支持，没有理由抬高置信度。
    if not row.get("flow_is_today") and prem_hit > 0 and conf == "低":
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

    现在这种滞后份额**不再参与组级触发判定**（analyze 里 flow_is_today 把关），
    但单只提级仍会用到它——线上 15:10 运行时官方份额几乎必然还是 T-1，
    若连提级也一起关掉，申赎通路等于永久失效。所以文案只说清一件事实：
    这个数字是哪一天的数据。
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
                # 份额滞后时点明是哪一天：成员行是最容易被当成「今天发生」的地方。
                if m.get("promote_flow_stale"):
                    sd = m.get("share_date")
                    tag += ("（%s）" % sd[5:]) if sd else "（T-1）"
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
    if pct is not None and pct <= -FLOW_ALERT_PCT:
        return GREEN % bold
    return RED % bold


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
    """触发原因：只写「通路 + 实测值 + P90 倍数」。

    卡片上同一笔申赎原本出现三遍——这里写「组级申赎 +5.20%（P90 4.57%，
    1.14×），约 46 亿元」，量价行再写「申购 +5.20%（约46亿）」，份额行又写
    「+5.20%」。三处同数字不同标签，读者的第一反应是「今天有三笔申购？」。
    现在分工：本函数只说**哪条通路越线、越了多少**，方向与金额统一由
    build_md_line() 的量价行给出，份额行只留总份额与折溢价。

    去重规则保留：hit5 与 promote_vol 可能指向同一条「末5分钟」通路
    （510230 即是），已由命中段写过的通路，提级段不再重复。
    """
    bits = []
    seg5 = seg30 = None
    if row.get("hit_full"):
        bits.append("放量 %.1f×" % row["full_mult"])
    if row.get("hit30"):
        p90 = row.get("p90") or 0
        seg = "尾盘 %.1f%%" % row["ratio"]
        if p90:
            seg += "（%.1f×P90）" % (row["ratio"] / p90)
        seg30 = seg
        bits.append(seg)
    if row.get("hit5"):
        p90_5 = row.get("p90_5") or 0
        seg = "末5m %.2f%%" % row["ratio5"]
        if p90_5:
            seg += "（%.1f×P90）" % (row["ratio5"] / p90_5)
        seg5 = seg
        bits.append(seg)

    # 申赎：无论是组级越线还是单只提级，这里都只给倍数。
    # 方向、百分比、亿元金额统一落到量价行的高亮标签，避免三处重复。
    if row.get("flow_hit") or row.get("promote_flow"):
        pct = row.get("flow_pct")
        fp90 = row.get("flow_p90")
        sig = None
        if pct is not None and fp90:
            sig = abs(pct) / fp90
        elif row.get("promote_sig"):
            sig = row["promote_sig"]
        tag = ("申赎 %.1f×P90" % sig) if sig else "申赎异动"
        # 份额滞后时把数据日写进触发段：否则「申赎 3.3×P90」会被读成今天发生的事，
        # 而它实际是前一日的份额变化（12-10 的 588080 即 12-09 的 +7.53%）。
        # 标签取 share_date（份额本身的日期），不是 flow_prev_date（对比基准日）。
        if row.get("flow_is_today") is False:
            sd = row.get("share_date") or row.get("flow_prev_date")
            tag += ("（%s 数据）" % sd[5:]) if sd else "（T-1 数据）"
        bits.append(tag)

    # 单只量能提级：命中段没写过这条通路时才补一句
    if (row.get("promoted_from") or row.get("solo_promote")) and row.get("promote_vol"):
        label = row.get("promote_vol_label") or "量能"
        sig = row.get("promote_vol_sig")
        already = (label == "末5分钟" and seg5) or (label == "尾盘占比" and seg30)
        if not already:
            short = "末5m" if label == "末5分钟" else "尾盘"
            bits.append(("%s %.1f×P90" % (short, sig)) if sig
                        else "单只量能异动")

    if not bits:
        return ""
    if not md:
        return "触发 " + " ｜ ".join(bits)
    return "**触发**　" + " ｜ ".join(bits)



CHANNEL_KEYS = ("hit30", "hit5", "hit_full", "flow_hit")
CHANNEL_NAMES = {"hit30": "尾盘", "hit5": "末5m",
                 "hit_full": "放量", "flow_hit": "申赎"}


def group_channel_tail(row):
    """组级「越了几路」的短语，供提级行做对照。

    旧版固定写「未越线」，但 12-04 科创50 组级尾盘 23.8% 对 P90 19%
    是越线的，只是四路里仅一路成立、没凑够 GROUP_CHANNEL_NEED —— 写
    「未越线」既与数字矛盾，也没告诉读者差在哪。
    """
    keys = row.get("group_channels")
    if keys is None:
        # 老行/单成员组没有这个字段，退回旧措辞以免 KeyError
        return " 未越线"
    if not keys:
        return " 未越线"
    if GROUP_CHANNEL_NEED <= 1:
        # NEED=1 时「有一路越线就触发」，走到这里必然 keys 为空；
        # 万一组级被其它条件挡下（如金额门），至少要说清越的是哪几路。
        names = "、".join(CHANNEL_NAMES.get(k, k) for k in keys)
        return " 仅 %s 越线" % names
    names = "、".join(CHANNEL_NAMES.get(k, k) for k in keys)
    return " 仅 %d 路（%s），未达 %d 路共振" % (
        len(keys), names, GROUP_CHANNEL_NEED)


def context_text(row, md=True):
    """上下文：组级对照 + 成员点名 + 组内对冲说明。

    旧版写「同属「沪深300」，组级尾盘占比 30.2%（P90 31.5%），未越线
    —— 是单只异动，不是板块整体」，一句话 40 多字，手机上一行放不下，
    而且「未越线 —— 是单只异动」这层含义已由「组级 30.2%（P90 31.5%）」
    的两个数字直接给出，不需要再用自然语言复述一遍。
    """
    bits = []
    if row.get("promoted_from"):
        gr = row.get("group_ratio")
        gp = row.get("group_p90")
        if gr is not None:
            seg = "%s组级尾盘 %.1f%%" % (row["promoted_from"], gr)
            if gp:
                seg += "（P90 %.0f%%）" % gp
            seg += group_channel_tail(row)
            if row.get("group_flow_pct") is not None and row.get("promote_flow"):
                seg += "，组级申赎 %+.2f%%" % row["group_flow_pct"]
            bits.append(seg)
    ml = member_line(row, md=md)
    if ml:
        bits.append(("成员 " + ml) if not md else ("**成员**　" + ml))
    # 申赎通路当天不可用（份额还是 T-1）时，必须直说，否则读者会拿
    # 正文里的「申购 +7.53%」去质问「这都没触发？」——那个数字不属于今天。
    # 同时点出溢价的替代作用：它才是此刻唯一能读到方向的资金证据。
    if row.get("flow_is_today") is False:
        prem = row.get("premium")
        seg = "份额当日未出（申赎按 T-1 计，不计入组级触发）"
        if prem is not None and row.get("premium_hit"):
            seg += "；溢价 %+.2f%% %s" % (
                prem, "支持尾盘方向" if row["premium_hit"] > 0 else "与尾盘方向相反")
        elif prem is not None:
            seg += "；溢价 %+.2f%% 无显著方向" % prem
        bits.append(seg)
    # 组内一进一出时组级数字会显得「什么都没发生」，这是最容易误读的情形。
    # 放在成员行之后：读者先看到具体谁在动，再看这句总结。
    gf = group_flow_note(row)
    if gf:
        bits.append(gf)
    if row.get("pretail_ratio") is not None and row["pretail_ratio"] >= 25.0:
        t60 = row.get("tail60_ratio") or (row["pretail_ratio"] + (row.get("ratio") or 0.0))
        bits.append("提前放量：14:00-14:30 占 %.1f%%（尾盘1h合计 %.1f%%）"
                    % (row["pretail_ratio"], t60))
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
    """飞书卡片 3 秒速读版：4 行之内说完，每个数字只出现一次。

    第 1 行  标的 ｜ 结论 ｜ 强度        （组行只写组名，不再挂 4 个 6 位代码）
    第 2 行  触发通路与 P90 倍数        （reason_text，只给倍数不给金额）
    第 3 行  日涨跌 ・尾涨跌 ・盘口 ・申赎高亮(金额/数据日) ・显著折溢价
    第 4 行  成员点名 / 组级对照 / 本轮累计（有才显示）

    与旧版的差别：
      - 总份额（如「505.2亿份」）不进卡片：收盘后判断趋势用不上它，
        而它在「本轮累计」里已经隐含（那句就是相对 9-30 的份额变化）。
      - 「近平价」不再占位：折溢价只有 >= 0.10% 才值得看，否则省略。
      - 盘口「中性」不再写出来，只留数字。
    """
    row = dict(row)
    row["conclusion"] = conclusion

    # 1 ── 标题 ｜ 结论 ｜ 强度
    if row.get("members"):
        title = row["code"]              # 「沪深300」，成员在末行点名
    else:
        title = "%s %s" % (row["code"], row["name"])
    title_md = "**%s**" % title
    pct = row.get("flow_pct")
    if pct is not None and pct <= -FLOW_ALERT_PCT:
        title_md = GREEN % title_md
    else:
        title_md = RED % title_md

    action, _, conf = (conclusion or "").partition("｜信号强度：")
    conf = (conf or "").strip()
    # infer_conclusion() 的动作名带「（交易主体未确认）」这类免责后缀，
    # 每条都写会重复四五次；页脚统一声明一次即可。
    action = action.split("（", 1)[0]
    # 「尾盘承接迹象」→「尾盘承接」：卡片上「迹象」两个字纯占位。
    action = action.replace("迹象", "")
    if conf == "高":
        badge = RED % "**高**"
    elif conf == "低":
        badge = GREEN % "**低**"
    elif conf:
        badge = "**%s**" % conf
    else:
        badge = "—"
    parts = ["%s ｜ %s ｜ 强度 %s" % (title_md, action, badge)]

    # 2 ── 触发通路
    rs = reason_text(row, md=True)
    if rs:
        parts.append(rs)

    # 3 ── 量价 ・盘口 ・申赎 ・折溢价（合并成一行）
    metrics = []
    if row.get("day_chg") is not None:
        metrics.append("日 %+.2f%%" % row["day_chg"])
    if row.get("tail_chg") is not None:
        metrics.append("尾 %+.2f%%" % row["tail_chg"])

    book = row.get("book") or {}
    br = book.get("ratio")
    if br is not None:
        tag = " 买优" if book.get("hit") else (
            " 卖优" if br <= 1.0 / BOOK_HIT_RATIO else "")
        metrics.append("盘口 %.2f%s" % (br, tag))

    fp = fmt_flow(row, md=True, force=True)
    if fp:
        extras = []
        money = flow_money_text(row)
        if money:
            extras.append(money)
        sd = row.get("share_date")
        # 份额必然滞后：实盘 83.6% 的交易日拿到的是 T-1 数据。
        # 不标出来，读者会把昨天的申赎当成今天的尾盘行为。
        if sd and row.get("date") and sd != row["date"]:
            extras.append(sd[5:])
        metrics.append(fp + ("（%s）" % ",".join(extras) if extras else ""))

    prem = row.get("premium")
    if prem is not None:
        if prem >= 0.10:
            metrics.append("溢价 %.2f%%" % prem)
        elif prem <= -0.10:
            metrics.append("折价 %.2f%%" % abs(prem))

    if metrics:
        parts.append(" ・".join(metrics))

    # 4 ── 上下文（组级对照 / 成员 / 本轮累计 / 缺数据）
    sub = []
    ct = context_text(row, md=True)
    if ct:
        sub.extend(ct.split("\n"))
    cum = cumulative_text(row)
    if cum:
        sub.append(cum.replace("本轮累计 ", "本轮 "))
    if row.get("missing"):
        sub.append("缺数据 " + "/".join(row["missing"]))
    if sub:
        parts.append(" ｜ ".join(sub))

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
        if r.get("flow_pct") is not None:
            pct = "%.2f" % r["flow_pct"]
            if r.get("flow_delta_yi") is not None:
                chg_yi = "%.2f" % r["flow_delta_yi"]
        else:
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
                              "content": "红=净申购　绿=净赎回　口径：尾盘/末5m/全天/"
                                         "申赎 四路并联，任一路越线即报，"
                                         "阈值按 180 日滚动标定"}]}],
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

        # 仅对「当日有份额且昨日快照也存在」的成员做交集对齐，
        # 避免组内新增标的或单只缺失时把整只份额算成「单日增量」
        aligned_cur = 0.0
        aligned_prev = 0.0
        prev_date = None
        for m in members:
            p = prev_map.get(m["code"])
            if not p or not m.get("shares"):
                continue
            try:
                aligned_prev += float(p["shares"])
                aligned_cur += m["shares"]
                prev_date = p["date"]
            except Exception:
                continue
        prev_group = (
            {"shares": shares_sum - (aligned_cur - aligned_prev), "date": prev_date}
            if aligned_prev > 0 and shares_sum > 0 else None
        )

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
                # 成员级份额是否当日：成员行要能说明「这只的申赎是今天的还是昨天的」
                "flow_is_today": m.get("flow_is_today"),
                "share_date": m.get("share_date"),
                "promote_flow_stale": bool(m.get("promote_flow_stale")),
                "premium": m.get("premium"),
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
            "vol_pretail": sum(r.get("vol_pretail") or 0.0 for r in members),
            "pretail_ratio": (sum(r.get("vol_pretail") or 0.0 for r in members) / total * 100) if total > 0 else None,
            "tail60_ratio": ((sum(r.get("vol_pretail") or 0.0 for r in members) + tail) / total * 100) if total > 0 else None,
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
        #
        # 只纳入「份额是当日数据」的成员：滞后成员的 flow_pct 是前一日的申赎，
        # 把它加进组级合计等于让昨天的资金流给今天的量价事件投票，而且
        # g_prev_total/g_cur_total 的日期基准会混两个交易日（12-10 全 14 只
        # 都缺当日记录，那天整组就该判「申赎不可用」而不是照算）。
        g_prev_total = 0.0
        g_cur_total = 0.0
        g_flow_members = 0
        for m in members:
            pct_m = m.get("flow_pct")
            if pct_m is None or not m.get("shares"):
                continue
            if not m.get("flow_is_today"):
                continue
            cur_m = m["shares"]
            prev_m = cur_m / (1 + pct_m / 100.0) if pct_m > -100 else 0.0
            g_cur_total += cur_m
            g_prev_total += prev_m
            g_flow_members += 1
        row["flow_pct"] = None
        row["flow_hit"] = False
        row["flow_median"] = g.get("flow_median")
        row["flow_p90"] = g.get("flow_p90")
        # 此前这里写的是 len(gr)，即**量能**标定天数被赋给了**申赎**标定天数，
        # 排查时会误以为申赎标定跑了 187 天（实际取的是 GROUPS 里的常量）。
        row["flow_calib_days"] = g.get("flow_calib_days", 180)
        row["flow_members"] = g_flow_members
        row["flow_is_today"] = g_flow_members > 0
        if g_prev_total > 0 and g_cur_total > 0:
            row["flow_pct"] = (g_cur_total - g_prev_total) / g_prev_total * 100
            row["flow_amt_yi"] = (abs(g_cur_total - g_prev_total) / 1e8
                                  * (price or 0))
            g_p90 = g.get("flow_p90") or 0.0
            if g_p90 > 0 and abs(row["flow_pct"]) >= g_p90 * FLOW_TRIGGER_MULT:
                row["flow_hit"] = True
        # 触发判定：组级四路（尾盘/末5分钟/全天/申赎）里至少 GROUP_CHANNEL_NEED 条
        # 同时成立才算触发。该常量当前为 1（见常量区注释：用户要求改回宽松口径）。
        #
        # NEED=1 时的频率代价：P90 的定义就是 10% 的交易日越线，四路取并集后
        # 187 个交易日实测推 125 天（66.5%）、单日峰 7 条。这是有意接受的——
        # 组内成员扩充后（中证500 3 只、创业板 2 只），单只的偶然越线会被同组
        # 其它成员摊平，组级比原来更稳；且用户宁可多收也不要漏。
        # 若日后嫌吵，把 GROUP_CHANNEL_NEED 调回 2 即可回到 24.5%（46 天/87 条），
        # 3 路是 6.9%，但会漏掉 12-04 沪深300 那种「尾盘 62.5% + 末5分钟 10.80%」
        # 的双路强信号（全天量 3.98 倍差一点没过 FULLDAY_MULT=4.0）。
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
        # 单成员组（目前仅剩上证50，510050 独占一组）的处理与多成员组不同：
        # 组就是那一只 ETF，若也造一条提级行，同一只标的会在推送里出现两次
        # （组行 + 提级行），且 context_text() 会写出「同属「上证50」，组级未越线
        # ——是单只异动」这种自相矛盾的话（组里只有它一只）。所以就地提级：
        # 复用组行、只置 triggered。
        # 中证500（3 只）、创业板（2 只）在 2026-12-11 扩建后已不属于此类，
        # 走下面 len(members) > 1 的正常提级路径。
        # 旧版用 `len(members) > 1` 把单成员组整类挡在门外，187 个交易日里因此
        # 丢掉 7 天真实信号（如 2026-07-17 创业板申购 4.20×P90、65.7 亿元；
        # 那天扩建成 2 只后仍会命中，且比就地提级多一层成员间对照）。
        if not row["triggered"] and len(members) == 1:
            if members[0].get("promote"):
                row["triggered"] = True
                row["solo_promote"] = True
                # 把成员的提级依据搬到组行上，正文才说得出「为什么够格」。
                for k in ("promote_flow", "promote_vol", "promote_vol_label",
                          "promote_vol_sig", "promote_sig", "promote_strength",
                          "flow_amt_yi", "promote_flow_stale"):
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
                # 组级实际成立的通路：正文要说清「越线了但没凑够 2 路」，
                # 否则「组级尾盘 23.8%（P90 19%）未越线」自相矛盾（12-04 科创50）。
                mm["group_channels"] = [k for k in CHANNEL_KEYS if row.get(k)]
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
            if status in silent or (status == "partial" and remote.get("processed")):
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
        if last.get("status") in silent or (
                last.get("status") == "partial" and last.get("processed")):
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
        if GROUP_CHANNEL_NEED <= 1:
            head_bits.append("%d 只为单只异动（组内其余成员未越线）" % n_promoted)
        else:
            head_bits.append("%d 只为单只异动（组级未达 %d 路共振）"
                             % (n_promoted, GROUP_CHANNEL_NEED))
    head = "共 %d 条：%s" % (len(triggered), "，".join(head_bits))
    if GROUP_CHANNEL_NEED <= 1:
        foot = ("口径：尾盘/末5分钟/全天放量/申赎 四路并联，任一路越线即报，"
                "阈值按 180 日滚动标定。结论为量价特征推断，交易主体无法确认。")
    else:
        foot = ("口径：尾盘/末5分钟/全天放量/申赎 四路≥%d 共振，阈值按 180 日滚动标定。"
                "结论为量价特征推断，交易主体无法确认。" % GROUP_CHANNEL_NEED)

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
