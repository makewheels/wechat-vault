#!/usr/bin/env python3
"""Independent failure alerting for the WeChat backup jobs.

Deliberately does NOT use Infisical: the most likely failure is that secrets
cannot be read, and an alert channel that depends on the vault cannot report it.

Credentials live in a local file (mode 0600 on macOS, user-only ACL on Windows):
  ~/.config/wechat-vault/alert.env              (macOS/Linux)
  %LOCALAPPDATA%\\wechat-vault\\alert.env      (Windows)

Usage: alert.py "标题" "正文"
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://open.feishu.cn"


def _creds() -> dict[str, str]:
    if os.environ.get("FEISHU_APP_ID") and os.environ.get("FEISHU_CHAT_ID"):
        return {k: os.environ.get(k, "") for k in ("FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_CHAT_ID")}
    candidates = [Path.home() / ".config/wechat-vault/alert.env"]
    if os.environ.get("LOCALAPPDATA"):
        candidates.insert(0, Path(os.environ["LOCALAPPDATA"]) / "wechat-vault" / "alert.env")
    for path in candidates:
        if not path.is_file():
            continue
        values: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
        if values.get("FEISHU_APP_ID") and values.get("FEISHU_CHAT_ID"):
            return values
    raise SystemExit("alert: no Feishu credentials found")


def _opener() -> urllib.request.OpenerDirector:
    """Honour a proxy from the local alert file: the Windows box cannot reach Feishu directly."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if not proxy:
        try:
            proxy = _creds().get("HTTPS_PROXY", "")
        except SystemExit:
            proxy = ""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    return urllib.request.build_opener(*handlers)


def _post(url: str, body: dict, token: str = "") -> dict:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, json.dumps(body).encode(), headers)
    with _opener().open(request, timeout=20) as response:  # noqa: S310 - fixed https endpoint
        return json.loads(response.read())


def send(title: str, body: str) -> bool:
    creds = _creds()
    token = _post(
        f"{BASE}/open-apis/auth/v3/tenant_access_token/internal",
        {"app_id": creds["FEISHU_APP_ID"], "app_secret": creds.get("FEISHU_APP_SECRET", "")},
    ).get("tenant_access_token", "")
    if not token:
        return False
    now = datetime.now(timezone(timedelta(hours=8)))
    card = {
        "config": {"wide_screen_mode": True},
        "header": {"template": "red", "title": {"tag": "plain_text", "content": title}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": f"发送时间（北京时间）{now:%Y-%m-%d %H:%M:%S}"}]},
        ],
    }
    result = _post(
        f"{BASE}/open-apis/im/v1/messages?receive_id_type=chat_id",
        {"receive_id": creds["FEISHU_CHAT_ID"], "msg_type": "interactive",
         "content": json.dumps(card, ensure_ascii=False)},
        token,
    )
    return result.get("code") == 0


if __name__ == "__main__":
    title = sys.argv[1] if len(sys.argv) > 1 else "微信备份失败"
    text = sys.argv[2] if len(sys.argv) > 2 else "未提供详情"
    ok = send(title, text)
    print("alert sent" if ok else "alert failed")
    raise SystemExit(0 if ok else 1)