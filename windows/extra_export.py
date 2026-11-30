"""导出微信「非消息」类数据：朋友圈、收藏、表情、头像、通用设置。

消息/会话/联系人由 export_snapshot.py 负责；这个脚本补它没覆盖的库。
产出 JSONL（每行一条），可直接打包上传，也可再解析。

用法（Mac，需要 WECHAT_DB_KEY / WECHAT_DB_KEY_MAC）：
    python windows/extra_export.py --db-storage <...>/db_storage --out <目录>
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wcdb_snapshot import open_memory  # noqa: E402

DBS = {
    "sns": "sns/sns.db",
    "favorite": "favorite/favorite.db",
    "emoticon": "emoticon/emoticon.db",
    "head_image": "head_image/head_image.db",
    "general": "general/general.db",
    "bizchat": "bizchat/bizchat.db",
    "solitaire": "solitaire/solitaire.db",
}

MAX_VALUE = 4000  # 单字段截断，避免一条记录撑爆文件


def dump_db(con: sqlite3.Connection, name: str, out_dir: Path) -> dict:
    stats = {"tables": 0, "rows": 0}
    for (table,) in con.execute("select name from sqlite_master where type='table'"):
        try:
            cols = [r[1] for r in con.execute(f'pragma table_info("{table}")')]
            rows = con.execute(f'select * from "{table}"').fetchall()
        except sqlite3.Error:
            continue
        stats["tables"] += 1
        if not rows:
            continue
        path = out_dir / f"{name}__{table}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for row in rows:
                record = {}
                for col, value in zip(cols, row):
                    if isinstance(value, bytes):
                        value = f"<{len(value)}B blob>"
                    elif isinstance(value, str) and len(value) > MAX_VALUE:
                        value = value[:MAX_VALUE] + "…"
                    record[col] = value
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        stats["rows"] += len(rows)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="导出微信非消息类数据")
    parser.add_argument("--db-storage", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    root = Path(args.db_storage)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    raw_key = os.environ.get("WECHAT_DB_KEY") or os.environ.get("WECHAT_DB_KEY_MAC")
    if not raw_key:
        print("缺 WECHAT_DB_KEY / WECHAT_DB_KEY_MAC", file=sys.stderr)
        return 2
    key = bytes.fromhex(raw_key)

    total = {"tables": 0, "rows": 0}
    for name, rel in DBS.items():
        db = root / rel
        if not db.exists():
            print(f"skip {name}: 不存在")
            continue
        try:
            con, _ = open_memory(db, key)
            stats = dump_db(con, name, out)
            con.close()
        except Exception as exc:  # 单个库失败不影响其他库
            print(f"WARN {name}: {exc}")
            continue
        total["tables"] += stats["tables"]
        total["rows"] += stats["rows"]
        print(f"{name:<10} 表 {stats['tables']:>3} · 行 {stats['rows']:>6}")

    print(f"合计: 表 {total['tables']} · 行 {total['rows']} · 输出 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())