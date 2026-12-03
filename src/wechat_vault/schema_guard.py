"""微信表结构守卫：把每次导出时读到的表结构，和仓库里的基线比对。

微信升级不会告知改了什么，改动也不一定影响归档。所以这里只做两件事：
1. 每次都把当前表结构记下来（导出阶段已经打开库，不额外解密）；
2. 和基线不一致时给出人话差异，由增量同步塞进飞书卡片，不阻塞备份。

基线文件 `schema_baseline.json` 与代码同目录，用 `--accept-schema` 更新。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BASELINE_DIR = Path(__file__).parent
BASELINE_BY_SOURCE = {"mac": "schema_baseline.json", "win": "schema_baseline-win.json"}
BASELINE_PATH = BASELINE_DIR / BASELINE_BY_SOURCE["mac"]


def baseline_path(source: str = "mac") -> Path:
    return BASELINE_DIR / BASELINE_BY_SOURCE.get(source, f"schema_baseline-{source}.json")


def load(path: Path | None = None, source: str = "mac") -> dict:
    p = path or baseline_path(source)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(schema: dict, path: Path | None = None, source: str = "mac") -> Path:
    p = path or baseline_path(source)
    p.write_text(json.dumps(schema, ensure_ascii=False, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    return p


def compare(baseline: dict, current: dict) -> dict:
    """比较字段结构；会话消息表的正常增减不算结构变化。"""
    added, removed, columns = [], [], []

    def message_family(db):
        # 普通消息和公众号消息分别比较，不混用两个表族的字段模板。
        match = re.fullmatch(r"message/((?:biz_)?message)_\d+\.db", db)
        return match.group(1) if match else None

    def is_message_table(db, table):
        return message_family(db) is not None and table.startswith("Msg_")

    def column_diff(db, table, old, new):
        for col in sorted(new - old):
            columns.append(f"{db}/{table} 新增列 {col}")
        for col in sorted(old - new):
            columns.append(f"{db}/{table} 少了列 {col}")

    message_shapes = {}
    for db, tables in baseline.items():
        for table, fields in tables.items():
            if is_message_table(db, table):
                message_shapes.setdefault(message_family(db), set()).add(frozenset(fields))

    for db, tables in sorted(current.items()):
        base_tables = baseline.get(db)
        if base_tables is None:
            added.append(f"{db}（新库）")
            continue
        for table in sorted(tables):
            if table not in base_tables:
                if is_message_table(db, table):
                    shapes = message_shapes.get(message_family(db), set())
                    new = frozenset(tables[table])
                    if new in shapes:
                        continue
                    if shapes:
                        # 新会话也要检查字段，不能直接忽略全部 Msg_*。
                        old = min(shapes, key=lambda s: (len(s ^ new), tuple(sorted(s))))
                        column_diff(db, table, old, new)
                        continue
                added.append(f"{db}/{table}（新表）")
                continue
            old = set(base_tables[table])
            new = set(tables[table])
            column_diff(db, table, old, new)
        for table in sorted(set(base_tables) - set(tables)):
            if not is_message_table(db, table):
                removed.append(f"{db}/{table}（表消失）")
    for db in sorted(set(baseline) - set(current)):
        removed.append(f"{db}（库消失）")
    changed = bool(added or removed or columns)
    return {"changed": changed, "added": added, "removed": removed, "columns": columns}


def summary_lines(diff: dict, limit: int = 8) -> list[str]:
    items = diff["added"] + diff["removed"] + diff["columns"]
    if not items:
        return []
    head = items[:limit]
    more = len(items) - len(head)
    lines = [f"- {x}" for x in head]
    if more > 0:
        lines.append(f"- …另有 {more} 处")
    return lines

def _main(argv=None):
    """给 Windows 侧用的独立入口：核对导出时生成的 schema.json。"""
    import argparse

    parser = argparse.ArgumentParser(description="核对微信表结构是否和基线一致")
    parser.add_argument("schema", type=Path, help="导出目录里的 schema.json")
    parser.add_argument("--source", default="win", choices=["mac", "win"], help="基线归属，默认 win")
    parser.add_argument("--accept", action="store_true", help="把这份结构写成新基线")
    args = parser.parse_args(argv)

    current = json.loads(args.schema.read_text(encoding="utf-8"))
    base = load(source=args.source)
    if not base:
        save(current, source=args.source)
        print(f"没有基线，已写入 {baseline_path(args.source)}")
        return 0
    diff = compare(base, current)
    if not diff["changed"]:
        print("微信表结构无变化")
        return 0
    print("微信表结构有变化：")
    for line in summary_lines(diff, limit=20):
        print(" ", line)
    if args.accept:
        save(current, source=args.source)
        print(f"基线已更新 → {baseline_path(args.source)}")
    else:
        print("确认无害后加 --accept 更新基线")
    return 1


if __name__ == "__main__":
    import sys

    sys.exit(_main())
