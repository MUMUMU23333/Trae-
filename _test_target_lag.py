# -*- coding: utf-8 -*-
"""验证线下兜底对「当日K线滞后」的容忍逻辑。

场景：工作日 15:11 启动，云端 15:10 刚跑完，新浪当日 30 分钟K线还没更新。
      此时 resolve_target() 会回退到上一个交易日，兜底若直接采用，
      就会拿昨天的数据补推、并与云端写的今天对不上。
"""
import datetime
import sys

import etf_tail_alert as m

fail = 0


def cn(h, mi, weekday=0):
    """构造北京时间，weekday=0 表示周一。"""
    base = datetime.datetime(2026, 12, 7, h, mi, 0,   # 2026-12-07 是周一
                             tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
    return base + datetime.timedelta(days=weekday)


def run(name, now, seq, expect, tries=4):
    """seq: resolve_target 依次返回的日期列表。"""
    global fail
    real_resolve = m.resolve_target
    real_closed = m.is_closed
    it = iter(seq)

    def fake_resolve(now_=None):
        try:
            return next(it)
        except StopIteration:
            return seq[-1]

    m.resolve_target = fake_resolve
    m.is_closed = lambda now_=None: True
    try:
        got = m.resolve_target_for_fallback(now, tries=tries, gap=0)
    finally:
        m.resolve_target = real_resolve
        m.is_closed = real_closed
    ok = got == expect
    fail += 0 if ok else 1
    print("%-26s expect=%-12s got=%-12s %s"
          % (name, expect, got, "PASS" if ok else "FAIL"))


# 1) 正常：第一次就拿到今天
run("kline_ready_first_try", cn(15, 11), ["2026-12-07"], "2026-12-07")

# 2) K线滞后两轮：第一轮看到 12-04，重试后拿到 12-07
run("kline_lag_then_ready", cn(15, 11),
    ["2026-12-04", "2026-12-04", "2026-12-07"], "2026-12-07")

# 3) 一直不更新（节假日/停牌）：接受回退结果，不无限等
run("kline_never_updates", cn(15, 11),
    ["2026-12-04"] * 8, "2026-12-04", tries=3)

# 4) 盘前/盘中（未收盘）：不做等待，直接接受回退
run("before_close_no_wait", cn(9, 30),
    ["2026-12-04"], "2026-12-04")

# 5) 周末：不等待
run("weekend_no_wait", cn(15, 11, weekday=5),
    ["2026-12-04"], "2026-12-04")

print("\n%s" % ("ALL PASS" if fail == 0 else "%d FAILED" % fail))
sys.exit(1 if fail else 0)
