from __future__ import annotations

import importlib
import sys
import types
import unittest
from dataclasses import dataclass
from enum import Enum
from unittest.mock import patch


def _astrbot_stubs():
    api = types.ModuleType("astrbot.api")
    star = types.ModuleType("astrbot.api.star")
    event = types.ModuleType("astrbot.api.event")
    components = types.ModuleType("astrbot.api.message_components")
    config = types.ModuleType("astrbot.core.config.astrbot_config")

    class Star:
        def __init__(self, context):
            self.context = context

    class Filter:
        @staticmethod
        def command(name):
            return lambda handler: handler

        @staticmethod
        def button_action(action_id=None):
            return lambda handler: handler

    @dataclass
    class MessageChain:
        chain: list
        use_markdown_: bool | None = None

    @dataclass
    class Plain:
        text: str

    @dataclass
    class At:
        qq: str

    @dataclass
    class Image:
        data: bytes

        @staticmethod
        def fromBytes(data):
            return Image(data)

    @dataclass
    class CallbackAction:
        data: dict

    @dataclass
    class Button:
        id: str
        label: str
        action: CallbackAction
        style: str = "default"

    Button.CallbackAction = CallbackAction
    class Style(str, Enum):
        DEFAULT = "default"
        PRIMARY = "primary"
        SUCCESS = "success"
        DANGER = "danger"

    Button.Style = Style

    @dataclass
    class ActionRow:
        buttons: list
        action_timeout: float | None = None

    class QQOfficialMessageEvent:
        last_chain = None
        IMAGE_FILE_TYPE = 1

        @classmethod
        async def _parse_to_qqofficial(cls, chain):
            cls.last_chain = chain
            content = "".join(
                component.text if isinstance(component, Plain)
                else f'<qqbot-at-user id="{component.qq}" />' if isinstance(component, At)
                else ""
                for component in chain.chain
            )
            return content, None, None, None, None, None, None

        @staticmethod
        def _parse_keyboard(chain):
            rows = [component for component in chain.chain if isinstance(component, ActionRow)]
            if not rows:
                return None
            return {"content": {"rows": [
                {"buttons": [{"id": button.id, "label": button.label,
                              "data": button.action.data} for button in row.buttons]}
                for row in rows
            ]}}

    @dataclass
    class MarkdownPayload:
        content: str

    qq_event = types.ModuleType("astrbot.core.platform.sources.qqofficial.qqofficial_message_event")
    qq_event.QQOfficialMessageEvent = QQOfficialMessageEvent
    botpy = types.ModuleType("botpy")
    botpy_types = types.ModuleType("botpy.types")
    botpy_message = types.ModuleType("botpy.types.message")
    botpy_message.MarkdownPayload = MarkdownPayload
    botpy_http = types.ModuleType("botpy.http")

    class Route:
        def __init__(self, method, path, **params):
            self.method = method
            self.path = path
            self.params = params

    botpy_http.Route = Route

    star.Star = Star
    star.Context = object
    event.AstrMessageEvent = object
    event.filter = Filter()
    event.MessageChain = MessageChain
    components.Plain = Plain
    components.At = At
    components.Image = Image
    components.Button = Button
    components.ActionRow = ActionRow
    config.AstrBotConfig = dict
    return {
        "astrbot": types.ModuleType("astrbot"),
        "astrbot.api": api,
        "astrbot.api.star": star,
        "astrbot.api.event": event,
        "astrbot.api.message_components": components,
        "astrbot.core": types.ModuleType("astrbot.core"),
        "astrbot.core.config": types.ModuleType("astrbot.core.config"),
        "astrbot.core.config.astrbot_config": config,
        "astrbot.core.platform": types.ModuleType("astrbot.core.platform"),
        "astrbot.core.platform.sources": types.ModuleType("astrbot.core.platform.sources"),
        "astrbot.core.platform.sources.qqofficial": types.ModuleType("astrbot.core.platform.sources.qqofficial"),
        "astrbot.core.platform.sources.qqofficial.qqofficial_message_event": qq_event,
        "botpy": botpy,
        "botpy.types": botpy_types,
        "botpy.types.message": botpy_message,
        "botpy.http": botpy_http,
    }


class Bot:
    async def send_group_msg(self, **kwargs):
        return {"status": "ok", "retcode": 0}

    async def call_action(self, action, **kwargs):
        return {"data": {"card": "玩家"}}


class ChainResult(str):
    def __new__(cls, chain):
        value = "".join(getattr(component, "text", "") for component in chain).strip()
        result = str.__new__(cls, value)
        result.chain = chain
        return result


