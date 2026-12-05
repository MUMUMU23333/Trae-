import argparse
import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests as std_requests
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

BASE_DIR = Path(__file__).parent.resolve()
STATE_FILE = BASE_DIR / "state" / "zhihu_monitor_state.json"

# 监控博主列表 (名称, 知乎 url_token)
BLOGGERS: List[Tuple[str, str]] = [
    ("夜色", "ye-se-87-2"),
    ("手握柔荑", "shou-wo-rou-ti"),
    ("黑化许文彪", "deng-cheng-chen-17"),
    ("炼金术士玛丽苏", "lian-jin-zhu-shi-ma-li-su"),
    ("曹多鱼", "cao-hao-peng-85"),
    ("曹多鱼(备用号)", "45-41-33-62-66"),
]

ZHIHU_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "x-requested-with": "fetch",
}

MAX_TEXT_CHARS = 4500


def load_zhihu_cookies() -> Dict[str, str]:
    """Load Zhihu cookies from ZHIHU_COOKIE env var or local cookies.json."""
    env_cookie = os.environ.get("ZHIHU_COOKIE", "").strip()
    if env_cookie:
        if env_cookie.startswith("["):
            items = json.loads(env_cookie)
            return {c["name"]: c["value"] for c in items if "name" in c and "value" in c}
        if env_cookie.startswith("{"):
            return json.loads(env_cookie)
        cookies = {}
        for part in env_cookie.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                cookies[k.strip()] = v.strip()
        return cookies

    local_cookie = BASE_DIR / "cookies.json"
    if local_cookie.exists():
        with open(local_cookie, "r", encoding="utf-8") as f:
            items = json.load(f)
        if isinstance(items, list):
            return {c["name"]: c["value"] for c in items if "name" in c and "value" in c}
        if isinstance(items, dict):
            return items
    raise RuntimeError("未找到知乎 Cookie：请设置环境变量 ZHIHU_COOKIE 或提供 cookies.json")


def load_state() -> dict:
    if STATE_FILE.exists():
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"initialized": False, "seen": {}, "last_run": ""}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state["last_run"] = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))
    ).strftime("%Y-%m-%d %H:%M:%S")
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def clean_html_to_text(html_content: str) -> str:
    """Convert Zhihu HTML into clean, readable plain text."""
    if not html_content:
        return ""
    soup = BeautifulSoup(html_content, "html.parser")
    for tag in soup(["noscript", "script", "style", "svg"]):
        tag.decompose()

    for span in soup.find_all("span", class_=re.compile(r"ztext-math")):
        formula = span.get("data-formula", "")
        if formula:
            span.replace_with(f" {formula} ")

    for bq in soup.find_all("blockquote"):
        t = bq.get_text("\n", strip=True)
        if t:
            quoted = "\n".join(f"> {line}" for line in t.splitlines())
            bq.replace_with(f"\n{quoted}\n")

    for li in soup.find_all("li"):
        t = li.get_text(" ", strip=True)
        if t:
            li.replace_with(f"- {t}\n")

    for a in soup.find_all("a"):
        text = a.get_text(strip=True)
        href = a.get("href", "")
        if text and href and not href.startswith("javascript"):
            a.replace_with(f"{text} ({href})" if href not in text else text)

    for img in soup.find_all("img"):
        src = img.get("data-original") or img.get("data-actualsrc") or img.get("src", "")
        if src and not src.startswith("data:image"):
            img.replace_with(f"\n[图片] {src}\n")
        else:
            img.decompose()

    for br in soup.find_all("br"):
        br.replace_with("\n")
    for p in soup.find_all(["p", "h1", "h2", "h3", "h4"]):
        p.insert_after("\n\n")

    text = soup.get_text()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def format_hhmm_bj(ts) -> str:
    if not ts:
        return "未知时间"
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.fromtimestamp(int(ts), tz=tz).strftime("%H:%M")


