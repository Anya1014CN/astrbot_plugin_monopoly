"""State-dependent QQ menus and cancellation race regressions."""
import asyncio
import importlib
import sys
import types
import unittest
from unittest.mock import patch

from astrbot_plugin_monopoly.engine import Game, Player
from test_main import _astrbot_stubs, OfficialContext, OfficialEvent


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.modules = ("astrbot_plugin_monopoly.main", "astrbot_plugin_monopoly.qqofficial")
        self.stubs = patch.dict(sys.modules, _astrbot_stubs())
        self.stubs.start()
        for name in self.modules:
            sys.modules.pop(name, None)
        module = importlib.import_module(self.modules[0])
        self.context = OfficialContext()
        self.plugin = module.MonopolyPlugin(self.context, {"player_count": 4})

    async def asyncTearDown(self):
        await self.plugin.terminate()
        self.stubs.stop()
        for name in self.modules:
            sys.modules.pop(name, None)

    async def command(self, text, user="open-1"):
        return [r async for r in self.plugin.monopoly(OfficialEvent(text, user))]

    def buttons(self):
        return [b for component in self.context.sent[-1][1].chain
                if hasattr(component, "buttons") for b in component.buttons]

    def labels(self):
        rows = self.context.payloads[-1].get("keyboard", {}).get("content", {}).get("rows", [])
        return {b.get("label", b.get("render_data", {}).get("label"))
                for row in rows for b in row["buttons"]}

    async def click(self, label, user="open-1"):
        button = next(b for b in self.buttons() if b.label == label)
        return await self.click_data(button.action.data, user)

    async def click_data(self, data, user="open-1"):
        event = OfficialEvent("", user, types.SimpleNamespace(action_id="monopoly:test", data=data))
        return [r async for r in self.plugin.monopoly_button(event)]

    async def test_entry_only_has_create_and_single_player_lobby_has_no_game_controls(self):
        await self.command("/大富翁")
        self.assertEqual(self.labels(), {"创建游戏"})
        await self.command("/大富翁 创建")
        self.assertEqual(self.labels(), {"加入游戏", "退出报名", "取消房间"})
        # Bare command in an existing room must show that room, not another create button.
        await self.command("/大富翁")
        self.assertEqual(self.labels(), {"加入游戏", "退出报名", "取消房间"})
        self.assertIn("仍在报名", self.context.payloads[-1]["markdown"]["content"])
        await self.command("/大富翁 加入", "open-2")
        self.assertEqual(self.labels(), {"加入游戏", "退出报名", "开始", "取消房间"})

    async def test_lobby_help_errors_and_manual_map_do_not_render_map_or_game_footer(self):
        await self.command("/大富翁 创建")
        for text in ("/大富翁 帮助", "/大富翁 购买", "/大富翁 地图"):
            before = len(self.context.material_requests)
            results = await self.command(text)
            self.assertEqual(len(results), 1)
            self.assertFalse(any(hasattr(c, "buttons") for c in results[0].chain))
            self.assertEqual(len(self.context.material_requests), before)
        self.assertIn("开局后才能查看地图", results[0])

    async def test_started_game_and_bare_command_have_game_controls_but_no_create(self):
        await self.command("/大富翁 创建")
        await self.command("/大富翁 加入", "open-2")
        await self.command("/大富翁 开始")
        self.assertEqual(self.labels(), {"状态", "地图", "结束游戏", "银行"})
        await self.command("/大富翁")
        self.assertEqual(self.labels(), {"状态", "地图", "结束游戏", "银行"})
        result = (await self.command("/大富翁 帮助"))[0]
        self.assertEqual({b.label for row in result.chain if hasattr(row, "buttons") for b in row.buttons},
                         {"状态", "地图", "结束游戏", "银行"})

    async def test_room_cancel_confirmation_only_has_relevant_actions_and_closes_room(self):
        await self.command("/大富翁 创建")
        game = self.plugin.manager.games["group-openid"]
        await self.click("取消房间")
        self.assertEqual(self.labels(), {"确认取消", "继续报名"})
        await self.click("确认取消")
        self.assertNotIn("group-openid", self.plugin.manager.games)
        self.assertEqual(game.phase, "finished")
        self.assertEqual(self.labels(), set())
        self.assertIn("报名房间已取消", self.context.payloads[-1]["markdown"]["content"])

    async def test_pending_room_cancellation_cannot_close_game_after_start(self):
        await self.command("/大富翁 创建")
        await self.command("/大富翁 加入", "open-2")
        await self.click("取消房间")
        data = next(b.action.data for b in self.buttons() if b.label == "确认取消")
        await self.command("/大富翁 开始")
        self.assertEqual(await self.click_data(data), [])
        self.assertIn("group-openid", self.plugin.manager.games)
        self.assertNotEqual(self.plugin.manager.games["group-openid"].phase, "lobby")

    async def test_manual_game_end_and_last_player_exit_leave_no_dead_footer(self):
        await self.command("/大富翁 创建")
        results = await self.command("/大富翁 退出")
        self.assertFalse(any(hasattr(c, "buttons") for c in results[0].chain))
        await self.command("/大富翁 创建")
        await self.command("/大富翁 加入", "open-2")
        await self.command("/大富翁 开始")
        game = self.plugin.manager.games["group-openid"]
        await self.click("结束游戏")
        self.assertEqual(self.labels(), {"确认结束", "继续游戏"})
        await self.click("确认结束")
        self.assertEqual(game.phase, "finished")
        self.assertEqual(self.labels(), set())
        self.assertNotIn("group-openid", self.plugin.manager.games)

    async def test_cancellation_rechecks_phase_after_waiting_for_manager_lock(self):
        await self.command("/大富翁 创建")
        game = self.plugin.manager.games["group-openid"]
        async with self.plugin.manager.lock:
            task = asyncio.create_task(self.plugin.manager.end(game.group_id, "open-1",
                                       expected_game_id=game.game_id, lobby_only=True))
            await asyncio.sleep(0)
            game.phase = "roll"
        result = await task
        self.assertIn("游戏已经开始", result)
        self.assertIs(self.plugin.manager.games[game.group_id], game)

    async def test_old_end_rechecks_game_identity_after_waiting_for_lock(self):
        await self.command("/大富翁 创建")
        old = self.plugin.manager.games["group-openid"]
        replacement = Game(old.group_id, old.io, old.settings,
                           {"open-1": Player("open-1", "房主")}, ["open-1"])
        async with self.plugin.manager.lock:
            task = asyncio.create_task(self.plugin.manager.end(old.group_id, "open-1",
                                       expected_game_id=old.game_id))
            await asyncio.sleep(0)
            self.plugin.manager.games[old.group_id] = replacement
        result = await task
        self.assertIn("已结束的对局", result)
        self.assertIs(self.plugin.manager.games[old.group_id], replacement)
        self.plugin.manager._cancel(old.phase_task)
        self.plugin.manager._cancel(old.idle_task)

    async def test_old_command_cannot_act_on_replacement_with_same_phase_token(self):
        await self.command("/大富翁 创建")
        await self.command("/大富翁 加入", "open-2")
        await self.command("/大富翁 开始")
        old = self.plugin.manager.games["group-openid"]
        user = old.current_id
        replacement = Game(old.group_id, old.io, old.settings, old.players.copy(), old.order.copy())
        replacement.phase = "manage"
        replacement.phase_token = old.phase_token
        data = {"g": old.group_id, "n": old.game_id, "t": old.phase_token,
                "op": "command", "cmd": "结束回合"}
        async with self.plugin.manager.lock:
            task = asyncio.create_task(self.click_data(data, user))
            await asyncio.sleep(0)
            self.plugin.manager.games[old.group_id] = replacement
        self.assertEqual(await task, [])
        self.assertEqual(replacement.phase, "manage")
        self.assertEqual(replacement.phase_token, old.phase_token)
        self.plugin.manager._cancel(old.phase_task)
        self.plugin.manager._cancel(old.idle_task)

    async def test_bank_button_survives_phase_change(self):
        await self.command("/大富翁 创建")
        await self.command("/大富翁 加入", "open-2")
        await self.command("/大富翁 开始")
        data = next(b.action.data for b in self.buttons() if b.label == "银行")
        game = self.plugin.manager.games["group-openid"]
        self.plugin.manager._phase(game, "manage", 60)
        self.assertEqual(await self.click_data(data, "open-2"), [])
        self.assertIn("房屋 32/32 栋", self.context.payloads[-1]["markdown"]["content"])
        self.assertIn("银行", self.labels())

    async def test_natural_finish_does_not_attach_controls_to_result(self):
        await self.command("/大富翁 创建")
        await self.command("/大富翁 加入", "open-2")
        await self.command("/大富翁 开始")
        game = self.plugin.manager.games["group-openid"]
        game.players["open-2"].bankrupt = True
        game.queued_messages = []
        await self.plugin.manager._finish(game)
        await self.plugin.manager._flush_messages(game)
        self.assertNotIn("group-openid", self.plugin.manager.games)
        self.assertEqual(self.labels(), set())
        self.assertIn("获胜者", self.context.payloads[-1]["markdown"]["content"])

    async def test_cancel_room_keeps_end_permission_and_rejects_old_game_end_control(self):
        self.plugin.config["end_whitelist"] = ["open-1"]
        await self.command("/大富翁 创建")
        self.assertEqual(await self.click("取消房间", "open-2"), [])
        game = self.plugin.manager.games["group-openid"]
        legacy = {"g": game.group_id, "n": game.game_id, "op": "confirm_end"}
        self.assertEqual(await self.click_data(legacy), [])
        self.assertIs(self.plugin.manager.games[game.group_id], game)
