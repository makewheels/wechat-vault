"""快速读单个会话的最近消息（不导出全库）。

用法：
    sh deploy/run-mac.sh uv run python windows/wxtail.py --name 万骞奥博 --limit 20
    sh deploy/run-mac.sh uv run python windows/wxtail.py --wxid wxid_xxx --limit 20

只打开 contact.db + 命中 `Msg_<md5(wxid)>` 的那一个 message 库，秒级返回；
全量导出（export_snapshot.py）要扫 9 个库，约 2 分钟，那个只在需要归档时用。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wcdb_snapshot as ws  # noqa: E402
from export_snapshot import decode_content  # noqa: E402


def find_db_storage() -> Path:
    base = Path.home() / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"
    account = os.environ.get("WECHAT_ACCOUNT_ID")
    if account and base.exists():
        for cand in base.glob(f"{account}*/db_storage"):
            return cand
    root = ws.find_db_storage()
    if not root:
        raise SystemExit("找不到 db_storage，先确认微信已登录")
    return root


def open_db(path: Path, passphrase: bytes):
    con, _stats = ws.open_memory(path, passphrase)
    return con


def resolve_wxid(contact_con, name: str) -> list[tuple[str, str]]:
    hits = []
    for username, remark, nick in contact_con.execute(
            "select username, remark, nick_name from contact"):
        blob = f"{remark or ''}{nick or ''}"
        if name in blob:
            hits.append((username, remark or nick or username))
    return hits


def table_for(con, md5: str) -> str | None:
    row = con.execute(
        "select name from sqlite_master where type='table' and name = ?", (f"Msg_{md5}",)).fetchone()
    return row[0] if row else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", help="备注或昵称里的关键字")
    ap.add_argument("--wxid", help="直接给 wxid")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--db-storage", help="覆盖 db_storage 路径")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if not args.name and not args.wxid:
        raise SystemExit("需要 --name 或 --wxid")

    passphrase = ws.load_passphrase()
    root = Path(args.db_storage) if args.db_storage else find_db_storage()

    contact_con = open_db(root / "contact" / "contact.db", passphrase)

    if args.wxid:
        targets = [(args.wxid, args.wxid)]
    else:
        targets = resolve_wxid(contact_con, args.name)
    if not targets:
        print(json.dumps({"error": "找不到这个联系人"}, ensure_ascii=False))
        return 1
    if len(targets) > 1 and not args.json:
        print("匹配到多个联系人：", targets, file=sys.stderr)

    wxid, label = targets[0]
    md5 = hashlib.md5(wxid.encode()).hexdigest()

    for path in sorted((root / "message").glob("message_[0-9]*.db")):
        con = open_db(path, passphrase)
        table = table_for(con, md5)
        if not table:
            continue
        # Name2Id: rowid -> user_name，用来判断是不是自己发的
        names = {rowid: user for rowid, user in con.execute("select rowid, user_name from Name2Id")}
        rows = con.execute(
            f'select local_id, server_id, local_type, sort_seq, real_sender_id, create_time, '
            f'message_content, compress_content, packed_info_data from "{table}" '
            f'order by sort_seq desc limit ?', (args.limit,)).fetchall()

        my_wxid = os.environ.get("WECHAT_ACCOUNT_ID") or None
        if not my_wxid:
            # 账号目录名形如 wxid_xxx_2b0d，去掉后缀即本机 wxid
            for part in Path(args.db_storage or root).parts:
                if part.startswith("wxid_"):
                    my_wxid = part.rsplit("_", 1)[0]
                    break
        out = []
        for local_id, server_id, ltype, sort_seq, sender_id, ctime, content, compress, packed in rows:
            text = decode_content(compress) if compress else decode_content(content)
            sender = names.get(sender_id, "")
            out.append({
                "local_id": local_id,
                "type": ltype,
                "sort_seq": sort_seq,
                "sender": sender,
                "is_send": sender == my_wxid if my_wxid else None,
                "create_time": ctime,
                "text": (text or "").strip(),
                "packed": bool(packed),
            })
        if args.json:
            print(json.dumps({"wxid": wxid, "label": label, "db": path.name, "table": table,
                              "messages": out}, ensure_ascii=False))
        else:
            import datetime
            print(f"{label} ({wxid}) · {path.name}/{table} · 最近 {len(out)} 条")
            for m in reversed(out):
                ts = datetime.datetime.fromtimestamp(m["create_time"] or 0).strftime("%m-%d %H:%M")
                who = "?" if m["is_send"] is None else ("我" if m["is_send"] else "对方")
                t = m["text"].replace("\n", " ")
                if t.startswith("<"):
                    t = "[非文本消息]"
                print(f"{ts} {who}: {t[:160]}")
        return 0

    print(json.dumps({"error": f"{wxid} 的表 Msg_{md5} 没找到"}, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())