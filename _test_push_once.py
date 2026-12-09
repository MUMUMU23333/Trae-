# -*- coding: utf-8 -*-
"""只推一次的验证：本地当天已推过 / 云端已推过 / 云端判定无信号，都不应再推。

要点：脚本里的 “today” 不是自然日，而是 resolve_target() 回补出的
      最近已收盘交易日，所以测试标记必须用它返回的日期，否则会测错分支。
不联网推送：analyze 换成抛异常的桩，走到抓取阶段即判定失败。
"""
import os
import sys

import etf_tail_alert as m

# 本测试会改写 state/local_push.json，CI 里绝不运行
if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
    print("skip: 该测试会改写 state/local_push.json，不在 CI 运行")
    sys.exit(0)

fail = 0


def boom(*a, **kw):
    raise AssertionError("不应走到抓取阶段")


# 先让脚本自己解析出基准交易日（这一步会联网取K线，属正常开销）
REAL_TODAY = m.resolve_target()
PREV = "2026-12-01"
print("resolved target date = %s\n" % REAL_TODAY)

# 测试里把「等当日K线」的那层换成直接返回，避免在工作日 15:05 之后
# 每个 case 都白等 tries*gap 秒
m.resolve_target_for_fallback = lambda now=None: REAL_TODAY


def case(name, marker_date, marker_pushed, remote, expect_rc):
    global fail
    real_analyze = m.analyze
    real_fetch = m.fetch_remote_last_run
    saved_marker = None
    if os.path.exists(m.LOCAL_PUSH_FILE):
        with open(m.LOCAL_PUSH_FILE, "r", encoding="utf-8") as f:
            saved_marker = f.read()
    m.analyze = boom
    m.fetch_remote_last_run = lambda **kw: dict(remote)
    m.write_json(m.LOCAL_PUSH_FILE,
                 {"date": marker_date, "pushed": marker_pushed, "alerts": 1})
    try:
        rc = m.main("fallback")
    except AssertionError as exc:
        print("%-22s FAIL  (走到抓取阶段: %s)" % (name, exc))
        fail += 1
        return
    finally:
        m.analyze = real_analyze
        m.fetch_remote_last_run = real_fetch
        # 还原原始标记，避免测试污染真实去重状态
        if saved_marker is not None:
            with open(m.LOCAL_PUSH_FILE, "w", encoding="utf-8") as f:
                f.write(saved_marker)
        elif os.path.exists(m.LOCAL_PUSH_FILE):
            os.remove(m.LOCAL_PUSH_FILE)
    ok = rc == expect_rc
    fail += 0 if ok else 1
    print("%-22s expect_rc=%s got=%s %s"
          % (name, expect_rc, rc, "PASS" if ok else "FAIL"))


# 1) 本地当天已推送 -> 立刻静默，不抓取、不再推
case("local_already_pushed", REAL_TODAY, True, {}, 0)

# 2) 云端当天已推送 -> 线下静默
case("cloud_pushed", PREV, True, {"date": REAL_TODAY, "status": "ok",
                                  "pushed": True}, 0)

# 3) 云端已判定当日无信号 -> 线下静默
case("cloud_no_signal", PREV, True, {"date": REAL_TODAY, "status": "ok",
                                     "pushed": False}, 0)

print("\n%s" % ("ALL PASS" if fail == 0 else "%d FAILED" % fail))
sys.exit(1 if fail else 0)
