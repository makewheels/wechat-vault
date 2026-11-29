"""表结构守卫的比对逻辑（不碰数据库）。"""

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
    assert any("Msg_new" in x and "新表" in x for x in diff["added"])


def test_表消失():
    current = {"message/message_0.db": {"Name2Id": BASE["message/message_0.db"]["Name2Id"]}}
    diff = schema_guard.compare(BASE, current)
    assert any("Msg_abc" in x and "消失" in x for x in diff["removed"])


def test_摘要超长要截断():
    current = {"message/message_0.db": {f"T{i}": ["a INTEGER"] for i in range(20)}}
    diff = schema_guard.compare(BASE, current)
    lines = schema_guard.summary_lines(diff, limit=5)
    assert len(lines) == 6  # 5 条 + “另有 N 处”
    assert "另有" in lines[-1]