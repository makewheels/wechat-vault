"""Relay another device's sync result to Feishu from a machine that can notify.

Windows has no `lark-cli` and no `FEISHU_APP_SECRET`, so its incremental run cannot post a card
(`notify.py` falls back to `lark-cli` and silently gives up). The Mac run reads the other device's
manifest from OSS and posts the card on its behalf, so Windows needs no Feishu credentials at all.

State lives in `~/.wechat-vault/relay-state.json`: manifest key → last relayed `completed_at`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import notify
from .config import Config
from .store.oss import ObjectStore

STATE_PATH = Path.home() / ".wechat-vault" / "relay-state.json"
RELAY_LABELS = {"win": "Windows 公司电脑", "mac": "Mac Mini"}


def _log(message: str) -> None:
    print(f"[relay] {message}", flush=True)


def _load_state() -> dict[str, int]:
    try:
        data = json.loads(STATE_PATH.read_text())
        return {str(k): int(v) for k, v in data.items()}
    except Exception:
        return {}


def _save_state(state: dict[str, int]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True))


def _norm_summary(data: dict) -> dict:
    export = data.get("export") or {}
    imported = data.get("import") or {}
    return {
        "source": data.get("source") or "win",
        "since": data.get("since"),
        "export": {
            "sessions": export.get("sessions", 0),
            "messages": export.get("messages", 0),
            "media_files": export.get("media_files", 0),
        },
        "import": {
            "written": imported.get("written", 0),
            "duplicates": imported.get("duplicates", 0),
            "media_uploaded": imported.get("media_uploaded", 0),
            "media_present": imported.get("media_present", 0),
            "media_missing": imported.get("media_missing", 0),
        },
        "schema": data.get("schema") or {},
    }


def relay_pending(config: Config, current_source: str) -> int:
    """Post cards for other devices' runs that this machine has not relayed yet."""
    from .incremental import success_card  # local import keeps module deps acyclic

    oss = ObjectStore(config)
    keys = [
        obj.key
        for obj in oss.bucket.list_objects(prefix="manifests/", max_keys=1000).object_list
        if obj.key.endswith("/incremental-latest.json")
        and f"/{current_source}/" not in obj.key
    ]
    if not keys:
        return 0

    state = _load_state()
    relayed = 0
    for key in keys:
        try:
            data = json.loads(oss.bucket.get_object(key).read())
        except Exception as exc:
            _log(f"skip {key}: {type(exc).__name__}")
            continue
        stamp = int(data.get("completed_at") or 0)
        if stamp <= state.get(key, 0):
            continue
        summary = _norm_summary(data)
        label = RELAY_LABELS.get(summary["source"], summary["source"])
        seconds = int(data.get("seconds") or 0)
        card = success_card(summary, seconds, f"{label}（经 {current_source} 代发）")
        card["title"] = f"{card['title']} · 代发"
        sent = notify.send_card(**card)
        _log(f"{label} {time.strftime('%Y-%m-%d %H:%M', time.localtime(stamp))} → {'sent' if sent else 'NOT sent'}")
        if sent:
            state[key] = stamp
            relayed += 1
    if relayed:
        _save_state(state)
    return relayed