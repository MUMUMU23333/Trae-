# -*- coding: utf-8 -*-
"""阈值标定工具：按常态期统计尾盘30分钟/最后5分钟成交量占比分布。

用法：
    python calibrate_thresholds.py            # 标定内置 CALIB_SET 里的标的
    python calibrate_thresholds.py 512880 510230

输出 median / p90 / p90_5，可直接粘到 etf_tail_alert.py 的 ETFS 与 GROUPS。
常态期默认 2026-07-23 ~ 2026-09-30，与主脚本阈值口径保持一致。
"""
import datetime
import json
import statistics
import sys

import requests

from etf_tail_alert import ETFS, GROUPS

CAL_BEG = (datetime.date.today() - datetime.timedelta(days=270)).strftime("%Y%m%d")
CAL_END = datetime.date.today().strftime("%Y%m%d")

# code, secid, name：直接复用主脚本全量标的池
CAL_SET = [(e[0], e[1], e[2]) for e in ETFS]

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://quote.eastmoney.com/",
})


def fetch_bars(secid, minutes, beg=CAL_BEG, end=CAL_END):
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "klt": str(minutes),
        "fqt": "0",
        "beg": beg,
        "end": end,
        "lmt": "2000",
    }
    resp = SESSION.get(KLINE_URL, params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json().get("data") or {}
    bars = []
    for line in data.get("klines", []):
        p = line.split(",")
        if len(p) < 7:
            continue
        bars.append({"dt": p[0], "close": float(p[2]), "volume": float(p[5])})
    return bars


def day_ratios(bars, tail_n=1, min_bars=5):
    """按日返回「尾段占比%」，尾段 = 当日最后 tail_n 根。"""
    days = {}
    for b in bars:
        days.setdefault(b["dt"][:10], []).append(b)
    out = {}
    for d, items in days.items():
        items = sorted(items, key=lambda x: x["dt"])
        if len(items) < min_bars:
            continue
        total = sum(x["volume"] for x in items)
        if total <= 0:
            continue
        tail = sum(x["volume"] for x in items[-tail_n:])
        out[d] = tail / total * 100
    return out


def p90(values):
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    vs = sorted(values)
    # 线性插值，与 numpy 默认口径接近
    idx = 0.9 * (len(vs) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(vs) - 1)
    frac = idx - lo
    return vs[lo] * (1 - frac) + vs[hi] * frac


def summarize(label, bars30, bars5):
    r30 = day_ratios(bars30, tail_n=1, min_bars=5)
    r5 = day_ratios(bars5, tail_n=1, min_bars=40)
    common = sorted(set(r30) & set(r5))
    v30 = [r30[d] for d in sorted(r30)]
    v5 = [r5[d] for d in sorted(r5)] if r5 else []
    res = {
        "label": label,
        "days30": len(v30),
        "days5": len(v5),
        "days_both": len(common),
        "median": round(statistics.median(v30), 2) if v30 else None,
        "p90": round(p90(v30), 2) if v30 else None,
        "p90_5": round(p90(v5), 2) if v5 else None,
    }
    return res, r30, r5


def main():
    codes = sys.argv[1:] or None
    targets = [t for t in CAL_SET if not codes or t[0] in codes]
    for code, secid, name in targets:
        try:
            b30 = fetch_bars(secid, 30)
            b5 = fetch_bars(secid, 5)
        except Exception as exc:
            print("%s %s 抓取失败: %s" % (code, name, exc))
            continue
        res, r30, r5 = summarize("%s %s" % (code, name), b30, b5)
        print(json.dumps(res, ensure_ascii=False))

    # 组合口径：按 GROUPS 成员成交量合并后算组级占比
    if not codes:
        secid_map = {c: s for c, s, _ in CAL_SET}
        for grp in GROUPS:
            comb30, comb5 = {}, {}
            for code in grp["codes"]:
                secid = secid_map.get(code)
                if not secid:
                    continue
                try:
                    b30 = fetch_bars(secid, 30)
                    b5 = fetch_bars(secid, 5)
                except Exception:
                    continue
                for bars, store, min_bars in ((b30, comb30, 5), (b5, comb5, 40)):
                    days = {}
                    for b in bars:
                        days.setdefault(b["dt"][:10], []).append(b)
                    for d, items in days.items():
                        items = sorted(items, key=lambda x: x["dt"])
                        if len(items) < min_bars:
                            continue
                        total = sum(x["volume"] for x in items)
                        tail = items[-1]["volume"]
                        slot = store.setdefault(d, [0.0, 0.0])
                        slot[0] += tail
                        slot[1] += total
            group30 = [t / tot * 100 for _, (t, tot) in sorted(comb30.items()) if tot > 0]
            group5 = [t / tot * 100 for _, (t, tot) in sorted(comb5.items()) if tot > 0]
            print(json.dumps({
                "label": "%s(%s)" % (grp["name"], "+".join(grp["codes"])),
                "days30": len(group30),
                "days5": len(group5),
                "median": round(statistics.median(group30), 2) if group30 else None,
                "p90": round(p90(group30), 2) if group30 else None,
                "p90_5": round(p90(group5), 2) if group5 else None,
            }, ensure_ascii=False))


if __name__ == "__main__":
    main()
