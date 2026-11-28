from __future__ import annotations

import importlib
import sys
import types
import unittest
from unittest.mock import patch


def _astrbot_stubs():
    api = types.ModuleType("astrbot.api")
    star = types.ModuleType("astrbot.api.star")
    event = types.ModuleType("astrbot.api.event")
    config = types.ModuleType("astrbot.core.config.astrbot_config")

    class Star:
        def __init__(self, context):
            self.context = context

    class Filter:
        @staticmethod
        def command(name):
            return lambda handler: handler

    star.Star = Star
    star.Context = object
    event.AstrMessageEvent = object
    event.filter = Filter()
    config.AstrBotConfig = dict
    return {
        "astrbot": types.ModuleType("astrbot"),
        "astrbot.api": api,
        "astrbot.api.star": star,
        "astrbot.api.event": event,
        "astrbot.core": types.ModuleType("astrbot.core"),
        "astrbot.core.config": types.ModuleType("astrbot.core.config"),
        "astrbot.core.config.astrbot_config": config,
    }


class Bot:
    async def send_group_msg(self, **kwargs):
        return {"status": "ok", "retcode": 0}

    async def call_action(self, action, **kwargs):
        return {"data": {"card": "玩家"}}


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

    def get_sender_id(self):
        return self.sender

    def get_message_str(self):
        return self.text

    def stop_event(self):
        self.stopped = True

    def plain_result(self, text):
        return text


class EntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_trade_help_has_copyable_examples(self):
        with patch.dict(sys.modules, _astrbot_stubs()):
            sys.modules.pop("astrbot_plugin_monopoly.main", None)
            module = importlib.import_module("astrbot_plugin_monopoly.main")
            plugin = module.MonopolyPlugin(None, {})
            try:
                event = Event("/大富翁 帮助 交易")
                reply = [item async for item in plugin.monopoly(event)]
                self.assertTrue(event.stopped)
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
                self.assertIn("已有大富翁游戏", reply[0])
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
