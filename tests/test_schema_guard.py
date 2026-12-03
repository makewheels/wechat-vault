"""表结构守卫的比对逻辑（不碰数据库）。"""

from copy import deepcopy

import pytest

from wechat_vault import schema_guard

BASE = {
    "message/message_0.db": {
        "Msg_abc": ["local_id INTEGER", "create_time INTEGER", "message_content TEXT"],
        "Name2Id": ["rowid INTEGER", "user_name TEXT"],
    }
}


def test_相同结构不算变化():
    diff = schema_guard.compare(BASE, BASE)
    assert diff["changed"] is False
    assert schema_guard.summary_lines(diff) == []


def test_新增列要报出来():
    current = {"message/message_0.db": {
        "Msg_abc": BASE["message/message_0.db"]["Msg_abc"] + ["new_field TEXT"],
        "Name2Id": BASE["message/message_0.db"]["Name2Id"],
    }}
    diff = schema_guard.compare(BASE, current)
    assert diff["changed"] is True
    assert any("new_field" in line for line in diff["columns"])


def test_少了列也要报出来():
    current = {"message/message_0.db": {
        "Msg_abc": ["local_id INTEGER", "create_time INTEGER"],
        "Name2Id": BASE["message/message_0.db"]["Name2Id"],
    }}
    diff = schema_guard.compare(BASE, current)
    assert any("message_content" in line and "少了列" in line for line in diff["columns"])


def test_新库和新表():
    current = dict(BASE)
    current["message/message_9.db"] = {"Msg_new": ["local_id INTEGER"]}
    current["message/message_0.db"] = dict(BASE["message/message_0.db"], Msg_new=["local_id INTEGER"])
    diff = schema_guard.compare(BASE, current)
    assert any("message_9" in x for x in diff["added"])
    assert any("Msg_new" in x and "少了列" in x for x in diff["columns"])


def test_会话表消失不告警():
    current = {"message/message_0.db": {"Name2Id": BASE["message/message_0.db"]["Name2Id"]}}
    diff = schema_guard.compare(BASE, current)
    assert diff["changed"] is False


def test_固定表消失仍告警():
    current = deepcopy(BASE)
    del current["message/message_0.db"]["Name2Id"]
    diff = schema_guard.compare(BASE, current)
    assert any("Name2Id" in x and "消失" in x for x in diff["removed"])


def test_新增同结构会话表不告警():
    current = deepcopy(BASE)
    current["message/message_0.db"]["Msg_new"] = list(reversed(BASE["message/message_0.db"]["Msg_abc"]))
    assert schema_guard.compare(BASE, current)["changed"] is False


def test_字段类型变化仍告警():
    current = deepcopy(BASE)
    current["message/message_0.db"]["Msg_abc"][0] = "local_id TEXT"
    diff = schema_guard.compare(BASE, current)
    assert any("新增列 local_id TEXT" in x for x in diff["columns"])
    assert any("少了列 local_id INTEGER" in x for x in diff["columns"])


def test_新增固定表仍告警():
    current = deepcopy(BASE)
    current["message/message_0.db"]["NewTable"] = ["id INTEGER"]
    assert any("NewTable" in x for x in schema_guard.compare(BASE, current)["added"])


def test_公众号消息不混用普通消息模板():
    baseline = deepcopy(BASE)
    baseline["message/biz_message_0.db"] = {"Msg_biz": ["id INTEGER"]}
    current = deepcopy(baseline)
    current["message/biz_message_0.db"]["Msg_new"] = BASE["message/message_0.db"]["Msg_abc"]
    assert schema_guard.compare(baseline, current)["changed"] is True


@pytest.mark.parametrize("source", ["win", "mac"])
def test_两端真实基线新增会话及字段变化(source):
    baseline = schema_guard.load(source=source)
    assert baseline
    db = "message/message_2.db"
    fields = next(cols for table, cols in baseline[db].items() if table.startswith("Msg_"))
    table = "Msg_bf97ef21507bd7a4183b77c3b7847bb9"
    # 该会话已在 Mac 基线中存在；移除它以重现“新会话”的场景。
    baseline[db].pop(table, None)
    current = deepcopy(baseline)
    current[db][table] = list(fields)
    assert schema_guard.compare(baseline, current)["changed"] is False

    current[db][table].append("new_field TEXT")
    diff = schema_guard.compare(baseline, current)
    assert any(table in x and "新增列 new_field TEXT" in x for x in diff["columns"])

    current[db][table] = fields[1:]
    diff = schema_guard.compare(baseline, current)
    assert any(table in x and "少了列" in x for x in diff["columns"])


def test_摘要超长要截断():
    current = {"message/message_0.db": {f"T{i}": ["a INTEGER"] for i in range(20)}}
    diff = schema_guard.compare(BASE, current)
    lines = schema_guard.summary_lines(diff, limit=5)
    assert len(lines) == 6  # 5 条 + “另有 N 处”
    assert "另有" in lines[-1]