def parse_item(blogger_name: str, kind: str, item: dict) -> Optional[dict]:
    item_id = str(item.get("id", ""))
    if not item_id:
        return None

    ts = item.get("created_time") or item.get("created") or item.get("updated_time") or 0
    hhmm = format_hhmm_bj(ts)

    if kind == "articles":
        kind_label = "专栏文章"
        title = item.get("title", f"文章_{item_id}")
        url = item.get("url") or f"https://zhuanlan.zhihu.com/p/{item_id}"
        body = clean_html_to_text(item.get("content", ""))
    elif kind == "answers":
        kind_label = "知乎回答"
        q = item.get("question") or {}
        title = q.get("title", "问答")
        url = f"https://www.zhihu.com/question/{q.get('id', '')}/answer/{item_id}"
        body = clean_html_to_text(item.get("content", ""))
    elif kind == "pins":
        kind_label = "想法"
        title = ""
        url = f"https://www.zhihu.com/pin/{item_id}"
        parts = []
        content_list = item.get("content", [])
        if isinstance(content_list, list):
            for c in content_list:
                if isinstance(c, dict):
                    if c.get("type") == "text":
                        parts.append(clean_html_to_text(c.get("content", "")))
                    elif c.get("type") == "image" and c.get("url"):
                        parts.append(f"[图片] {c['url']}")
                    elif c.get("type") == "link" and c.get("url"):
                        parts.append(f"{c.get('title') or '链接'}: {c['url']}")
        origin = item.get("origin_pin")
        if isinstance(origin, dict):
            orig_author = (origin.get("author") or {}).get("name", "原博主")
            orig_parts = [
                clean_html_to_text(c.get("content", ""))
                for c in (origin.get("content") or [])
                if isinstance(c, dict) and c.get("type") == "text"
            ]
            if orig_parts:
                parts.append(f"\n[转发 @{orig_author}]\n" + "\n".join(orig_parts))
        body = "\n".join(p for p in parts if p).strip()
    else:
        return None

    if not body:
        body = (item.get("excerpt") or "").strip() or "（无正文内容，点击原文查看）"

    return {
        "uid": f"{kind}:{item_id}",
        "blogger": blogger_name,
        "kind": kind_label,
        "title": title,
        "url": url,
        "hhmm": hhmm,
        "ts": int(ts) if ts else 0,
        "body": body,
    }


def fetch_blogger_updates(
    blogger_name: str, token: str, cookies: Dict[str, str], limit: int = 5
) -> List[dict]:
    results = []
    endpoints = [
        ("answers", f"https://www.zhihu.com/api/v4/members/{token}/answers?offset=0&limit={limit}&include=data[*].content,voteup_count,comment_count,created_time,updated_time"),
        ("articles", f"https://www.zhihu.com/api/v4/members/{token}/articles?offset=0&limit={limit}&include=data[*].content,voteup_count,comment_count,created_time,updated_time"),
        ("pins", f"https://www.zhihu.com/api/v4/members/{token}/pins?offset=0&limit={limit}"),
    ]
    headers = dict(ZHIHU_HEADERS, Referer=f"https://www.zhihu.com/people/{token}")
    for kind, url in endpoints:
        try:
            resp = cffi_requests.get(
                url, headers=headers, cookies=cookies, impersonate="chrome124", timeout=15
            )
            if resp.status_code != 200:
                print(f"[!] {blogger_name} [{kind}] 请求异常: HTTP {resp.status_code}")
                continue
            data = resp.json().get("data", [])
            for item in data:
                parsed = parse_item(blogger_name, kind, item)
                if parsed:
                    results.append(parsed)
        except Exception as e:
            print(f"[!] {blogger_name} [{kind}] 抓取异常: {e}")
        time.sleep(0.4)
    results.sort(key=lambda x: x["ts"])
    return results


