"""Incremental sync: export recent messages straight from the local databases and merge them into the cloud.

Run it on a schedule. The start point comes from the cloud watermark (`wx_sync_state`) for this source,
minus a look-back window so late-downloaded media and late messages are still picked up. The merge is
idempotent: rows already stored are skipped, media is matched by sha256, and a row that already links
media (possibly from the other device) is never overwritten.

    python -m wechat_vault.incremental --account-root <...>/xwechat_files/<wxid> --source win
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import tempfile
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from . import notify, relay
from .config import Config

LOOKBACK_DAYS = 7


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_instance(name: str) -> Iterator[None]:
    handle = open(Path(tempfile.gettempdir()) / f"{name}.lock", "a+")  # noqa: SIM115
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise AlreadyRunning(name) from exc
    try:
        yield
    finally:
        handle.close()


def cloud_watermark(store, source: str) -> int:
    """Newest message time this source has imported, or 0 when it never has."""
    latest = 0
    for row in store.scan("wx_sync_state", columns=None, limit=5000):
        if row.get("source_id") == source:
            latest = max(latest, int(row.get("last_create_time") or 0))
    return latest


def choose_since(*, full: bool, since: int, watermark: int, lookback_days: int, now: int) -> int:
    """Start time for the export; 0 means everything."""
    if full:
        return 0
    if since:
        return since
    if not watermark:
        raise ValueError("this source has no sync state in the cloud yet; run once with --full or --since")
    # A clock-skewed message must not push the window past the present.
    return max(min(watermark, now) - lookback_days * 86400, 1)


def log(message: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


def run(args: argparse.Namespace) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "windows"))
    import export_snapshot as es

    from .config import Config
    from .import_staging import import_staging
    from .sources.staging import StagingPackage
    from .store.oss import ObjectStore
    from .store.tablestore import TableStore

    config = Config.from_env()
    config.require_cloud()
    store, oss = TableStore(config), ObjectStore(config)
    now = int(time.time())
    since = choose_since(
        full=args.full,
        since=args.since,
        watermark=0 if args.full or args.since else cloud_watermark(store, args.source),
        lookback_days=args.lookback_days,
        now=now,
    )
    log(f"[incremental] source={args.source} since={since or 'full'}")

    with tempfile.TemporaryDirectory(prefix="wechat-incremental-") as directory:
        out = Path(directory) / "staging"
        export = [
            "--db-storage", str(args.account_root / "db_storage"),
            "--out", str(out),
            "--source", args.source,
            "--workers", "4",
            "--ffprobe", "none",
            "--full" if not since else "--since",
        ]
        if since:
            export.append(str(since))
        if args.no_media:
            export.append("--no-media")
        if es.main(export):
            raise RuntimeError("export failed; nothing was imported")
        if es.main(["--out", str(out), "--verify", "--ffprobe", "none"]):
            raise RuntimeError("export verification failed; nothing was imported")
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        log(f"[incremental] exported {manifest['counts']}")

        from . import schema_guard

        current_schema = {}
        schema_path = out.parent / "schema.json"
        if schema_path.exists():
            current_schema = json.loads(schema_path.read_text(encoding="utf-8"))
        diff = schema_guard.compare(schema_guard.load(source=args.source), current_schema) if current_schema else {"changed": False}
        if diff["changed"]:
            log(f"[incremental] 微信表结构有变化: {len(diff['added'])} 新表/库, "
                f"{len(diff['removed'])} 消失, {len(diff['columns'])} 列变化")
            for line in schema_guard.summary_lines(diff):
                log(f"  {line}")
        else:
            log("[incremental] 微信表结构无变化")

        contacts_path = out / "contacts.jsonl"
        if contacts_path.exists() and not args.dry_run:
            contacts = [json.loads(line) for line in contacts_path.read_text(encoding="utf-8").splitlines()]
            chunks = [contacts[i : i + 100] for i in range(0, len(contacts), 100)]
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda chunk: store.put_contacts(manifest["account_id"], chunk), chunks))

        result = import_staging(
            StagingPackage(out),
            None if args.dry_run else store,
            None if args.dry_run else oss,
            config=config,
            no_media=args.no_media,
            dry_run=args.dry_run,
            workers=args.workers,
            identities_since=since or None,
            log=log,
        )
    log(f"[incremental] import result {result}")
    if result["errors"]:
        raise RuntimeError(f"{result['errors']} messages failed to import; the watermark was not advanced")
    summary = {
        "source": args.source,
        "since": since,
        "export": manifest["counts"],
        "import": result,
        "schema": diff,
        "completed_at": int(time.time()),
    }
    if not args.dry_run and current_schema:
        if diff.get("changed"):
            stamp = time.strftime("%Y%m%dT%H%M%S")
            oss.bucket.put_object(
                f"schema/{args.source}/{stamp}.json",
                json.dumps(current_schema, ensure_ascii=False, sort_keys=True).encode(),
                headers={"Content-Type": "application/json"},
            )
    if current_schema and args.accept_schema:
        path = schema_guard.save(current_schema, source=args.source)
        log(f"[incremental] 基线已更新 → {path}")
    if not args.dry_run:
        oss.bucket.put_object(
            f"manifests/{manifest['account_id']}/{args.source}/incremental-latest.json",
            json.dumps(summary).encode(),
            headers={"Content-Type": "application/json"},
        )
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account-root", type=Path, required=True, help="the account folder that holds db_storage")
    parser.add_argument("--source", required=True, choices=["win", "mac"], help="this machine's source label")
    parser.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS)
    when = parser.add_mutually_exclusive_group()
    when.add_argument("--full", action="store_true", help="export everything (the cloud still dedupes)")
    when.add_argument("--since", type=int, default=0, metavar="EPOCH", help="override the start time")
    parser.add_argument("--no-media", action="store_true", help="messages only")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--dry-run", action="store_true", help="export and verify, write nothing to the cloud")
    parser.add_argument("--no-notify-failure", action="store_true",
                        help="do not send the Feishu failure message (a retrying wrapper sends it on the last attempt)")
    parser.add_argument("--test-notify", action="store_true", help="send a test Feishu message and exit")
    parser.add_argument("--accept-schema", action="store_true",
                        help="把本次读到的微信表结构写成新基线（确认变更无害后再用）")
    return parser


SOURCE_LABELS = {"win": "Windows", "mac": "Mac"}


def success_card(summary: dict, seconds: int, host: str) -> dict:
    result, exported = summary["import"], summary["export"]
    since = time.strftime("%Y-%m-%d %H:%M", time.localtime(summary["since"])) if summary["since"] else "全量"
    return {
        "title": f"✅ 微信归档同步成功 · {SOURCE_LABELS[summary['source']]}",
        "color": "green",
        "fields": [
            ("主机", host),
            ("耗时", f"{seconds} 秒"),
            ("同步起点", since),
            ("导出会话", str(exported["sessions"])),
            ("导出消息", str(exported["messages"])),
            ("导出媒体", str(exported["media_files"])),
            ("新增消息", str(result["written"])),
            ("已存在（跳过）", str(result["duplicates"])),
            ("媒体新上传", str(result["media_uploaded"])),
            ("媒体已存在", str(result["media_present"])),
            ("微信表结构", "⚠️ 有变化" if (summary.get("schema") or {}).get("changed") else "无变化"),
        ],
        "body": _schema_body(summary) + (f"\n\n媒体缺失 {result['media_missing']} 个" if result["media_missing"] else ""),
    }


def _schema_body(summary: dict) -> str:
    from . import schema_guard

    diff = summary.get("schema") or {}
    if not diff.get("changed"):
        return ""
    lines = schema_guard.summary_lines(diff)
    return ("**微信表结构变了**（备份不受影响，但可能影响解析）\n"
            + "\n".join(lines)
            + "\n\n确认无害后运行一次 `--accept-schema` 更新基线；有影响的话要改代码。")


def failure_card(source: str, host: str, message: str) -> dict:
    return {
        "title": f"❌ 微信归档同步失败 · {SOURCE_LABELS[source]}",
        "color": "red",
        "fields": [("主机", host), ("来源", source)],
        "body": f"**错误**\n{message}\n\n详见本机日志；下次计划时间会自动重试。",
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    host = socket.gethostname()
    if args.test_notify:
        ok = notify.send_card(f"🔔 微信归档同步通知测试 · {SOURCE_LABELS[args.source]}", "blue",
                              [("主机", host), ("来源", args.source)])
        log(f"[incremental] test notification {'sent' if ok else 'NOT sent'}")
        return 0 if ok else 1
    started = time.time()
    try:
        with single_instance(f"wechat-vault-incremental-{args.source}"):
            summary = run(args)
    except AlreadyRunning:
        log("[incremental] another run is in progress; skipped")
        return 0
    except Exception as exc:
        # SDK exception bodies can carry signed request details; only our own errors are printed in full.
        detail = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else ""
        message = f"{type(exc).__name__} {detail}".rstrip()
        log(f"[incremental] FAILED: {message}")
        if not args.no_notify_failure:
            sent = notify.send_card(**failure_card(args.source, host, message))
            log(f"[incremental] failure notification {'sent' if sent else 'NOT sent'}")
        return 1
    log("[incremental] done")
    if not args.dry_run:
        sent = notify.send_card(**success_card(summary, int(time.time() - started), host))
        log(f"[incremental] success notification {'sent' if sent else 'NOT sent'}")
        try:
            relayed = relay.relay_pending(Config.from_env(), args.source)
            if relayed:
                log(f"[incremental] relayed {relayed} other-device run(s)")
        except Exception as exc:
            log(f"[incremental] relay skipped: {type(exc).__name__} {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
