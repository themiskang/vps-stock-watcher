#!/usr/bin/env bash
# [INPUT]: prompts user for SMTP sender, authorization code, and recipients in local terminal
# [OUTPUT]: writes chmod-600 email_config.json and sends a verification test email
# [POS]: interactive local SMTP setup helper for vps-stock-watcher
# [PROTOCOL]: Update this header on change, then check GEMINI.md

set -euo pipefail
cd "$(dirname "$0")"

echo "=== 配置 VPS 补货邮件提醒（默认使用 QQ 邮箱 SMTP 发信）==="
read -r -p "发件 QQ 邮箱: " SENDER
read -r -p "收件邮箱（多个用逗号隔开）: " RECIPIENTS
read -r -s -p "请输入 QQ 邮箱 16 位 SMTP 授权码（输入时不显示字符，粘贴后回车）: " AUTH_CODE
echo ""

if [ -z "$SENDER" ] || [ -z "$RECIPIENTS" ] || [ -z "$AUTH_CODE" ]; then
  echo "❌ 发件邮箱、收件邮箱和授权码均不能为空，已取消。"
  exit 1
fi

/opt/homebrew/bin/python3 - "$SENDER" "$RECIPIENTS" "$AUTH_CODE" <<'PY'
import json, os, re, sys
from pathlib import Path

sender = sys.argv[1].strip()
recipients = [x.strip() for x in re.split(r"[,\s;]+", sys.argv[2]) if x.strip()]
auth_code = sys.argv[3].strip()
cfg_path = Path("email_config.json")
cfg = {
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "username": sender,
    "password": auth_code,
    "recipients": recipients,
}
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
os.chmod(cfg_path, 0o600)
print(f"✅ 已安全保存到 {cfg_path.resolve()}（权限 600）")
PY

echo ""
echo "正在发送测试邮件..."
/opt/homebrew/bin/python3 watch_vps.py --test-email
