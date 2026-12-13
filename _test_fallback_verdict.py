# -*- coding: utf-8 -*-
"""线下兜底判定逻辑的离线验证：不联网、不推送，只验证 wait_for_cloud 的分支。

覆盖场景：
  1. 云端已推送          -> pushed  (线下静默)
  2. 云端跑完无信号 ok    -> ok      (线下静默)
  3. 云端判定休市 no_data -> ok      (线下静默)
  4. 云端抓取失败         -> failed  (线下补推)
  5. 云端推送失败         -> failed  (线下补推)
  6. 云端没有当日记录     -> missing (线下补推)
  7. 云端还在写 partial   -> 等到超时后按最后状态判定
"""
import sys

import etf_tail_alert as m

CASES = [
    ("pushed",   {"date": "2026-12-10", "status": "ok", "pushed": True},  "pushed"),
    ("ok",       {"date": "2026-12-10", "status": "ok", "pushed": False}, "ok"),
    ("no_data",  {"date": "2026-12-10", "status": "no_data", "pushed": False}, "ok"),
    ("fetchfail", {"date": "2026-12-10", "status": "fetch_failed", "pushed": False}, "failed"),
    ("pushfail", {"date": "2026-12-10", "status": "push_failed", "pushed": False}, "failed"),
    ("nolater",  {"date": "2026-12-09", "status": "ok", "pushed": False}, "missing"),
    ("partial",  {"date": "2026-12-10", "status": "partial", "pushed": False}, "missing"),
    ("partial_done", {"date": "2026-12-10", "status": "partial", "pushed": False, "processed": True}, "ok"),
]

TODAY = "2026-12-10"
real_fetch = m.fetch_remote_last_run
fail = 0
try:
    for name, remote, expect in CASES:
        m.fetch_remote_last_run = lambda r=remote, **kw: dict(r)
        got, _ = m.wait_for_cloud(TODAY, wait_sec=0)
        ok = got == expect
        fail += 0 if ok else 1
        print("%-10s expect=%-8s got=%-8s %s" % (name, expect, got, "PASS" if ok else "FAIL"))
finally:
    m.fetch_remote_last_run = real_fetch

# 云端失联（完全取不到）也必须补推，不能静默
m.fetch_remote_last_run = lambda **kw: {}
got, _ = m.wait_for_cloud(TODAY, wait_sec=0)
m.fetch_remote_last_run = real_fetch
ok = got == "missing"
fail += 0 if ok else 1
print("%-10s expect=%-8s got=%-8s %s" % ("offline", "missing", got, "PASS" if ok else "FAIL"))

# 关键：轮询期间 raw 只看到旧值(没推)，但收尾时 API 发现云端其实已推送
# -> 必须判 pushed 静默，否则会重复推送
stale = {"date": "2026-12-09", "status": "ok", "pushed": False}
fresh = {"date": "2026-12-10", "status": "ok", "pushed": True}


def fake_fetch(authoritative=False, **kw):
    return dict(fresh) if authoritative else dict(stale)

m.fetch_remote_last_run = fake_fetch
got, _ = m.wait_for_cloud(TODAY, wait_sec=0)
m.fetch_remote_last_run = real_fetch
ok = got == "pushed"
fail += 0 if ok else 1
print("%-10s expect=%-8s got=%-8s %s" % ("cdnstale", "pushed", got, "PASS" if ok else "FAIL"))

print("\n%s" % ("ALL PASS" if fail == 0 else "%d FAILED" % fail))
sys.exit(1 if fail else 0)
