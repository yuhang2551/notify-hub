"""0.4：发送后交回 Lark 消息 id，以及读消息上的表情回应。"""
import json

import httpx
from typer.testing import CliRunner

from notify_hub import hub as hub_module
from notify_hub.channels import ChannelError, LarkChannel
from notify_hub.cli import app
from notify_hub.models import make_message

runner = CliRunner()
TOKEN_PATH = "/open-apis/auth/v3/tenant_access_token/internal"


def _item(emoji, by="user", who="ou_me", at="1765190000000"):
    return {"reaction_type": {"emoji_type": emoji}, "operator": {"operator_type": by, "operator_id": who}, "action_time": at}


def _lark(handler) -> LarkChannel:
    return LarkChannel(
        domain="https://open.larksuite.com", app_id="cli_x", app_secret="s", receive_id="oc_group",
        transport=httpx.MockTransport(handler),
    )


def test_send_returns_the_lark_message_id():
    def handler(request):
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t-1"})
        return httpx.Response(200, json={"code": 0, "data": {"message_id": "om_42"}})

    channel = _lark(handler)
    assert channel.send(make_message("面试邀请")) == "om_42"
    channel.close()


def test_reactions_are_read_page_by_page():
    seen = []

    def handler(request):
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t-1"})
        seen.append(request)
        assert request.url.path == "/open-apis/im/v1/messages/om_42/reactions"
        assert request.method == "GET" and request.headers["Authorization"] == "Bearer t-1"
        if "page_token" not in request.url.params:
            return httpx.Response(200, json={"code": 0, "data": {"items": [_item("THUMBSUP")], "has_more": True, "page_token": "p2"}})
        return httpx.Response(200, json={"code": 0, "data": {"items": [_item("OK", by="app", who="cli_x")], "has_more": False}})

    channel = _lark(handler)
    found = channel.reactions("om_42")
    channel.close()
    assert [r["emoji"] for r in found] == ["THUMBSUP", "OK"]
    assert found[0] == {"emoji": "THUMBSUP", "by": "user", "operator_id": "ou_me", "time": "1765190000000"}
    assert found[1]["by"] == "app" and len(seen) == 2


def test_missing_permission_is_reported_per_message(hub, channel):
    class Reader:
        name = "lark"

        def reactions(self, message_id):
            if message_id == "om_gone":
                raise ChannelError("读取表情回应失败：HTTP 400 code=230011 message recalled")
            return [{"emoji": "ThumbsDown", "by": "user", "operator_id": "ou_me", "time": "1"}]

        def close(self):
            pass

    hub._channel = Reader()
    result = hub.reactions(["om_ok", "om_gone", "om_ok", "not-an-id"])
    assert list(result) == ["om_ok", "om_gone", "not-an-id"]  # 重复的只读一次
    assert result["om_ok"]["reactions"][0]["emoji"] == "ThumbsDown"
    assert "recalled" in result["om_gone"]["error"] and "om_" in result["not-an-id"]["error"]


def test_console_cannot_read_reactions(monkeypatch):
    monkeypatch.setenv("NOTIFY_HUB_CHANNEL", "console")
    result = runner.invoke(app, ["reactions", "om_1"])
    assert result.exit_code == 1 and "只有 Lark 能读" in result.output


class FakeLark:
    name = "lark"

    def __init__(self):
        self.titles = []

    def send(self, msg):
        self.titles.append(msg.title)
        return "om_77"

    def reactions(self, message_id):
        if message_id == "om_bad":
            raise ChannelError("读取表情回应失败：HTTP 400 code=99991672 没有权限")
        return [{"emoji": "THUMBSUP", "by": "user", "operator_id": "ou_me", "time": "1"}]

    def close(self):
        pass


def test_send_json_prints_the_message_id(monkeypatch):
    lark = FakeLark()
    monkeypatch.setattr(hub_module, "build_channel", lambda settings: lark)
    result = runner.invoke(app, ["send", "面试邀请", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"ok": True, "message_id": "om_77", "attempts": 1}


def test_send_json_on_console_has_no_id(monkeypatch):
    monkeypatch.setenv("NOTIFY_HUB_CHANNEL", "console")
    result = runner.invoke(app, ["send", "x", "--json"])
    assert json.loads(result.output.strip().splitlines()[-1])["message_id"] is None


def test_reactions_command(monkeypatch):
    monkeypatch.setattr(hub_module, "build_channel", lambda settings: FakeLark())
    human = runner.invoke(app, ["reactions", "om_1", "om_bad"])
    assert human.exit_code == 0
    assert "om_1：THUMBSUP" in human.output and "om_bad：❌" in human.output
    as_json = runner.invoke(app, ["reactions", "om_1", "--json"])
    assert json.loads(as_json.output)["om_1"]["reactions"][0]["emoji"] == "THUMBSUP"
    all_bad = runner.invoke(app, ["reactions", "om_bad", "--json"])
    assert all_bad.exit_code == 1 and "没有权限" in all_bad.output
