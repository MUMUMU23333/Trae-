# -*- coding: utf-8 -*-
"""北京时间精确等待（方案 B）。

为什么需要它
------------
GitHub Actions 的 schedule 实测会延迟 8~13 小时，所以不能让 cron 决定
[几点推送]。正确做法是：cron 只负责提前把机器叫醒（预热），真正的发射
时刻由本脚本在进程内 sleep 到点。

与 game 仓 precision_scheduler.py 的关键差异
--------------------------------------------
game 那套是给盘中交易信号用的，逻辑是 [宁可漏发，也不发迟到半小时的信号]，
所以有三重熔断（盘后硬熔断 / 滞后 600s / 提前 2400s）。

ETF 尾盘预警是盘后复盘，语义相反：**晚到也要补发**。12-09 那天就是靠
resolve_target 自动回补最近已收盘交易日，线下兜底才补上的。

所以本脚本只保留 [提前熔断]：
  - 距目标太远（> max_wait_seconds）-> 说明调度异常早了，跳过等待
  - 已经过点 -> **立即返回**，让主流程照常跑（由 resolve_target 决定补哪天）
绝不因为迟到就退出。
"""
import sys
import time
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
MAX_WAIT_SECONDS = 2400   # 距目标超过 40 分钟，判定调度异常，不等了
HEARTBEAT_SECONDS = 60    # 每 60 秒打印一次心跳，防 CI 判定无输出超时


def get_beijing_now():
    """当前北京时间。显式换算，不依赖 runner 的 TZ 环境变量。"""
    return datetime.now(timezone.utc).astimezone(BEIJING)


def wait_until_beijing(hour, minute, second=0, max_wait_seconds=MAX_WAIT_SECONDS):
    """等到北京时间 HH:MM:SS。

    返回 True 表示已到点（或已过点，应立即执行）；
    返回 False 表示距目标太远，放弃等待。
    """
    now = get_beijing_now()
    target = now.replace(hour=hour, minute=minute, second=second, microsecond=0)
    delta = (target - now).total_seconds()

    if delta > max_wait_seconds:
        print("[precise_wait] 距目标 %.0f 秒（上限 %d），疑似调度异常过早，跳过等待"
              % (delta, max_wait_seconds), file=sys.stderr)
        return False

    if delta <= 0:
        # 已过点：直接放行，绝不退出。补发逻辑交给 resolve_target。
        print("[precise_wait] 已过目标点 %.0f 秒，立即执行（晚到补发）" % (-delta),
              file=sys.stderr)
        return True

    print("[precise_wait] 当前北京时间 %s，等待至 %02d:%02d:%02d（%.0f 秒）"
          % (now.strftime("%H:%M:%S"), hour, minute, second, delta),
          file=sys.stderr)

    last_beat = time.time()
    while True:
        remain = (target - get_beijing_now()).total_seconds()
        if remain <= 0.05:
            break
        if time.time() - last_beat >= HEARTBEAT_SECONDS:
            print("[precise_wait] 心跳，距发射 %.0f 秒" % remain, file=sys.stderr)
            last_beat = time.time()
        if remain > 10:
            time.sleep(min(remain - 5, 10))
        elif remain > 1:
            time.sleep(0.5)
        else:
            time.sleep(0.01)

    print("[precise_wait] 到点发射：%s"
          % get_beijing_now().strftime("%H:%M:%S.%f")[:-3], file=sys.stderr)
    return True


def parse_target(text):
    parts = (text or "15:05").split(":")
    hour = int(parts[0])
    minute = int(parts[1]) if len(parts) > 1 else 0
    second = int(parts[2]) if len(parts) > 2 else 0
    return hour, minute, second


def main(argv):
    target_text = "15:05"
    for i, arg in enumerate(argv):
        if arg == "--target" and i + 1 < len(argv):
            target_text = argv[i + 1]
        elif arg.startswith("--target="):
            target_text = arg.split("=", 1)[1]
    hour, minute, second = parse_target(target_text)
    wait_until_beijing(hour, minute, second)
    return 0   # 无论等没等，一律返回 0，让 workflow 继续跑


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))