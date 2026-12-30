import pytest

from wechat_vault.incremental import (
    AlreadyRunning, choose_since, cloud_watermark, failure_card, single_instance, success_card)
from wechat_vault.notify import build_card

NOW = 1_800_000_000
DAY = 86400


def choose(**over):
    args = {"full": False, "since": 0, "watermark": NOW - DAY, "lookback_days": 7, "now": NOW}
    return choose_since(**{**args, **over})


def test_since_starts_at_the_watermark_minus_the_lookback():
    assert choose() == NOW - DAY - 7 * DAY


def test_full_and_explicit_since_override_the_watermark():
    assert choose(full=True) == 0
    assert choose(since=123) == 123


def test_future_watermark_is_clamped_to_now():
    assert choose(watermark=NOW + 30 * DAY) == NOW - 7 * DAY


def test_missing_watermark_requires_an_explicit_choice():
    with pytest.raises(ValueError):
        choose(watermark=0)


def test_cloud_watermark_is_per_source():
    class Store:
        def scan(self, table, **kwargs):
            assert table == "wx_sync_state"
            return iter([
                {"source_id": "win", "last_create_time": 10},
                {"source_id": "mac", "last_create_time": 99},
                {"source_id": "win", "last_create_time": 30},
                {"source_id": "win", "last_create_time": None},
            ])

    assert cloud_watermark(Store(), "win") == 30
    assert cloud_watermark(Store(), "other") == 0


def test_second_run_is_refused_while_the_first_holds_the_lock():
    with single_instance("wechat-vault-test-lock"):
        with pytest.raises(AlreadyRunning), single_instance("wechat-vault-test-lock"):
            pass
    with single_instance("wechat-vault-test-lock"):
        pass


def test_success_card_summarizes_counts_and_carries_send_time():
    summary = {
        "source": "win",
        "since": 0,
        "export": {"sessions": 63, "messages": 2310, "media_files": 247},
        "import": {"written": 6, "duplicates": 2304, "media_uploaded": 3, "media_present": 257, "media_missing": 0},
    }
    parts = success_card(summary, 84, "host1")
    assert parts["color"] == "green" and parts["title"] == "微信聊天记录｜办公 Windows｜新增 6 条"
    assert dict(parts["fields"])["新增消息"] == "6 条"
    assert dict(parts["fields"])["上传媒体"] == "3 个"
    assert "2310" not in str(parts) and "示例" not in str(parts)
    card = build_card(**parts)
    assert card["header"]["template"] == "green"
    assert card["elements"][-1]["elements"][0]["content"].startswith("发送时间（北京时间）")


def test_failure_card_is_red_and_private():
    parts = failure_card("mac", "host2", "RuntimeError boom")
    card = build_card(**parts)
    assert card["header"]["template"] == "red"
    assert parts["title"] == "微信聊天记录｜个人 Mac mini｜失败"
    assert "boom" not in str(card) and "host2" not in str(card)


@pytest.mark.parametrize("warning", ["", "media_invalid", "media_missing", "schema"])
def test_zero_writes(monkeypatch, warning):
    from wechat_vault import incremental

    sent = []
    result = dict(written=0, duplicates=100, media_missing=0, media_invalid=0)
    result[warning] = 1
    summary = dict(source="mac", since=0, export={}, **{"import": result},
                   schema={"changed": warning == "schema"})
    monkeypatch.setattr(incremental, "run", lambda args: summary)
    monkeypatch.setattr(incremental.notify, "send_card", lambda **kw: sent.append(kw))
    assert incremental.main(["--source", "mac", "--account-root", "."]) == 0
    assert len(sent) == int(bool(warning))
    if warning:
        assert sent[0]["color"] == "orange" and "个人 Mac mini" in sent[0]["title"]


def test_private_example(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    from wechat_vault import notify

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "windows"))
    from export_weflow import classify_session

    details = notify.WriteDetails(classify_session)
    msg = SimpleNamespace(talker="legacy_peer", sender="张三", is_send=False, create_time=1,
                          kind="text", text="明天开会 张三 123456")
    details.add(msg)
    details.add(SimpleNamespace(talker="abc@chatroom", kind="image", is_send=True, create_time=2))
    details.add(SimpleNamespace(talker="gh_test", kind="image", is_send=True, create_time=3))
    body = details.render()
    assert "私聊 1" in body and "群聊 1" in body and "图片 2" in body and "其他会话 1" in body
    assert "收到" in body and "08:00:01" in body and "文字" in body and "会议" in body
    assert all(s not in body for s in ("张三", "123456", "明天", "legacy_peer", "abc"))


def test_wrapper_alerts(monkeypatch):
    import json
    import runpy
    from pathlib import Path

    deploy = Path(__file__).resolve().parents[1] / "deploy"
    windows = (deploy / "run-windows.ps1").read_text()
    assert windows.index("function Send-Alert") < windows.index("if (-not $Proxies)")
    send = runpy.run_path(str(deploy / "alert.py"))["send"]
    calls = []

    def post(url, data, *args):
        calls.append(data)
        return {"tenant_access_token": "fake", "code": 0}

    monkeypatch.setitem(send.__globals__, "_post", post)
    monkeypatch.setitem(send.__globals__, "_creds", lambda: {"FEISHU_APP_ID": "", "FEISHU_CHAT_ID": ""})
    for script, device in [("run-mac.sh", "个人 Mac mini"), ("run-windows.ps1", "办公 Windows")]:
        title = f"微信聊天记录｜{device}｜失败"
        assert title in (deploy / script).read_text()
        assert send(title, "测试")
        card = json.loads(calls[-1]["content"])
        assert card["header"]["title"]["content"] == title and "北京时间" in str(card)