class Event:
    def __init__(self, text, sender="1"):
        self.text = text
        self.sender = sender
        self.bot = Bot()
        self.message_obj = types.SimpleNamespace(
            self_id="99", message=[{"type": "text", "data": {"text": text}}]
        )
        self.stopped = False

    def get_group_id(self):
        return "100"

    def get_platform_name(self):
        return "aiocqhttp"

    def get_sender_name(self):
        return f"玩家{self.sender}"

    def get_sender_id(self):
        return self.sender

    def get_message_str(self):
        return self.text

    def stop_event(self):
        self.stopped = True

    def plain_result(self, text):
        return text

    def chain_result(self, chain):
        return ChainResult(chain)


class OfficialContext:
    current = None

    def __init__(self):
        self.sent = []
        self.payloads = []
        self.material_requests = []
        OfficialContext.current = self

    async def send_message(self, origin, chain):
        raise AssertionError("QQ official must send through the event bot")


class OfficialEvent(Event):
    def __init__(self, text, sender="open-1", interaction=None):
        super().__init__(text, sender)
        self.message_obj.message_id = "message-1"
        self.message_obj.raw_message = types.SimpleNamespace(content=text, event_id="event-1")
        self._interaction = interaction
        self.unified_msg_origin = "qq_official:GroupMessage:group-openid"
        self.context = OfficialContext.current
        self.bot.api = types.SimpleNamespace(post_group_message=self._post_group_message,
                                             _http=types.SimpleNamespace(request=self._material_request))

    def get_group_id(self):
        return "group-openid"

    def get_platform_name(self):
        return "qq_official"

    def get_button_interaction(self):
        return self._interaction

    async def _material_request(self, route, **kwargs):
        self.context.material_requests.append((route.method, route.path, kwargs))
        if route.path.endswith("/prepare"):
            return {"upload_id": "mock-upload", "presigned_url": "https://upload.qq.example/test"}
        if route.path.endswith("/complete"):
            return {"image_id": "mock-image", "url": "qqbot-media://image/v1/mock-token"}
        if route.method == "DELETE":
            return {}
        raise ValueError("Unexpected mock API route")

    async def _post_group_message(self, **payload):
        assert ("msg_id" in payload) != ("event_id" in payload)
        self.context.payloads.append(payload)
        if payload["msg_type"] == 7:
            self.context.sent.append((payload["group_openid"],
                                      types.SimpleNamespace(chain=[types.SimpleNamespace(data=self._image_data)])))
        else:
            parser = sys.modules["astrbot.core.platform.sources.qqofficial.qqofficial_message_event"].QQOfficialMessageEvent
            self.context.sent.append((payload["group_openid"], parser.last_chain))

    async def upload_group_and_c2c_image(self, data, file_type, *, group_openid):
        import base64
        assert file_type == 1
        assert group_openid == self.get_group_id()
        self._image_data = base64.b64decode(data)
        return {"file_info": "uploaded-image"}

    async def send(self, chain):
        self.context.sent.append(("group-openid", chain))


class EntryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import hashlib
        patcher = patch("astrbot_plugin_monopoly.qqmedia._put_image",
                        side_effect=lambda url, data: hashlib.md5(data).hexdigest())
        self.put_image = patcher.start()
        self.addCleanup(patcher.stop)

    async def test_qq_official_group_member_lookup_and_missing_name_reminder(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 3})
            try:
                created = OfficialEvent("/大富翁 创建", "open-1")
                created.get_sender_name = lambda: ""

                async def request(route):
                    self.assertEqual(route.method, "GET")
                    self.assertIn("/members/", route.path)
                    return {"member_nickname": "群昵称"}

                created.bot.api._http = types.SimpleNamespace(request=request)
                [item async for item in plugin.monopoly(created)]
                game = plugin.manager.games["group-openid"]
                self.assertEqual(game.players["open-1"].name, "群昵称")

                joined = OfficialEvent("/大富翁 加入", "open-2")
                joined.get_sender_name = lambda: ""
                [item async for item in plugin.monopoly(joined)]
                self.assertEqual(game.players["open-2"].name, "玩家2")
                self.assertIn("QQ 未提供昵称", context.payloads[-1]["markdown"]["content"])
                self.assertNotIn("玩家open-2", context.payloads[-1]["markdown"]["content"])
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_build_without_eligible_deed_replies_without_menu(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for text, sender in (("/大富翁 创建", "open-1"), ("/大富翁 加入", "open-2")):
                    [item async for item in plugin.monopoly(OfficialEvent(text, sender))]
                game = plugin.manager.games["group-openid"]
                plugin.manager._phase(game, "manage", 60)
                await game.io.group("经营操作", menu="manage")
                build = next(button for row in context.sent[-1][1].chain
                             if hasattr(row, "buttons") for button in row.buttons
                             if button.label == "私聊建房")
                sent_before = len(context.sent)
                token_before = game.phase_token
                actor = OfficialEvent("", game.current_id, types.SimpleNamespace(
                    action_id=build.id, data=build.action.data))
                replies = [item async for item in plugin.monopoly_button(actor)]
                self.assertEqual(replies, [])
                self.assertEqual(len(context.sent), sent_before + 1)
                self.assertIn("QQ 单聊发送失败", context.payloads[-1]["markdown"]["content"])
                retry = next(button for row in context.sent[-1][1].chain if hasattr(row, "buttons")
                             for button in row.buttons if button.label == "重试私聊")
                deliveries = []

                async def post(**payload):
                    deliveries.append(payload)

                for index in (1, 3):
                    game.deeds[index].owner = game.current_id
                actor = OfficialEvent("", game.current_id, types.SimpleNamespace(
                    action_id=retry.id, data=retry.action.data))
                actor.bot.api.post_c2c_message = post
                self.assertEqual([r async for r in plugin.monopoly_button(actor)], [])
                self.assertEqual(deliveries[0]["openid"], game.current_id)
                button = deliveries[0]["keyboard"]["content"]["rows"][0]["buttons"][0]
                self.assertIn("01", button["render_data"]["label"])
                action = button["action"]
                self.assertTrue(action["enter"])
                private = OfficialEvent(action["data"], game.current_id)
                private.get_group_id = lambda: ""
                self.assertEqual([r async for r in plugin.monopoly(private)], [])
                self.assertEqual(game.deeds[1].buildings, 1)
                receipt = deliveries[-1]["markdown"]["content"]
                self.assertIn("花费 ¥50", receipt)
                self.assertIn("当前余额 ¥1450", receipt)
                self.assertNotIn("/大富翁", receipt)
                self.assertEqual(game.phase_token, token_before)
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_nickname_from_raw_message_survives_create_button(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 3})
            try:
                opened = OfficialEvent("/大富翁", "open-1")
                opened.get_sender_name = lambda: ""
                opened.message_obj.raw_message.raw_data = {"author": {"member_nickname": "小明"}}
                [item async for item in plugin.monopoly(opened)]
                row = next(component for component in context.sent[-1][1].chain
                           if hasattr(component, "buttons"))
                create = row.buttons[0]
                clicked = OfficialEvent("", "open-1", types.SimpleNamespace(
                    action_id=create.id, data=create.action.data))
                clicked.get_sender_name = lambda: ""
                [item async for item in plugin.monopoly_button(clicked)]
                game = plugin.manager.games["group-openid"]
                self.assertEqual(game.players["open-1"].name, "小明")

                joined = OfficialEvent("/大富翁 加入", "open-2")
                joined.get_sender_name = lambda: ""
                joined.message_obj.raw_message.author = types.SimpleNamespace(member_nickname="小红")
                [item async for item in plugin.monopoly(joined)]
                self.assertEqual(game.players["open-2"].name, "小红")

                changed = OfficialEvent("/大富翁 昵称 红队队长", "open-2")
                changed.get_sender_name = lambda: ""
                [item async for item in plugin.monopoly(changed)]
                self.assertEqual(game.players["open-2"].name, "红队队长")
                profile = OfficialEvent("/大富翁 状态", "open-2")
                profile.message_obj.raw_message.raw_data = {"author": {"member_nickname": "小红"}}
                [item async for item in plugin.monopoly(profile)]
                self.assertEqual(game.players["open-2"].name, "红队队长")
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_entry_create_button(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                opened = OfficialEvent("/大富翁")
                replies = [item async for item in plugin.monopoly(opened)]
                self.assertEqual(replies, [])
                self.assertTrue(opened.stopped)
                self.assertEqual(plugin.manager.games, {})
                self.assertEqual(context.payloads[0]["msg_type"], 2)
                self.assertEqual(context.payloads[0]["msg_id"], "message-1")
                self.assertNotIn("event_id", context.payloads[0])
                self.assertIn("创建房间后", context.payloads[0]["markdown"]["content"])
                self.assertNotIn('<qqbot-at-user', context.payloads[0]["markdown"]["content"])
                self.assertLess(len(plugin._entry()), 160)
                self.assertIn("keyboard", context.payloads[0])
                row = next(component for component in context.sent[-1][1].chain
                           if hasattr(component, "buttons"))
                create = row.buttons[0]
                self.assertEqual(create.label, "创建游戏")
                clicked = OfficialEvent("", "open-1", types.SimpleNamespace(
                    action_id=create.id, data=create.action.data))
                self.assertEqual([item async for item in plugin.monopoly_button(clicked)], [])
                self.assertIn("group-openid", plugin.manager.games)
                self.assertEqual(context.payloads[-1]["event_id"], "event-1")
                self.assertNotIn("msg_id", context.payloads[-1])
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_entry_reports_markdown_rejection_without_text_retry(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                opened = OfficialEvent("/大富翁")

                async def reject(**payload):
                    context.payloads.append(payload)
                    raise RuntimeError("不允许发送原生 markdown")

                opened.bot.api.post_group_message = reject
                replies = [item async for item in plugin.monopoly(opened)]
                self.assertEqual(len(context.payloads), 1)
                self.assertEqual(context.payloads[0]["msg_type"], 2)
                self.assertIn("不允许发送原生 markdown", replies[0])
                self.assertEqual(plugin.manager.games, {})
                self.assertEqual(context.sent, [])
                status = [item async for item in plugin.monopoly(OfficialEvent("/大富翁 状态"))]
                self.assertEqual(status, ["本群没有进行中的大富翁游戏。"])
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_create_send_failure_reports_error_and_preserves_game(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                created = OfficialEvent("/大富翁 创建")

                async def reject(**payload):
                    context.payloads.append(payload)
                    raise RuntimeError("keyboard denied")

                created.bot.api.post_group_message = reject
                replies = [item async for item in plugin.monopoly(created)]
                self.assertEqual(len(context.payloads), 1)
                self.assertIn("keyboard", context.payloads[0])
                self.assertIn("RuntimeError: keyboard denied", replies[0])
                self.assertIn("group-openid", plugin.manager.games)
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_trade_stays_private_until_accepted(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            modules = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in modules:
                sys.modules.pop(name, None)
            module = importlib.import_module(modules[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                async def run(text, sender, private=False):
                    event = OfficialEvent("/大富翁 " + text, sender)
                    if private:
                        event.get_group_id = lambda: ""
                    return [r async for r in plugin.monopoly(event)]

                await run("创建", "open-1")
                await run("加入", "open-2")
                game = plugin.manager.games["group-openid"]
                game.order, game.turn_index = ["open-1", "open-2"], 0
                game.deeds[1].owner = "open-2"
                private_messages = []

                async def post(**payload):
                    private_messages.append(payload)

                game.io.event.bot.api.post_c2c_message = post
                before = len(context.payloads)
                await run("", "open-1", private=True)
                for label in ("交易", game.players["open-2"].name[:10], "买地", "01 地中海大道"):
                    button = next(b for row in private_messages[-1]["keyboard"]["content"]["rows"]
                                  for b in row["buttons"] if b["render_data"]["label"] == label)
                    self.assertTrue(button["action"]["enter"])
                    await run(button["action"]["data"].removeprefix("/大富翁 "), "open-1", private=True)
                price = private_messages[-1]["keyboard"]["content"]["rows"][0]["buttons"][0]["action"]
                self.assertFalse(price["enter"])
                self.assertTrue(price["data"].endswith("交易 2 买 01 "))
                await run(price["data"].removeprefix("/大富翁 ") + "60", "open-1", private=True)
                code = next(iter(game.private_trades))
                self.assertEqual(private_messages[-1]["openid"], "open-2")
                action = private_messages[-1]["keyboard"]["content"]["rows"][0]["buttons"][0]["action"]
                self.assertTrue(action["enter"])
                self.assertEqual(action["data"], "/大富翁 接受 " + code)
                self.assertEqual(len(context.payloads), before)
                await run("拒绝 " + code, "open-2", private=True)
                self.assertEqual(private_messages[-1]["openid"], "open-1")
                self.assertEqual(len(context.payloads), before)
                await run("交易 2 买 01 60", "open-1", private=True)
                code = next(iter(game.private_trades))
                await run("接受 " + code, "open-2", private=True)
                self.assertEqual(game.deeds[1].owner, "open-1")
                self.assertEqual(game.players["open-1"].cash, 1440)
                self.assertEqual(len(context.payloads), before + 1)
                self.assertIn("交易已完成", context.payloads[-1]["markdown"]["content"])
                self.assertIn("qqbot-media://", context.payloads[-1]["markdown"]["content"])
            finally:
                await plugin.terminate()
                for name in modules:
                    sys.modules.pop(name, None)

    async def test_qq_official_lobby_buttons_and_stale_clicks(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 3})
            try:
                created = OfficialEvent("/大富翁 创建")
                self.assertEqual([item async for item in plugin.monopoly(created)], [])
                self.assertTrue(created.stopped)
                game = plugin.manager.games["group-openid"]
                self.assertEqual(game.players["open-1"].name, "玩家1")
                buttons = [button for component in context.sent[-1][1].chain
                           if hasattr(component, "buttons") for button in component.buttons]
                self.assertNotIn("加入", [button.label for button in buttons])
                keyboard_rows = context.payloads[-1]["keyboard"]["content"]["rows"]
                input_button = keyboard_rows[0]["buttons"][0]
                self.assertEqual(input_button["render_data"]["label"], "加入游戏")
                self.assertEqual(input_button["action"]["type"], 2)
                self.assertEqual(input_button["action"]["data"], "/大富翁 加入")
                self.assertIs(input_button["action"]["enter"], True)
                old_join_data = {"g": "group-openid", "n": game.game_id,
                                 "t": game.phase_token, "op": "join"}
                legacy = OfficialEvent("", "open-2", types.SimpleNamespace(
                    action_id="monopoly:join_legacy", data=old_join_data))
                self.assertEqual([item async for item in plugin.monopoly_button(legacy)], [])
                self.assertEqual(len(game.players), 1)

                joined = OfficialEvent('<qqbot-at-user id="bot-openid" /> /大富翁 加入', "open-2")
                joined.get_sender_name = lambda: "小红"
                self.assertEqual([item async for item in plugin.monopoly(joined)], [])
                self.assertTrue(joined.stopped)
                self.assertEqual(len(game.players), 2)
                self.assertEqual(game.players["open-2"].name, "小红")
                from astrbot_plugin_monopoly.qqofficial import official_command_parts
                self.assertEqual(official_command_parts(OfficialEvent("<@bot-openid> /大富翁 加入"))[0],
                                 ["加入"])
                stale = OfficialEvent("", "open-3", types.SimpleNamespace(
                    action_id="monopoly:join_legacy", data={**old_join_data, "n": "old-game"}))
                self.assertEqual([item async for item in plugin.monopoly_button(stale)], [])
                self.assertEqual(len(game.players), 2)

                lobby_buttons = [button for component in context.sent[-1][1].chain
                                 if hasattr(component, "buttons") for button in component.buttons]
                start = next(button for button in lobby_buttons if button.label == "开始")
                denied = OfficialEvent("", "open-2", types.SimpleNamespace(
                    action_id=start.id, data=start.action.data))
                self.assertEqual([item async for item in plugin.monopoly_button(denied)], [])
                host = OfficialEvent("", "open-1", types.SimpleNamespace(
                    action_id=start.id, data=start.action.data))
                self.assertEqual([item async for item in plugin.monopoly_button(host)], [])
                self.assertEqual(game.phase, "roll")
                self.assertTrue(any(hasattr(component, "buttons") for _, chain in context.sent
                                    for component in chain.chain))
                expired = OfficialEvent("", "open-3", types.SimpleNamespace(
                    action_id="monopoly:join_legacy", data=old_join_data))
                self.assertEqual([item async for item in plugin.monopoly_button(expired)], [])
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_buy_button_and_one_map_image(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for text, sender in (("/大富翁 创建", "open-1"), ("/大富翁 加入", "open-2")):
                    [item async for item in plugin.monopoly(OfficialEvent(text, sender))]
                game = plugin.manager.games["group-openid"]
                self.assertEqual(game.phase, "roll")
                self.assertEqual(len(context.sent), 2)
                plugin.manager.rng = type("Dice", (), {"randint": lambda self, a, b: next(self.values),
                                                       "values": iter((1, 2))})()
                await plugin.manager._phase_timer(game, "roll", game.phase_token, 0)
                self.assertEqual(game.phase, "buy")
                self.assertEqual(len(context.sent), 3)
                update = context.payloads[-1]
                self.assertEqual(update["msg_type"], 2)
                content = update["markdown"]["content"]
                self.assertTrue(content.startswith("![大富翁 #2640px #1750px](qqbot-media://"))
                self.assertIn("合计 3", content)
                self.assertIn(f'<qqbot-at-user id="{game.current_id}" />', content)
                self.assertTrue(update["markdown"]["force_verify_image_resource"])
                self.assertIn("keyboard", update)
                self.assertEqual([p for p in context.payloads if p["msg_type"] == 7], [])
                self.assertEqual(len([r for r in context.material_requests if r[0] == "DELETE"]), 1)
                buttons = [component for _, chain in context.sent for component in chain.chain
                           if hasattr(component, "buttons")]
                self.assertTrue(all(len(row.buttons) <= 2 for row in buttons))
                buy = next(button for row in buttons for button in row.buttons if button.label == "购买地产")
                actor = OfficialEvent("", game.current_id, types.SimpleNamespace(
                    action_id=buy.id, data=buy.action.data))
                self.assertEqual([item async for item in plugin.monopoly_button(actor)], [])
                self.assertEqual(game.deeds[3].owner, game.current_id)
                button_update = context.payloads[-1]
                self.assertEqual(button_update["msg_type"], 2)
                self.assertIn("event_id", button_update)
                self.assertNotIn("msg_id", button_update)
                self.assertIn("qqbot-media://", button_update["markdown"]["content"])
                self.assertIn("keyboard", button_update)
                self.assertEqual(len(context.sent), 4)
                self.assertEqual(game.io.materials.pending_delete, set())
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_official_image_failure_reports_error_without_text_fallback(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for text, sender in (("/大富翁 创建", "open-1"), ("/大富翁 加入", "open-2")):
                    [item async for item in plugin.monopoly(OfficialEvent(text, sender))]
                game = plugin.manager.games["group-openid"]
                event = game.io.event
                calls = 0
                upload = game.io.materials.upload

                async def fail_first(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        raise RuntimeError("image upload failed")
                    return await upload(*args, **kwargs)

                game.io.materials.upload = fail_first
                plugin.manager.rng = type("Dice", (), {"randint": lambda self, a, b: next(self.values),
                                                       "values": iter((1, 2))})()
                await plugin.manager._phase_timer(game, "roll", game.phase_token, 0)
                self.assertEqual(calls, 1)
                self.assertEqual(game.phase, "buy")
                self.assertEqual(len([payload for payload in context.payloads if payload["msg_type"] == 7]), 0)
                last = context.sent[-1][1].chain
                self.assertEqual({button.label for row in last if hasattr(row, "buttons") for button in row.buttons},
                                 {"状态", "地图", "结束游戏", "银行"})
                self.assertTrue(any("image upload failed" in getattr(component, "text", "")
                                    for component in last))
                self.assertEqual(last[0].qq, game.current_id)
                self.assertEqual(len(context.sent), 3)
                self.assertFalse(any("qqbot-media://" in p.get("markdown", {}).get("content", "")
                                     for p in context.payloads))
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_markdown_resource_rejection_has_no_split_retry(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            names = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in names:
                sys.modules.pop(name, None)
            module = importlib.import_module(names[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for text, sender in (("/大富翁 创建", "open-1"), ("/大富翁 加入", "open-2")):
                    [r async for r in plugin.monopoly(OfficialEvent(text, sender))]
                game = plugin.manager.games["group-openid"]
                event = game.io.event
                original = event.bot.api.post_group_message
                rejected = []
                async def post(**payload):
                    if payload.get("markdown", {}).get("force_verify_image_resource"):
                        rejected.append(payload)
                        raise RuntimeError("QQ image resource transfer rejected")
                    await original(**payload)
                event.bot.api.post_group_message = post
                plugin.manager.rng = type("Dice", (), {"randint": lambda self, a, b: next(self.values), "values": iter((1, 2))})()
                await plugin.manager._phase_timer(game, "roll", game.phase_token, 0)
                self.assertEqual(len(rejected), 1)
                self.assertEqual(len(context.payloads), 3)
                notice = context.payloads[-1]["markdown"]["content"]
                self.assertIn("transfer rejected", notice)
                self.assertIn("qqbot-at-user", notice)
                self.assertEqual({b["label"] for row in context.payloads[-1]["keyboard"]["content"]["rows"]
                                  for b in row["buttons"]}, {"状态", "地图", "结束游戏", "银行"})
                self.assertEqual(game.io.materials.pending_delete, set())
                # A fresh /地图 retries the real current board as one Markdown, not old settlement.
                event.bot.api.post_group_message = original
                await plugin.manager.map(game.group_id, game.current_id)
                retried = context.payloads[-1]
                self.assertTrue(retried["markdown"]["force_verify_image_resource"])
                self.assertIn("qqbot-media://", retried["markdown"]["content"])
                self.assertEqual(retried["msg_type"], 2)
            finally:
                await plugin.terminate()
                for name in names:
                    sys.modules.pop(name, None)

    async def test_qq_material_upload_keeps_original_reply_reference(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            names = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in names:
                sys.modules.pop(name, None)
            module = importlib.import_module(names[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                [r async for r in plugin.monopoly(OfficialEvent("/大富翁 创建", "open-1"))]
                game = plugin.manager.games["group-openid"]
                [r async for r in plugin.monopoly(OfficialEvent("/大富翁 加入", "open-2"))]
                original_event = game.io.event
                original_event.message_obj.message_id = "original-reference"
                upload = game.io.materials.upload
                async def rebind_during_upload(*args):
                    result = await upload(*args)
                    new_event = OfficialEvent("/大富翁 状态", "open-2")
                    new_event.message_obj.message_id = "new-reference"
                    game.io.bind_event(new_event)
                    return result
                game.io.materials.upload = rebind_during_upload
                await plugin.manager.map(game.group_id, "open-1")
                self.assertEqual(context.payloads[-1]["msg_id"], "original-reference")
                self.assertEqual(game.io.materials.pending_delete, set())
            finally:
                await plugin.terminate()
                for name in names:
                    sys.modules.pop(name, None)

    async def test_common_controls_fit_all_phase_and_navigation_messages(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            names = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in names:
                sys.modules.pop(name, None)
            module = importlib.import_module(names[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                [r async for r in plugin.monopoly(OfficialEvent("/大富翁 创建", "open-1"))]
                game = plugin.manager.games["group-openid"]
                for menu in ("lobby", "roll", "buy", "auction", "manage_prompt", "debt", "manage", "trade_confirm", None):
                    game.phase = "trade" if menu == "trade_confirm" else menu or "manage"
                    game.auction_id = "test1234"
                    await game.io.group("测试", menu=menu)
                    rows = context.payloads[-1]["keyboard"]["content"]["rows"]
                    self.assertLessEqual(len(rows), 5)
                    self.assertTrue(all(len(row["buttons"]) <= 2 for row in rows))
                    labels = [b.get("label", b.get("render_data", {}).get("label"))
                              for row in rows for b in row["buttons"]]
                    if menu == "lobby":
                        self.assertTrue({"状态", "地图", "结束游戏", "银行"}.isdisjoint(labels))
                        self.assertIn("取消房间", labels)
                        self.assertNotIn("开始", labels)
                    else:
                        for label in ("状态", "地图", "结束游戏", "银行"):
                            self.assertEqual(labels.count(label), 1)
                    if menu == "auction":
                        bid = rows[0]["buttons"][0]
                        self.assertEqual(bid["render_data"]["label"], "输入出价")
                        self.assertFalse(bid["action"]["enter"])
                        self.assertEqual(bid["action"]["data"], "/大富翁 出价 test1234 ")
                        self.assertFalse(any("¥" in label for label in labels))
                # Full property pagination reserves two rows for common controls.
                game.phase = "manage"
                for deed in game.deeds.values():
                    deed.owner = "open-1"
                from astrbot_plugin_monopoly.buttons import wizard_choices
                data = {"op": "nav", "step": "deeds", "cmd": "抵押", "page": 1}
                title, choices = wizard_choices(game, "open-1", data)
                await game.io.send_options(title, choices)
                self.assertLessEqual(len(context.payloads[-1]["keyboard"]["content"]["rows"]), 5)
            finally:
                await plugin.terminate()
                for name in names:
                    sys.modules.pop(name, None)

    async def test_common_controls_survive_turn_change_but_cannot_end_new_game(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            names = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in names:
                sys.modules.pop(name, None)
            module = importlib.import_module(names[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for text, sender in (("/大富翁 创建", "open-1"), ("/大富翁 加入", "open-2")):
                    [r async for r in plugin.monopoly(OfficialEvent(text, sender))]
                game = plugin.manager.games["group-openid"]
                common = {"g": game.group_id, "n": game.game_id, "op": "confirm_end"}
                plugin.manager._phase(game, "manage", 60)
                e = OfficialEvent("", "open-1", types.SimpleNamespace(action_id="monopoly:utility", data=common))
                self.assertEqual([r async for r in plugin.monopoly_button(e)], [])
                end = next(b for row in context.sent[-1][1].chain if hasattr(row, "buttons")
                           for b in row.buttons if b.label == "确认结束")
                plugin.manager._phase(game, "roll", 2)
                confirm = OfficialEvent("", "open-1", types.SimpleNamespace(action_id=end.id, data=end.action.data))
                self.assertEqual([r async for r in plugin.monopoly_button(confirm)], [])
                self.assertNotIn(game.group_id, plugin.manager.games)
                [r async for r in plugin.monopoly(OfficialEvent("/大富翁 创建", "open-1"))]
                stale = [r async for r in plugin.monopoly_button(e)]
                self.assertEqual(stale, [])
                self.assertIn(game.group_id, plugin.manager.games)
                common["op"], common["cmd"] = "query", "状态"
                self.assertEqual([r async for r in plugin.monopoly_button(e)], [])
            finally:
                await plugin.terminate()
                for name in names:
                    sys.modules.pop(name, None)

    async def test_errors_and_help_hide_controls_when_no_game(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                sys.modules.pop(name, None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            OfficialContext()
            plugin = module.MonopolyPlugin(None, {})
            try:
                for command in ("/大富翁 购买", "/大富翁 帮助"):
                    result = [r async for r in plugin.monopoly(OfficialEvent(command, "open-1"))]
                    self.assertTrue(result[0].use_markdown_)
                    labels = {b.label for row in result[0].chain if hasattr(row, "buttons") for b in row.buttons}
                    self.assertEqual(labels, set())
            finally:
                await plugin.terminate()
                for name in ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial"):
                    sys.modules.pop(name, None)

    async def test_qq_rent_is_paid_automatically_in_landing_update(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            modules = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in modules:
                sys.modules.pop(name, None)
            module = importlib.import_module(modules[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for command, sender in (("创建", "open-1"), ("加入", "open-2")):
                    [item async for item in plugin.monopoly(OfficialEvent("/大富翁 " + command, sender))]
                game = plugin.manager.games["group-openid"]
                payer, owner = game.current_id, next(uid for uid in game.order if uid != game.current_id)
                game.deeds[3].owner = owner
                values = iter((1, 2))
                plugin.manager.rng = types.SimpleNamespace(randint=lambda a, b: next(values))
                await plugin.manager._phase_timer(game, "roll", game.phase_token, 0)
                self.assertEqual(game.phase, "manage_prompt")
                self.assertEqual(game.players[payer].cash, 1496)
                self.assertEqual(game.players[owner].cash, 1504)
                update = context.payloads[-1]
                self.assertIn("支付租金 ¥4", update["markdown"]["content"])
                labels = {button["label"] for row in update["keyboard"]["content"]["rows"]
                          for button in row["buttons"]}
                self.assertTrue({"收租", "掷骰"}.isdisjoint(labels))
                replies = [item async for item in plugin.monopoly(OfficialEvent("/大富翁 银行", payer))]
                self.assertIn("未售地产 27 块", replies[0])
                self.assertIn("房屋 32/32 栋", replies[0])
            finally:
                await plugin.terminate()
                for name in modules:
                    sys.modules.pop(name, None)

    async def test_qq_card_and_nickname_each_send_one_group_update(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            modules = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
            for name in modules:
                sys.modules.pop(name, None)
            module = importlib.import_module(modules[0])
            context = OfficialContext()
            plugin = module.MonopolyPlugin(context, {"player_count": 2})
            try:
                for command, sender in (("创建", "open-1"), ("加入", "open-2")):
                    [item async for item in plugin.monopoly(OfficialEvent("/大富翁 " + command, sender))]
                game = plugin.manager.games["group-openid"]
                game.players[game.current_id].position = 4
                game.decks["chance"] = [7]
                values = iter((1, 2))
                plugin.manager.rng = types.SimpleNamespace(randint=lambda a, b: next(values))
                before = len(context.payloads)
                await plugin.manager._phase_timer(game, "roll", game.phase_token, 0)
                self.assertEqual(len(context.payloads), before + 1)
                content = context.payloads[-1]["markdown"]["content"]
                self.assertIn("抽到机会", content)
                self.assertIn("合计 3", content)
                self.assertEqual(content.count("qqbot-media://"), 1)
                self.assertIn("keyboard", context.payloads[-1])
                event = OfficialEvent("/大富翁 昵称 地主", game.current_id)
                self.assertEqual([item async for item in plugin.monopoly(event)], [])
                self.assertEqual(len(context.payloads), before + 2)
                content = context.payloads[-1]["markdown"]["content"]
                self.assertIn("显示名已改为", content)
                self.assertIn("qqbot-media://", content)
            finally:
                await plugin.terminate()
                for name in modules:
                    sys.modules.pop(name, None)

    async def test_trade_help_has_copyable_examples(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            sys.modules.pop("astrbot_plugin_monopoly.main", None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            plugin = module.MonopolyPlugin(None, {})
            try:
                event = Event("/大富翁 帮助 交易")
                reply = [item async for item in plugin.monopoly(event)]
                self.assertTrue(event.stopped)
                self.assertFalse(hasattr(reply[0], "chain"))
                self.assertIn("/大富翁 交易 @对方 买 01 100", reply[0])
                self.assertNotIn("<索取地块或->", reply[0])
            finally:
                await plugin.terminate()
                sys.modules.pop("astrbot_plugin_monopoly.main", None)

    async def test_command_stops_propagation_with_or_without_reply(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            sys.modules.pop("astrbot_plugin_monopoly.main", None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            plugin = module.MonopolyPlugin(None, {})
            try:
                create = Event("/大富翁 创建")
                self.assertEqual([item async for item in plugin.monopoly(create)], [])
                self.assertTrue(create.stopped)

                duplicate = Event("/大富翁 创建")
                reply = [item async for item in plugin.monopoly(duplicate)]
                self.assertTrue(duplicate.stopped)
                self.assertEqual(len(reply), 1)
                self.assertIn("已有报名房间", reply[0])
            finally:
                await plugin.terminate()
                sys.modules.pop("astrbot_plugin_monopoly.main", None)

    async def test_manual_start_command_path(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            sys.modules.pop("astrbot_plugin_monopoly.main", None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            plugin = module.MonopolyPlugin(None, {"player_count": 4})
            try:
                for text, sender in (("/大富翁 创建", "1"), ("/大富翁 加入", "2"),
                                     ("/大富翁 开始", "1"), ("/大富翁 掷骰", "1")):
                    event = Event(text, sender)
                    [item async for item in plugin.monopoly(event)]
                    self.assertTrue(event.stopped)
                game = plugin.manager.games["100"]
                self.assertEqual(len(game.order), 2)
                self.assertNotEqual(game.phase, "lobby")
            finally:
                await plugin.terminate()
                sys.modules.pop("astrbot_plugin_monopoly.main", None)
