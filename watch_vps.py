#!/usr/bin/env python3
"""
[INPUT]: depends on Python 3 stdlib (urllib, json, re, time, subprocess, pathlib, argparse) and macOS osascript
[OUTPUT]: polls BandwagonHost cart pages, NovixLink store pages, and public Telegram restock channels, persists state.json, triggers macOS notifications, SMTP emails, and optional Bark alerts
[POS]: standalone entry point of vps-stock-watcher; requires zero AI tokens and zero third-party packages
[PROTOCOL]: Update this header on change, then check GEMINI.md
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path

# ============================================================================
# 配置区（按需修改）
# ============================================================================

DEFAULT_INTERVAL_SEC = 120          # 默认每 120 秒轮询一次（请勿设太小，建议 >= 60s）
ALERT_COOLDOWN_SEC = 1800           # 同款告警冷却 30 分钟，防止重复刷屏
HTTP_TIMEOUT_SEC = 20

# 可选：iOS Bark 推送地址（例如 "https://api.day.app/你的Key/"），留空则仅用 Mac 桌面通知
BARK_URL = os.environ.get("VPS_BARK_URL", "").strip()

# 搬瓦工官方直查目标（无 Cloudflare 盾，秒级精准）
BWH_TARGETS = [
    {
        "id": "bwh_megabox_pro",
        "name": "搬瓦工 MegaBox-Pro ($49/年 · 2C2G/2TB/2.5G)",
        "pid": "157",
        "url": "https://bwh81.net/cart.php?a=add&pid=157",
        "coupon": "BWHCGLUKKB",
    },
    {
        "id": "bwh_biggerbox_pro",
        "name": "搬瓦工 BiggerBox-Pro ($39/年 · 1C1G/1TB/2.5G)",
        "pid": "156",
        "url": "https://bwh81.net/cart.php?a=add&pid=156",
        "coupon": "BWHCGLUKKB",
    },
]

# NovixLink 官网商品页直查目标（锁定无优化洛杉矶 Cogent 双 ISP 落地款）
NOVIXLINK_TARGETS = [
    {
        "id": "novixlink_lax_bgp_lite",
        "name": "NovixLink LAX-BGP Lite (CA$5.99≈¥29.95/月 · 洛杉矶Cogent双ISP落地)",
        "title_needle": "LAX-BGP Lite",
        "url": "https://novixlink.com/store/us-la-isp/",
        "note": "仅买月付！开机先别跑测速（保持 <10GB 享 24h 退款），先查 Spur/IPinfo 并实测 Claude 订阅页。",
    },
]

# 公开 Telegram 补货频道（官方预览页 t.me/s/，专门捕捉 DMIT EB 神机与突发新 PID）
TG_CHANNELS = [
    {"name": "dmitnews", "label": "DMIT 官方频道"},
    {"name": "bwh88", "label": "搬瓦工专属补货频道"},
    {"name": "hostmonit", "label": "HostMonit 库存监控"},
    {"name": "xbuding_vps", "label": "XBuding 实时播报"},
]

# 关注的四款传家宝匹配规则（任意一条命中即告警）
WATCH_RULES = [
    {
        "id": "dmit_eb_wee",
        "label": "DMIT LAX.EB.WEE ($39.9/年)",
        "patterns": [r"lax\.?eb\.?wee", r"eb\.?wee"],
        "buy_url": "https://www.dmit.io/cart.php?a=add&pid=188",
    },
    {
        "id": "dmit_eb_corona",
        "label": "DMIT LAX.EB.CORONA ($49.9/年)",
        "patterns": [r"lax\.?eb\.?corona", r"eb\.?corona", r"\bcorona\b"],
        "require_vendor": r"dmit",
        "buy_url": "https://www.dmit.io/cart.php?a=add&pid=218",
    },
    {
        "id": "bwh_megabox_pro",
        "label": "搬瓦工 MegaBox-Pro ($49/年)",
        "patterns": [r"megabox[\s\-_]*pro"],
        "buy_url": "https://bwh81.net/cart.php?a=add&pid=157",
    },
    {
        "id": "bwh_biggerbox_pro",
        "label": "搬瓦工 BiggerBox-Pro ($39/年)",
        "patterns": [r"biggerbox[\s\-_]*pro"],
        "buy_url": "https://bwh81.net/cart.php?a=add&pid=156",
    },
    {
        "id": "novixlink_lax_bgp_lite",
        "label": "NovixLink LAX-BGP Lite (CA$5.99≈¥29.95/月)",
        "patterns": [r"lax[\s\-_]*bgp[\s\-_]*lite", r"cogent.{0,40}5\.99", r"5\.99.{0,40}cogent"],
        "require_vendor": r"novixlink|诺联",
        "buy_url": "https://novixlink.com/store/us-la-isp/",
    },
]

# 排除明显的“已缺货/售罄”通知，避免误报
OOS_NOISE_RE = re.compile(r"(out of stock|sold out|已售罄|已缺货|无货|补货结束|已抢光)", re.I)

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "state.json"
EMAIL_CONFIG_FILE = BASE_DIR / "email_config.json"
LOG_FILE = BASE_DIR / "watcher.log"
MAX_LOG_BYTES = 512 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def trim_log_if_needed() -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_LOG_BYTES:
            data = LOG_FILE.read_bytes()[-(MAX_LOG_BYTES // 2):]
            LOG_FILE.write_bytes(data)
    except Exception:
        pass


# ============================================================================
# 基础工具：网络、状态持久化与通知
# ============================================================================

def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fetch_text(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
        return resp.status, resp.read().decode("utf-8", errors="ignore")


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"seen_tg_posts": {}, "last_alert_ts": {}}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def notify_macos(title: str, message: str, url: str = "", auto_open: bool = False) -> None:
    if sys.platform != "darwin":
        return
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')[:220]
    script = f'display notification "{safe_msg}" with title "{safe_title}" sound name "Glass"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5)
    except Exception:
        pass
    print("\a", end="", flush=True)
    if auto_open and url:
        try:
            subprocess.run(["open", url], check=False, timeout=5)
        except Exception:
            pass


def notify_bark(title: str, message: str, url: str = "") -> None:
    if not BARK_URL:
        return
    base = BARK_URL.rstrip("/")
    t = urllib.parse.quote(title, safe="")
    m = urllib.parse.quote(message[:300], safe="")
    target = f"{base}/{t}/{m}?sound=alarm"
    if url:
        target += f"&url={urllib.parse.quote(url, safe='')}"
    try:
        fetch_text(target)
    except Exception as exc:
        print(f"  [!] Bark 推送失败: {exc}")


def load_email_config() -> dict | None:
    env_user = os.environ.get("SMTP_USER", "").strip()
    env_pass = os.environ.get("SMTP_PASS", "").strip()
    env_to = os.environ.get("SMTP_TO", "").strip()
    if env_user and env_pass and env_to:
        recipients = [x.strip() for x in re.split(r"[,\s;]+", env_to) if x.strip()]
        return {
            "smtp_host": os.environ.get("SMTP_HOST", "smtp.qq.com").strip() or "smtp.qq.com",
            "smtp_port": int(os.environ.get("SMTP_PORT", "465").strip() or "465"),
            "username": env_user,
            "password": env_pass,
            "recipients": recipients,
        }
    if EMAIL_CONFIG_FILE.exists():
        return json.loads(EMAIL_CONFIG_FILE.read_text(encoding="utf-8"))
    return None


def notify_email(title: str, message: str, url: str = "") -> bool:
    try:
        cfg = load_email_config()
        if not cfg:
            print("  [!] 尚未配置 SMTP 环境变量或 email_config.json，跳过邮件发送")
            return False
        host = str(cfg.get("smtp_host", "smtp.qq.com")).strip()
        port = int(cfg.get("smtp_port", 465))
        username = str(cfg.get("username", "")).strip()
        password = str(cfg.get("password", "")).strip()
        recipients = cfg.get("recipients") or []
        if not username or not password or not recipients:
            print("  [!] 邮件配置缺少发件账号、授权码或收件人，跳过发信")
            return False

        extra_tip = ""
        if "搬瓦工" in title or "bwh81.net" in (url or ""):
            extra_tip = "搬瓦工通用优惠码: BWHCGLUKKB\n"
        elif "novixlink" in title.lower() or "novixlink.com" in (url or ""):
            extra_tip = "提示: 仅选月付！开机先别跑测速（保持 <10GB 享 24h 退款），先测 Spur/IPinfo 与 Claude 订阅页。\n"

        body = (
            f"🔥 监控到目标 VPS 补货！\n\n"
            f"时间: {now_str()}\n"
            f"项目: {title}\n"
            f"详情: {message}\n"
            f"直达链接: {url or '无'}\n"
            f"{extra_tip}"
        )
        mime = MIMEText(body, "plain", "utf-8")
        mime["From"] = formataddr((str(Header("VPS补货监控", "utf-8")), username))
        mime["To"] = ", ".join(recipients)
        mime["Subject"] = Header(f"🔥 [VPS补货] {title}", "utf-8")

        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=HTTP_TIMEOUT_SEC, context=context) as server:
                server.login(username, password)
                server.sendmail(username, recipients, mime.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=HTTP_TIMEOUT_SEC) as server:
                server.starttls(context=context)
                server.login(username, password)
                server.sendmail(username, recipients, mime.as_string())

        print(f"  [OK] 补货告警邮件已发送至 {len(recipients)} 个收件箱")
        return True
    except Exception as exc:
        print(f"  [!] 邮件发送失败: {exc}")
        return False


def trigger_alert(state: dict, key: str, title: str, message: str, url: str, auto_open: bool) -> None:
    now_ts = time.time()
    last_ts = state["last_alert_ts"].get(key, 0)
    if now_ts - last_ts < ALERT_COOLDOWN_SEC:
        print(f"  [~] {title}（冷却期内跳过重复弹窗）")
        return
    state["last_alert_ts"][key] = now_ts
    print("\n" + "=" * 66)
    print(f"🔥 [{now_str()}] 发现补货: {title}")
    print(f"   详情: {message}")
    print(f"   直达: {url}")
    print("=" * 66 + "\n")
    notify_macos(title, message, url=url, auto_open=auto_open)
    notify_email(title, message, url=url)
    notify_bark(title, message, url=url)


# ============================================================================
# 引擎 1：搬瓦工官网秒级直查
# ============================================================================

def check_bwh(state: dict, auto_open: bool) -> None:
    for item in BWH_TARGETS:
        try:
            status, body = fetch_text(item["url"])
            lower = body.lower()
            is_valid_cart = "shopping cart" in lower
            is_oos = ("out of stock" in lower) or ("currently out of stock" in lower)
            has_pid = f"pid={item['pid']}" in lower

            if status == 200 and is_valid_cart and (not is_oos) and has_pid:
                msg = f"搬瓦工官网现货！优惠码: {item['coupon']}，速抢！"
                trigger_alert(state, item["id"], item["name"], msg, item["url"], auto_open)
            else:
                # 确认缺货时清除冷却，下次一有货立即弹
                state["last_alert_ts"].pop(item["id"], None)
                print(f"  [-] {item['name']}: 暂无货 (HTTP {status})")
        except Exception as exc:
            print(f"  [!] {item['name']} 检测异常: {exc}")


# ============================================================================
# 引擎 1.5：NovixLink 官网直查（按商品卡片结构化判定，中英文页面均精准）
# ============================================================================

NOVIXLINK_OOS_QTY_RE = re.compile(r"(全部售罄|售罄|已售罄|无货|out of stock|sold out)", re.I)


def parse_novixlink_card_stock(page_html: str, title_needle: str, base_url: str) -> tuple[bool | None, str, str]:
    """解析 NovixLink 商品卡片库存。返回 (in_stock_or_none, qty_label, buy_url)。"""
    cards = re.split(r'(?=<h3\s+class="package-title")', page_html)
    target_card = None
    for card in cards[1:]:
        title_m = re.search(r'<h3\s+class="package-title"[^>]*>(.*?)</h3>', card, re.S)
        if not title_m:
            continue
        card_title = html_lib.unescape(re.sub(r"<[^>]+>", "", title_m.group(1))).strip()
        if title_needle.lower() in card_title.lower():
            # 截断在下一个商品列之前，防止串读相邻卡片按钮
            target_card = card.split('<div class="col">', 1)[0]
            break

    if not target_card:
        return None, "未找到目标商品卡片", base_url

    qty_m = re.search(r'<div\s+class="package-qty"[^>]*>(.*?)</div>', target_card, re.S)
    qty_text = html_lib.unescape(re.sub(r"<[^>]+>", "", qty_m.group(1))).strip() if qty_m else ""

    btn_m = re.search(r'<a\b([^>]*)>(.*?)</a>', target_card, re.S)
    if not btn_m:
        return None, qty_text or "未找到操作按钮", base_url

    attrs = btn_m.group(1)
    href_m = re.search(r'href="([^"]+)"', attrs)
    href = html_lib.unescape(href_m.group(1)).strip() if href_m else ""
    buy_url = urllib.parse.urljoin(base_url, href) if href else base_url

    is_restock_notifier = "product_restock_notifier" in href.lower()
    is_order_btn = ("btn-order-now" in attrs.lower()) or bool(re.search(r'id="product\d+-order-button"', attrs, re.I))
    is_oos_qty = bool(qty_text and NOVIXLINK_OOS_QTY_RE.search(qty_text))

    in_stock = is_order_btn and (not is_restock_notifier) and (not is_oos_qty)
    return in_stock, qty_text or ("可下单" if in_stock else "预订补货"), buy_url


def check_novixlink(state: dict, auto_open: bool) -> None:
    for item in NOVIXLINK_TARGETS:
        try:
            status, body = fetch_text(item["url"])
            if status != 200:
                print(f"  [!] {item['name']}: 页面状态异常 (HTTP {status})")
                continue
            in_stock, qty_label, buy_url = parse_novixlink_card_stock(body, item["title_needle"], item["url"])
            if in_stock is True:
                msg = f"NovixLink 官网现货（{qty_label}）！{item['note']}"
                trigger_alert(state, item["id"], item["name"], msg, buy_url, auto_open)
            elif in_stock is False:
                state["last_alert_ts"].pop(item["id"], None)
                print(f"  [-] {item['name']}: 暂无货 ({qty_label})")
            else:
                print(f"  [!] {item['name']}: 页面解析异常 ({qty_label})")
        except Exception as exc:
            print(f"  [!] {item['name']} 检测异常: {exc}")


# ============================================================================
# 引擎 2：Telegram 公开补货频道增量检测（覆盖 DMIT EB + 突发新 PID）
# ============================================================================

def parse_tg_posts(page_html: str) -> list[tuple[int, str, str]]:
    """返回 [(post_num, post_id, clean_text), ...]，按消息编号升序。"""
    blocks = page_html.split('data-post="')
    results: list[tuple[int, str, str]] = []
    for blk in blocks[1:]:
        post_id = blk.split('"', 1)[0]
        if "/" not in post_id:
            continue
        try:
            num = int(post_id.rsplit("/", 1)[1])
        except ValueError:
            continue
        m = re.search(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', blk, re.S)
        raw = m.group(1) if m else ""
        text = re.sub(r"<br\s*/?>", " ", raw)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html_lib.unescape(re.sub(r"\s+", " ", text)).strip()
        results.append((num, post_id, text))
    results.sort(key=lambda x: x[0])
    return results


def match_watch_rule(channel_name: str, text: str) -> dict | None:
    if not text or OOS_NOISE_RE.search(text):
        return None
    for rule in WATCH_RULES:
        if "require_vendor" in rule and channel_name != "dmitnews":
            if not re.search(rule["require_vendor"], text, re.I):
                continue
        if any(re.search(pat, text, re.I) for pat in rule["patterns"]):
            return rule
    return None


def check_tg_channels(state: dict, auto_open: bool) -> None:
    seen_map = state["seen_tg_posts"]
    for ch in TG_CHANNELS:
        name = ch["name"]
        url = f"https://t.me/s/{name}"
        try:
            _, body = fetch_text(url)
            posts = parse_tg_posts(body)
            if not posts:
                print(f"  [!] {ch['label']} (@{name}): 未解析到消息")
                continue

            max_num = posts[-1][0]
            if name not in seen_map:
                # 首次运行建立基线，不拿历史旧消息误报
                seen_map[name] = max_num
                print(f"  [*] {ch['label']} (@{name}): 已初始化基线 #{max_num}（共 {len(posts)} 条）")
                continue

            prev_max = int(seen_map[name])
            new_posts = [p for p in posts if p[0] > prev_max]
            seen_map[name] = max(prev_max, max_num)

            hit_count = 0
            for num, post_id, text in new_posts:
                rule = match_watch_rule(name, text)
                if rule:
                    hit_count += 1
                    post_url = f"https://t.me/{post_id}"
                    trigger_alert(
                        state,
                        key=f"tg_{rule['id']}_{num}",
                        title=f"[{ch['label']}] {rule['label']} 疑似补货！",
                        message=text[:140],
                        url=rule["buy_url"] or post_url,
                        auto_open=auto_open,
                    )
            print(f"  [-] {ch['label']} (@{name}): 新消息 {len(new_posts)} 条，命中 {hit_count} 条 (最新 #{max_num})")
        except Exception as exc:
            print(f"  [!] {ch['label']} (@{name}) 检测异常: {exc}")


# ============================================================================
# 主入口
# ============================================================================

def run_once(auto_open: bool) -> None:
    trim_log_if_needed()
    state = load_state()
    print(f"[{now_str()}] 开始本轮库存巡检...")
    check_bwh(state, auto_open=auto_open)
    check_novixlink(state, auto_open=auto_open)
    check_tg_channels(state, auto_open=auto_open)
    save_state(state)


def main() -> int:
    parser = argparse.ArgumentParser(description="零 Token 搬瓦工 & DMIT 传家宝补货轮询脚本")
    parser.add_argument("--once", action="store_true", help="仅巡检一次后退出")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SEC, help="轮询间隔秒数（默认 120）")
    parser.add_argument("--auto-open", action="store_true", help="发现有货时自动用默认浏览器打开购买页")
    parser.add_argument("--test-notify", action="store_true", help="测试 macOS 桌面弹窗与响铃提醒")
    parser.add_argument("--test-email", action="store_true", help="立即发送测试邮件到预设的两个收件箱")
    args = parser.parse_args()

    if args.test_notify:
        notify_macos("VPS 补货监控测试", "弹窗与提示音正常！脚本运行完全不消耗任何 AI Token。")
        print("[OK] 已发送测试通知，请查看屏幕右上角。")
        return 0

    if args.test_email:
        ok = notify_email(
            "VPS 补货监控邮件测试",
            "如果你收到这封邮件，说明有货时系统会立刻发邮件提醒你（完全不消耗 AI Token）。",
            url="https://bwh81.net/cart.php?a=add&pid=157",
        )
        return 0 if ok else 1

    interval = max(60, args.interval)
    if args.once:
        run_once(auto_open=args.auto_open)
        return 0

    print(f"🚀 VPS 补货监控已启动 | 每 {interval} 秒巡检一次 | 自动开网页: {args.auto_open}")
    print("   监控目标: 搬瓦工 MegaBox/BiggerBox-Pro | DMIT LAX.EB.WEE/CORONA | NovixLink LAX-BGP Lite")
    print("   按 Ctrl+C 随时停止。\n")
    try:
        while True:
            run_once(auto_open=args.auto_open)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n已停止监控。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