def make_feishu_sign(secret: str) -> Tuple[str, str]:
    ts = str(int(time.time()))
    string_to_sign = f"{ts}\n{secret}"
    hmac_code = hmac.new(
        string_to_sign.encode("utf-8"), digestmod=hashlib.sha256
    ).digest()
    sign = base64.b64encode(hmac_code).decode("utf-8")
    return ts, sign


def split_text_chunks(text: str, max_chars: int = MAX_TEXT_CHARS) -> List[str]:
    if len(text) <= max_chars:
        return [text]
    chunks = []
    current = ""
    for para in text.split("\n"):
        if len(current) + len(para) + 1 <= max_chars:
            current = f"{current}\n{para}" if current else para
        else:
            if current:
                chunks.append(current)
            if len(para) <= max_chars:
                current = para
            else:
                for i in range(0, len(para), max_chars):
                    chunks.append(para[i : i + max_chars])
                current = ""
    if current:
        chunks.append(current)
    return chunks


def send_feishu_text(webhook: str, secret: str, text: str) -> bool:
    payload: dict = {
        "msg_type": "text",
        "content": {"text": text},
    }
    if secret:
        ts, sign = make_feishu_sign(secret)
        payload["timestamp"] = ts
        payload["sign"] = sign

    resp = std_requests.post(webhook, json=payload, timeout=15)
    data = resp.json()
    if resp.status_code == 200 and data.get("code") == 0:
        return True
    print(f"[!] 飞书推送失败: HTTP {resp.status_code} | {data}")
    return False


def push_post_to_feishu(webhook: str, secret: str, post: dict) -> bool:
    title_part = f"【{post['kind']}】{post['title']}\n\n" if post["title"] else ""
    full_content = f"{title_part}{post['body']}\n\n原文：{post['url']}"
    chunks = split_text_chunks(full_content)
    total = len(chunks)
    all_ok = True
    for idx, chunk in enumerate(chunks, start=1):
        part_tag = f" ({idx}/{total})" if total > 1 else ""
        msg = f"{post['blogger']}（{post['hhmm']}）{part_tag}：\n{chunk}"
        ok = send_feishu_text(webhook, secret, msg)
        all_ok = all_ok and ok
        if idx < total:
            time.sleep(0.5)
    return all_ok


def main():
    parser = argparse.ArgumentParser(description="知乎博主更新检测 & 飞书群对话式全文推送")
    parser.add_argument("--seed", action="store_true", help="仅记录当前已有内容为已读，不推送历史旧帖")
    args = parser.parse_args()

    webhook = os.environ.get("ZHIHU_FEISHU_WEBHOOK", "").strip()
    secret = os.environ.get("ZHIHU_FEISHU_SECRET", "").strip()
    if not webhook:
        raise RuntimeError("未设置环境变量 ZHIHU_FEISHU_WEBHOOK")

    cookies = load_zhihu_cookies()
    state = load_state()
    seen: Dict[str, List[str]] = state.setdefault("seen", {})
    is_first_init = not state.get("initialized", False) or args.seed

    new_count = 0
    for blogger_name, token in BLOGGERS:
        seen_set = set(seen.get(token, []))
        updates = fetch_blogger_updates(blogger_name, token, cookies, limit=5)
        for post in updates:
            uid = post["uid"]
            if uid in seen_set:
                continue
            if is_first_init:
                seen_set.add(uid)
            else:
                print(f"[+] 发现新动态: [{blogger_name}] {post['kind']} - {post['title'] or post['hhmm']}")
                if push_post_to_feishu(webhook, secret, post):
                    seen_set.add(uid)
                    new_count += 1
                    time.sleep(0.8)
        seen[token] = sorted(seen_set)[-200:]

    state["initialized"] = True
    save_state(state)
    if is_first_init:
        print("[✓] 初始化基线完成：已记录当前最新动态，后续仅推送新增内容。")
    else:
        print(f"[✓] 本轮检测完成，共推送 {new_count} 条新动态。")


if __name__ == "__main__":
    main()
