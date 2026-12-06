from __future__ import annotations

import asyncio
import io
import unittest

from PIL import Image

from astrbot_plugin_monopoly.board import BOARD, BOARD_SIDE, JAIL_INDEX, RAIL_INDICES, color_group
from astrbot_plugin_monopoly.buttons import menu_choices, wizard_choices
from astrbot_plugin_monopoly.engine import GameManager, Settings, addressed_message, allowed
from astrbot_plugin_monopoly.onebot import OneBotIO, command_parts, mentioned_user
from astrbot_plugin_monopoly.render import (
    CENTER_RECT, _asset_badges, _tile_rect, render_board, render_event,
)


class FixedRandom:
    def __init__(self, dice: list[int] | None = None) -> None:
        self.dice = iter(dice or [1] * 30)
        self.rolls = 0

    def shuffle(self, values):
        return None

    def randint(self, low, high):
        self.rolls += 1
        return next(self.dice)

    def choice(self, values):
        return values[0]


class FakeIO:
    def __init__(self, *, fail_images=False) -> None:
        self.messages = []
        self.images = []
        self.batches = []
        self.events = []
        self.fail_images = fail_images

    async def group(self, message, *, menu=None):
        self.messages.append(message)
        self.events.append("text")

    async def image(self, data):
        if self.fail_images:
            raise RuntimeError("image transport failed")
        self.images.append(data)
        self.batches.append((data,))
        self.events.append("image")

    async def member_name(self, user_id):
        return f"玩家{user_id}"

    def render_board(self, game):
        return render_board(game)

    def render_event(self, title, description):
        return render_event(title, description)


class GameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = GameManager(rng=FixedRandom([1, 2] * 30))
        self.io = FakeIO()
        self.settings = Settings(player_count=2)

    async def asyncTearDown(self):
        await self.manager.shutdown()

    async def start(self, group="100", io=None):
        io = io or self.io
        self.assertEqual(await self.manager.create(group, "1", io, self.settings), "")
        self.assertEqual(await self.manager.join(group, "2"), "")
        game = self.manager.games[group]
        return game

    async def auto_roll(self, game):
        await self.manager._phase_timer(game, "roll", game.phase_token, 0)

    async def test_start_double_dice_roll_purchase_and_rent(self):
        game = await self.start()
        self.assertEqual(game.phase, "roll")
        self.assertEqual(self.io.batches, [])
        self.assertIn("尚未轮到你", await self.manager.action("100", "2", "掷骰", []))
        self.assertIn("自动掷出", await self.manager.action("100", "1", "掷骰", []))
        self.assertEqual(game.phase, "roll")
        await self.auto_roll(game)
        self.assertEqual(self.manager.rng.rolls, 2)
        self.assertTrue(self.io.images[0].startswith(b"\x89PNG"))
        self.assertEqual(self.io.batches[-1], (render_board(game),))
        self.assertEqual(game.phase, "buy")
        self.assertEqual(game.pending_tile, 3)
        self.assertIn("当前阶段", await self.manager.action("100", "1", "掷骰", []))
        self.assertEqual(await self.manager.action("100", "1", "购买", []), "")
        self.assertEqual(game.deeds[3].owner, "1")
        self.assertEqual(game.deeds[3].acquisition_price, BOARD[3].price)
        self.assertEqual(game.deeds[3].acquisition_method, "购入")
        self.assertEqual(await self.manager.action("100", "1", "结束回合", []), "")
        await self.auto_roll(game)
        self.assertEqual(game.players["2"].cash, 1496)
        self.assertEqual(game.players["1"].cash, 1444)
        self.assertEqual(game.phase, "manage_prompt")

    async def test_each_effective_change_sends_one_complete_board(self):
        game = await self.start()
        self.assertEqual(self.io.batches, [])
        count = len(self.io.batches)
        initial_board = render_board(game)
        await self.auto_roll(game)
        self.assertEqual(len(self.io.batches), count + 1)
        self.assertNotEqual(initial_board, self.io.batches[-1][0])
        self.assertEqual(len(self.io.batches[-1]), 1)
        await self.manager.action("100", "1", "购买", [])
        self.assertEqual(len(self.io.batches), count + 2)
        self.assertEqual(game.deeds[3].owner, "1")
        self.assertNotEqual(self.io.batches[-2][0], self.io.batches[-1][0])
        self.assertIn("地块不存在", await self.manager.action("100", "1", "建房", ["99"]))
        self.assertEqual(len(self.io.batches), count + 2)
        for index in color_group("brown"):
            game.deeds[index].owner = "1"
        await self.manager.action("100", "1", "建房", ["1"])
        self.assertEqual(len(self.io.batches), count + 3)
        self.assertEqual(game.deeds[1].buildings, 1)
        await self.manager.action("100", "1", "结束回合", [])
        self.assertEqual(len(self.io.batches), count + 3)
        self.assertTrue(all(item.startswith(b"\x89PNG") for item in self.io.batches[-1]))

    async def test_status_summarizes_position_cash_value_and_color_counts(self):
        game = await self.start()
        game.phase = "manage"
        game.players["1"].position = 3
        game.players["1"].cash = 1234
        for index in (1, 11, 3, 5):
            game.deeds[index].owner = "1"
        self.assertEqual(await self.manager.status("100", "2"), "")
        status = self.io.messages[-1]
        text = "".join(part["data"]["text"] for part in status if part["type"] == "text")
        self.assertIn("03 波罗的海大道（棕）", text)
        self.assertIn("\n现金 ¥1234", text)
        self.assertNotIn("｜", text)
        self.assertNotIn("|", text)
        self.assertIn("总资产 ¥", text)
        self.assertIn("地产 4 处（棕×2、粉×1、铁路×1）", text)
        self.assertNotIn("地中海大道", text)

    async def test_even_building_allows_four_houses_then_hotel(self):
        game = await self.start()
        game.phase = "manage"
        game.players["1"].cash = 5000
        group = color_group("brown")
        for index in group:
            game.deeds[index].owner = "1"
        for level in range(1, 6):
            for index in group:
                self.assertEqual(await self.manager.action("100", "1", "建房", [str(index)]), "")
                self.assertEqual(game.deeds[index].buildings, level)
        self.assertIn("不能继续建造", await self.manager.action("100", "1", "建房", [str(group[0])]))

    async def test_lobby_and_manual_end_stay_text_only(self):
        settings = Settings(player_count=4)
        await self.manager.create("600", "1", self.io, settings)
        await self.manager.join("600", "2")
        await self.manager.start("600", "1")
        self.assertEqual(self.io.batches, [])
        await self.manager.map("600")
        self.assertEqual(len(self.io.batches), 1)
        await self.manager.end("600")
        self.assertEqual(len(self.io.batches), 1)
        self.assertNotIn("600", self.manager.games)

    async def test_auction_only_refreshes_when_property_changes_owner(self):
        game = await self.start()
        await self.auto_roll(game)
        count = len(self.io.batches)
        await self.manager._phase_timer(game, "buy", game.phase_token, 0)
        self.assertEqual(game.phase, "auction")
        self.assertEqual(len(self.io.batches), count)
        status_before = render_board(game)
        await self.manager.action("100", "2", "出价", ["70"])
        self.assertEqual(len(self.io.batches), count)
        self.assertNotEqual(status_before, render_board(game))
        await self.manager.action("100", "1", "弃拍", [])
        self.assertEqual(len(self.io.batches), count + 1)
        self.assertEqual(game.deeds[3].owner, "2")
        self.assertEqual(game.deeds[3].acquisition_price, 70)
        self.assertEqual(game.deeds[3].acquisition_method, "竞拍")

    async def test_state_image_precedes_roll_and_purchase_text(self):
        game = await self.start()
        offset = len(self.io.events)
        await self.auto_roll(game)
        self.assertEqual(self.io.events[offset], "image")
        self.assertIn("text", self.io.events[offset + 1:])
        offset = len(self.io.events)
        await self.manager.action("100", "1", "购买", [])
        self.assertEqual(self.io.events[offset], "image")
        self.assertIn("text", self.io.events[offset + 1:])

    async def test_auction_and_withdrawal(self):
        game = await self.start()
        await self.auto_roll(game)
        await self.manager.action("100", "1", "放弃", [])
        self.assertEqual(game.phase, "auction")
        self.assertEqual(await self.manager.action("100", "2", "出价", ["70"]), "")
        self.assertIn("至少 ¥71", await self.manager.action("100", "1", "出价", ["70"]))
        await self.manager.action("100", "1", "弃拍", [])
        self.assertEqual(game.deeds[3].owner, "2")
        self.assertEqual(game.players["2"].cash, 1430)
        self.assertEqual(game.phase, "manage")

    async def test_build_sell_mortgage_redeem_and_trade(self):
        game = await self.start()
        for index in color_group("brown"):
            game.deeds[index].owner = "1"
        game.deeds[9].owner = "2"
        game.phase = "manage"
        self.assertEqual(await self.manager.action("100", "1", "建房", ["1"]), "")
        self.assertIn("均衡", await self.manager.action("100", "1", "建房", ["1"]))
        self.assertIn("全部建筑", await self.manager.action("100", "1", "抵押", ["3"]))
        self.assertEqual(await self.manager.action("100", "1", "卖房", ["1"]), "")
        self.assertEqual(await self.manager.action("100", "1", "抵押", ["1"]), "")
        self.assertTrue(game.deeds[1].mortgaged)
        self.assertEqual(await self.manager.action("100", "1", "赎回", ["1"]), "")
        self.assertFalse(game.deeds[1].mortgaged)
        count = len(self.io.batches)
        self.assertEqual(await self.manager.action("100", "1", "交易", ["1", "20", "9", "10"], "2"), "")
        self.assertEqual(game.phase, "trade")
        self.assertEqual(len(self.io.batches), count)
        self.assertIn("只有被邀请", await self.manager.action("100", "1", "接受", []))
        self.assertEqual(await self.manager.action("100", "2", "接受", []), "")
        self.assertEqual(len(self.io.batches), count + 1)
        self.assertEqual(game.deeds[1].owner, "2")
        self.assertEqual(game.deeds[9].owner, "1")
        self.assertEqual(game.deeds[1].acquisition_method, "换得·收差 ¥10")
        self.assertIsNone(game.deeds[1].acquisition_price)
        self.assertEqual(game.deeds[9].acquisition_method, "换得·补差 ¥10")

    async def test_trade_examples_match_the_words_players_see(self):
        cases = [
            (["买", "01", "100"], (None, 100, 1, 0)),
            (["买", "01", "出价", "100"], (None, 100, 1, 0)),
            (["卖", "01", "100"], (1, 0, None, 100)),
            (["换", "01", "09"], (1, 0, 9, 0)),
            (["换", "01", "09", "补", "100"], (1, 100, 9, 0)),
            (["换", "01", "09", "收", "100"], (1, 0, 9, 100)),
            (["索取地块", "01"], (None, 0, 1, 0)),
            (["1", "20", "9", "10"], (1, 20, 9, 10)),
        ]
        for words, expected in cases:
            with self.subTest(words=words):
                self.assertEqual(self.manager._trade_terms(words), expected)

    async def test_reported_trade_attempts_get_actionable_feedback(self):
        game = await self.start()
        game.phase = "manage"
        game.deeds[1].owner = "2"
        for words in (["<索取地块或->", "01"], ["索取地块或-", "01"],
                      ["<索取地块>", "01"]):
            reply = await self.manager.action("100", "1", "交易", words, "2")
            self.assertIn("/大富翁 交易 @对方 买 01 100", reply)
            self.assertEqual(game.phase, "manage")
        reply = await self.manager.action("100", "1", "交易", ["索取地块", "01"], "2")
        self.assertEqual(reply, "")
        self.assertEqual(game.phase, "trade")
        self.assertEqual(game.trade.take_tile, 1)
        self.assertEqual(game.deeds[1].owner, "2")
        self.assertEqual(await self.manager.action("100", "2", "接受", []), "")
        self.assertEqual(game.deeds[1].owner, "1")
        self.assertIsNone(game.deeds[1].acquisition_price)
        self.assertEqual(game.deeds[1].acquisition_method, "赠与")

    async def test_buy_trade_uses_real_ownership_and_clear_terms(self):
        game = await self.start()
        game.phase = "manage"
        game.deeds[1].owner = "2"
        reply = await self.manager.action("100", "1", "交易", ["买", "09", "100"], "2")
        self.assertIn("不属于被 @ 的玩家", reply)
        self.assertEqual(await self.manager.action("100", "1", "交易", ["买", "01", "100"], "2"), "")
        proposal = self.io.messages[-1]
        text = "".join(part["data"]["text"] for part in proposal if part["type"] == "text")
        self.assertIn("你获得：¥100", text)
        self.assertIn("你交出：地中海大道", text)
        await self.manager.action("100", "2", "接受", [])
        self.assertEqual(game.deeds[1].owner, "1")
        self.assertEqual(game.deeds[1].acquisition_price, 100)
        self.assertEqual(game.deeds[1].acquisition_method, "交易")
        self.assertEqual(game.players["1"].cash, 1400)
        self.assertEqual(game.players["2"].cash, 1600)

    async def test_jail_three_failed_rolls_then_bail(self):
        game = await self.start()
        game.players["1"].jailed = True
        game.players["1"].position = 10
        for attempt in range(2):
            await self.auto_roll(game)
            self.assertEqual(game.players["1"].jail_attempts, attempt + 1)
            game.turn_index = 0
            game.phase = "roll"
        await self.auto_roll(game)
        self.assertFalse(game.players["1"].jailed)
        self.assertEqual(game.players["1"].cash, 1450)

    async def test_doubles_release_from_jail_without_extra_turn(self):
        game = await self.start()
        game.players["1"].jailed = True
        game.players["1"].position = 10
        from astrbot_plugin_monopoly.render import _phase_status
        self.assertIn("15 秒后掷骰", _phase_status(game)[1])
        self.manager.rng = FixedRandom([3, 3])
        await self.auto_roll(game)
        self.assertEqual(self.manager.rng.rolls, 2)
        self.assertFalse(game.players["1"].jailed)
        self.assertEqual(game.players["1"].position, 16)
        game.phase = "manage"
        await self.manager.action("100", "1", "结束回合", [])
        self.assertEqual(game.current_id, "2")

    async def test_third_doubles_sends_player_to_jail_before_moving(self):
        game = await self.start()
        self.manager.rng = FixedRandom([1, 1, 2, 2, 6, 6])
        game.players["1"].position = 38
        game.deeds[6].owner = "1"
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 0)
        self.assertEqual(game.players["1"].cash, 1700)
        await self.manager.action("100", "1", "结束回合", [])
        self.assertEqual(game.current_id, "1")
        self.assertEqual(game.phase, "roll")
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 4)
        self.assertEqual(game.players["1"].cash, 1500)
        await self.manager.action("100", "1", "结束回合", [])
        await self.auto_roll(game)
        self.assertTrue(game.players["1"].jailed)
        self.assertEqual(game.players["1"].position, JAIL_INDEX)
        self.assertEqual(game.players["1"].cash, 1500)
        self.assertEqual(game.current_id, "2")

    async def test_jail_visit_and_optional_free_parking_bonus(self):
        game = await self.start()
        game.players["1"].position = 7
        game.players["2"].jailed = True
        self.manager.rng = FixedRandom([1, 2])
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 10)
        self.assertFalse(game.players["1"].jailed)
        visit = "".join(part["data"]["text"] for message in self.io.messages
                        if isinstance(message, list) for part in message if part["type"] == "text")
        self.assertIn("来到监狱探访区", visit)
        self.assertIn("你只是探访，不会入狱", visit)

        game.phase = "roll"
        game.players["1"].position = 17
        game.settings = Settings(player_count=2, free_parking_bonus=120)
        self.manager.rng = FixedRandom([1, 2])
        cash_before = game.players["1"].cash
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 20)
        self.assertEqual(game.players["1"].cash, cash_before + 120)
        all_text = "".join(part["data"]["text"] for message in self.io.messages
                           if isinstance(message, list) for part in message if part["type"] == "text")
        self.assertIn("房规奖励 ¥120", all_text)

        await self.manager.end("100")
        game = await self.start(group="200")
        game.players["1"].position = 17
        self.manager.rng = FixedRandom([1, 2])
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].cash, 1500)
        all_text = "".join(part["data"]["text"] for message in self.io.messages
                           if isinstance(message, list) for part in message if part["type"] == "text")
        self.assertIn("没有额外奖励", all_text)

        with self.assertRaisesRegex(ValueError, "免费停车奖励"):
            Settings.from_mapping({"free_parking_bonus": -1})

    async def test_forty_tile_wrap_jail_and_rail_event(self):
        game = await self.start()
        game.players["1"].position = 38
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 1)
        self.assertEqual(game.players["1"].cash, 1700)
        self.assertEqual(game.pending_tile, 1)

        game.pending_tile = None
        game.phase = "roll"
        game.players["1"].position = 30
        await self.manager._land(game, 3)
        self.assertEqual(game.players["1"].position, JAIL_INDEX)
        self.assertTrue(game.players["1"].jailed)

        game.turn_index = 0
        game.players["1"].jailed = False
        game.players["1"].position = 39
        game.phase = "roll"

        class RailRandom(FixedRandom):
            def choice(self, values):
                return next(card for card in values if card[2] == "rail")

        self.manager.rng = RailRandom()
        game.decks["chance"] = [4]
        cash_before = game.players["1"].cash
        self.assertTrue(await self.manager._event(game, "chance", 3))
        self.assertEqual(game.players["1"].position, RAIL_INDICES[0])
        self.assertEqual(game.players["1"].cash, cash_before + 200)
        self.assertEqual(game.pending_tile, RAIL_INDICES[0])

    async def test_bankruptcy_and_unbounded_rounds(self):
        game = await self.start()
        game.players["1"].cash = 0
        self.assertFalse(await self.manager._charge(game, "1", 100))
        self.assertEqual(game.phase, "debt")
        await self.manager._on_timeout(game)
        self.assertNotIn("100", self.manager.games)
        self.assertTrue(any("获胜者" in str(message) for message in self.io.messages))

        game = await self.start(group="101")
        await self.manager._next_turn(game)
        await self.manager._next_turn(game)
        self.assertIn("101", self.manager.games)
        self.assertEqual(game.round_no, 2)
        game.round_no = 15
        await self.manager._next_turn(game)
        await self.manager._next_turn(game)
        self.assertEqual(game.round_no, 16)
        self.assertIn("101", self.manager.games)
        self.assertGreaterEqual(len(self.io.images), 1)

    async def test_timeouts_and_multigroup_isolation(self):
        game = await self.start()
        other_io = FakeIO()
        self.assertIn("其他群", await self.manager.create("101", "1", other_io, Settings(player_count=2)))
        self.assertEqual(await self.manager.create("101", "3", other_io, Settings(player_count=2)), "")
        self.assertIn("其他群", await self.manager.join("101", "2"))
        self.assertEqual(await self.manager.join("101", "4"), "")
        other = self.manager.games["101"]
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 3)
        self.assertEqual(other.current_id, "3")
        await self.manager.end("100")
        self.assertIn("101", self.manager.games)
        self.assertEqual(await self.manager.create("102", "1", self.io, Settings()), "")

    async def test_event_image_and_map_are_rendered(self):
        game = await self.start()
        await self.manager._event_image(game, "机会", "获得奖金")
        self.assertTrue(self.io.images[-1].startswith(b"\x89PNG"))
        await self.manager.map("100", "2")
        self.assertEqual(len(self.io.batches[-1]), 1)

    async def test_scheduled_roll_and_lobby_inactivity_timeouts(self):
        fast = Settings(player_count=2, roll_delay_seconds=0)
        await self.manager.create("200", "1", self.io, fast)
        await self.manager.join("200", "2")
        await asyncio.sleep(0.25)
        self.assertEqual(self.manager.games["200"].players["1"].position, 3)
        self.assertEqual(self.manager.games["200"].phase, "buy")

        idle = Settings(player_count=2, inactivity_minutes=0)
        await self.manager.create("201", "3", self.io, idle)
        await asyncio.sleep(0.05)
        self.assertNotIn("201", self.manager.games)
        self.assertTrue(any("无人有效操作" in str(message) for message in self.io.messages))

    async def test_group_message_failure_preserves_game(self):
        class BrokenIO(FakeIO):
            async def group(self, message, *, menu=None):
                raise RuntimeError("send failed")

        await self.manager.create("300", "1", BrokenIO(), self.settings)
        self.assertIn("300", self.manager.games)
        self.assertEqual(self.manager.games["300"].phase, "lobby")
        self.assertIn("send failed", await self.manager.take_send_failure("300"))
        self.assertFalse(await self.manager.take_send_failure("300"))

    async def test_lobby_list_is_one_mention_per_line_and_waits_for_full_room(self):
        settings = Settings(player_count=3)
        await self.manager.create("400", "1", self.io, settings)
        await self.manager.join("400", "2")
        game = self.manager.games["400"]
        self.assertEqual(game.phase, "lobby")
        self.assertIn("仍在报名（2/3）", await self.manager.action("400", "1", "掷骰", []))
        lobby = self.io.messages[-1]
        mentions = [part["data"]["qq"] for part in lobby if part["type"] == "at"]
        self.assertIn("1", mentions)
        self.assertIn("2", mentions)
        self.assertEqual(mentions[0], "2")
        text = "".join(part["data"]["text"] for part in lobby if part["type"] == "text")
        self.assertIn("1. ", text)
        self.assertIn("2. ", text)
        await self.manager.join("400", "3")
        self.assertEqual(game.phase, "roll")
        prompt = self.io.messages[-1]
        self.assertEqual(prompt[0], {"type": "at", "data": {"qq": game.current_id}})
        await self.manager.status("400")
        self.assertGreaterEqual(sum(part["type"] == "at" for part in self.io.messages[-1]), 4)

    async def test_manual_start_requires_host_and_two_players(self):
        settings = Settings(player_count=4)
        await self.manager.create("410", "1", self.io, settings)
        self.assertIn("至少需要 2 名", await self.manager.start("410", "1"))
        await self.manager.join("410", "2")
        self.assertIn("只有房主", await self.manager.start("410", "2"))
        game = self.manager.games["410"]
        self.assertEqual(game.phase, "lobby")
        self.assertEqual(await self.manager.start("410", "1"), "")
        self.assertEqual(game.phase, "roll")
        self.assertEqual(len(game.order), 2)
        self.assertIn("已经开局", await self.manager.start("410", "1"))
        self.assertIn("房主已开始游戏", str(self.io.messages[-2]))

    async def test_host_transfer_and_concurrent_manual_start(self):
        settings = Settings(player_count=4)
        await self.manager.create("420", "1", self.io, settings)
        await self.manager.join("420", "2")
        await self.manager.join("420", "3")
        await self.manager.leave("420", "1")
        game = self.manager.games["420"]
        self.assertEqual(game.host_id, "2")
        self.assertIn("只有房主", await self.manager.start("420", "3"))
        results = await asyncio.gather(
            self.manager.start("420", "2"), self.manager.start("420", "2")
        )
        self.assertEqual(results.count(""), 1)
        self.assertEqual(game.phase, "roll")

    async def test_failed_turn_mention_does_not_remove_started_game(self):
        class Bot:
            async def send_group_msg(self, **kwargs):
                message = kwargs["message"]
                if isinstance(message, list) and any(
                    part["type"] == "text" and "轮到你" in part["data"]["text"]
                    for part in message
                ):
                    return {"status": "failed", "retcode": 100}
                if isinstance(message, str) and "[CQ:at" in message and "轮到你" in message:
                    return {"status": "failed", "retcode": 100}
                return {"status": "ok", "retcode": 0}

            async def call_action(self, action, **kwargs):
                return {"data": {"card": f"玩家{kwargs['user_id']}"}}

        io = OneBotIO(Bot(), "99", "500")
        await self.manager.create("500", "1", io, self.settings)
        await self.manager.join("500", "2")
        self.assertEqual(self.manager.games["500"].phase, "roll")
        self.assertTrue(await self.manager.take_send_failure("500"))
        await self.auto_roll(self.manager.games["500"])
        self.assertEqual(self.manager.games["500"].phase, "buy")

    async def test_manual_roll_does_not_duplicate_automatic_roll_and_image_failure(self):
        bad_io = FakeIO(fail_images=True)
        game = await self.start(io=bad_io)
        self.assertIn("发送失败", await self.manager.map("100"))
        first, second = await asyncio.gather(
            self.manager.action("100", "1", "掷骰", []),
            self.manager.action("100", "1", "掷骰", []),
        )
        self.assertIn("自动掷出", first)
        self.assertIn("自动掷出", second)
        self.assertEqual(game.players["1"].position, 0)
        await self.auto_roll(game)
        self.assertEqual(game.players["1"].position, 3)


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_onebot_combines_one_image_and_following_text(self):
        class Bot:
            def __init__(self):
                self.sent = []

            async def send_group_msg(self, **kwargs):
                self.sent.append(kwargs["message"])
                return {"status": "ok", "retcode": 0}

            async def call_action(self, action, **kwargs):
                return {"data": {"card": f"玩家{kwargs['user_id']}"}}

        bot = Bot()
        manager = GameManager(rng=FixedRandom([1, 2]))
        try:
            await manager.create("100", "1", OneBotIO(bot, "99", "100"), Settings(player_count=2))
            await manager.join("100", "2")
            game = manager.games["100"]
            before = len(bot.sent)
            await manager._phase_timer(game, "roll", game.phase_token, 0)
            self.assertEqual(len(bot.sent), before + 1)
            message = bot.sent[-1]
            self.assertEqual(message[0]["type"], "image")
            self.assertEqual(sum(segment["type"] == "image" for segment in message), 1)
            self.assertTrue(any(segment["type"] == "at" for segment in message[1:]))
            text = "".join(segment["data"]["text"] for segment in message[1:]
                           if segment["type"] == "text")
            self.assertIn("合计 3", text)
            self.assertIn("波罗的海大道（棕）", text)
        finally:
            await manager.shutdown()

    async def test_classic_board_has_fixed_prices_and_eight_color_groups(self):
        colors = {tile.color for tile in BOARD if tile.kind == "street"}
        self.assertEqual(sorted(len(color_group(color)) for color in colors),
                         [2, 2, 3, 3, 3, 3, 3, 3])
        self.assertEqual(sum(tile.purchasable for tile in BOARD), 28)
        game = GameManager()
        try:
            await game.create("a", "1", FakeIO(), Settings())
            self.assertEqual(game.games["a"].price(1), 60)
            self.assertEqual(game.games["a"].price(39), 400)
        finally:
            await game.shutdown()

    async def test_qq_trade_prices_are_user_input_not_suggestions(self):
        from astrbot_plugin_monopoly.engine import Game, Player

        game = Game("g", FakeIO(), Settings(player_count=2),
                    {"1": Player("1", "甲"), "2": Player("2", "乙")}, ["1", "2"])
        game.deeds[1].owner = "2"
        title, choices = wizard_choices(game, "1", {
            "op": "nav", "step": "price", "to": "2", "mode": "buy", "tile": 1,
        })
        self.assertIn("请输入交易金额", title)
        self.assertIn("输入金额", [choice.label for choice in choices])
        self.assertFalse(any("¥" in choice.label for choice in choices))

    async def test_build_menu_only_shows_currently_legal_properties(self):
        from astrbot_plugin_monopoly.engine import Game, Player, building_restriction

        game = Game("g", FakeIO(), Settings(player_count=2),
                    {"1": Player("1", "玩家一"), "2": Player("2", "玩家二")}, ["1", "2"])
        game.phase = "manage"
        data = {"op": "nav", "step": "deeds", "cmd": "建房"}

        def all_build_choices():
            page, result = data, set()
            while True:
                _, choices = wizard_choices(game, "1", page)
                result.update(int(c.data["args"][0]) for c in choices if c.data.get("op") == "command")
                page = next((c.data for c in choices if c.label == "下一页"), None)
                if page is None:
                    return result

        game.deeds[1].owner = "1"
        title, choices = wizard_choices(game, "1", data)
        self.assertIn("没有可建房", title)
        self.assertEqual(choices, [])

        for index in color_group("brown"):
            game.deeds[index].owner = "1"
        game.deeds[5].owner = "1"  # Railroad is owned, but cannot have houses.
        title, choices = wizard_choices(game, "1", data)
        self.assertEqual(title, "请选择要建房的地产。")
        self.assertEqual(all_build_choices(),
                         set(color_group("brown")))

        game.deeds[1].buildings = 1
        _, choices = wizard_choices(game, "1", data)
        self.assertEqual(all_build_choices(),
                         set(color_group("brown")) - {1})
        self.assertEqual(building_restriction(game, "1", 1), "同色地产须均衡建造。")

        game.deeds[3].mortgaged = True
        title, choices = wizard_choices(game, "1", data)
        self.assertIn("没有可建房", title)
        self.assertEqual(choices, [])

        game.deeds[3].mortgaged = False
        game.players["1"].cash = 0
        title, choices = wizard_choices(game, "1", data)
        self.assertIn("现金", title)
        self.assertEqual(choices, [])

        game.players["1"].cash = 1500
        for index in color_group("brown"):
            game.deeds[index].buildings = 5
        title, choices = wizard_choices(game, "1", data)
        self.assertIn("没有可建房", title)
        self.assertEqual(choices, [])

    async def test_every_text_line_is_addressed_without_replacing_player_mentions(self):
        parts = addressed_message([
            {"type": "text", "data": {"text": "第一句。\n第二句："}},
            {"type": "at", "data": {"qq": "2"}},
            {"type": "text", "data": {"text": " 已加入。"}},
        ], "1")
        mentions = [part["data"]["qq"] for part in parts if part["type"] == "at"]
        self.assertEqual(mentions, ["1", "2"])

    async def test_board_shows_deed_acquisition_with_many_deeds(self):
        from astrbot_plugin_monopoly.engine import Game, Player

        game = Game("g", FakeIO(), Settings(player_count=2),
                    {"1": Player("1", "玩家一"), "2": Player("2", "玩家二")}, ["1", "2"])
        deed = game.deeds[1]
        deed.owner = "1"
        deed.acquisition_price = 137
        deed.acquisition_method = "竞拍"

        class RecordingDraw:
            def __init__(self):
                self.labels = []

            def textbbox(self, xy, text, font):
                return (0, 0, len(text) * 12, 20)

            def text(self, xy, text, **kwargs):
                self.labels.append(text)

            def rounded_rectangle(self, *args, **kwargs):
                pass

            def rectangle(self, *args, **kwargs):
                pass

        draw = RecordingDraw()
        _asset_badges(draw, game, "1", 374, 0, 1150)
        self.assertIn("竞拍花 ¥137", draw.labels)
        deed.acquisition_method = "购入"
        draw.labels.clear()
        _asset_badges(draw, game, "1", 374, 0, 1150)
        self.assertIn("直接购入花 ¥137", draw.labels)
        deed.acquisition_method = "交易"
        deed.acquired_from = "2"
        draw.labels.clear()
        _asset_badges(draw, game, "1", 374, 0, 1150)
        self.assertIn("从2号玩家购入花 ¥137", draw.labels)
        before = render_board(game)
        for other in game.deeds.values():
            other.owner = "1"
        after = render_board(game)
        self.assertNotEqual(before, after)
        with Image.open(io.BytesIO(after)) as image:
            self.assertEqual(image.size, (2640, 1750))

    async def test_qq_keyboard_choices_cover_each_game_stage(self):
        from astrbot_plugin_monopoly.engine import Game, Player, Trade

        players = {str(i): Player(str(i), f"玩家{i}") for i in range(1, 4)}
        game = Game("group-openid", FakeIO(), Settings(player_count=3), players, list(players))
        self.assertNotIn("加入", [choice.label for choice in menu_choices(game, "lobby")])
        game.phase = "buy"
        self.assertIn("购买地产", [choice.label for choice in menu_choices(game, "buy")])
        game.phase = "auction"
        self.assertEqual([choice.label for choice in menu_choices(game, "auction")], ["弃拍"])
        game.phase = "manage"
        self.assertIn("交易", [choice.label for choice in menu_choices(game, "manage")])
        game.phase = "trade"
        game.trade = Trade("1", "2", None, 100, 1, 0)
        self.assertIn("接受交易", [choice.label for choice in menu_choices(game, "trade_confirm")])

    async def test_qq_keyboard_paginates_large_property_list(self):
        from astrbot_plugin_monopoly.engine import Game, Player

        players = {str(i): Player(str(i), f"玩家{i}") for i in (1, 2)}
        game = Game("group-openid", FakeIO(), Settings(player_count=2), players, list(players))
        game.phase = "manage"
        for deed in game.deeds.values():
            deed.owner = "2"
        first_title, first = wizard_choices(game, "1", {"op": "nav", "step": "asset", "to": "2", "mode": "buy"})
        self.assertIn("玩家2", first_title)
        shown = set()
        page = {"op": "nav", "step": "asset", "to": "2", "mode": "buy"}
        while True:
            _, choices = wizard_choices(game, "1", page)
            self.assertLessEqual(len(choices), 10)
            shown.update(choice.data["tile"] for choice in choices if choice.data.get("step") == "price")
            next_page = next((choice.data for choice in choices if choice.label == "下一页"), None)
            if next_page is None:
                break
            page = next_page
        self.assertEqual(shown, set(game.deeds))

    async def test_swap_price_menu_explains_manual_amount(self):
        from astrbot_plugin_monopoly.engine import Game, Player

        game = Game("g", FakeIO(), Settings(player_count=2),
                    {"1": Player("1", "玩家一"), "2": Player("2", "玩家二")}, ["1", "2"])
        game.deeds[1].owner = "1"
        game.deeds[9].owner = "2"
        title, choices = wizard_choices(game, "1", {
            "op": "nav", "step": "swap_price", "to": "2", "mode": "swap", "tile": 1, "take": 9,
        })
        self.assertIn("金额由你输入", title)
        self.assertIn("输入我补金额", [choice.label for choice in choices])
        self.assertFalse(any("¥" in choice.label for choice in choices))

    async def test_onebot_cq_fallback_keeps_real_mentions(self):
        class Bot:
            def __init__(self):
                self.sent = []

            async def send_group_msg(self, **kwargs):
                self.sent.append(kwargs["message"])
                return {"status": "failed" if isinstance(kwargs["message"], list) else "ok", "retcode": 0}

        bot = Bot()
        io = OneBotIO(bot, "99", "100")
        await io.group([
            {"type": "text", "data": {"text": "请 [确认] & "}},
            {"type": "at", "data": {"qq": "123"}},
        ])
        self.assertEqual(bot.sent[1], "请 &#91;确认&#93; &amp; [CQ:at,qq=123]")

    async def test_onebot_segments_and_image(self):
        class Bot:
            def __init__(self):
                self.sent = []

            async def send_group_msg(self, **kwargs):
                self.sent.append(kwargs)
                return {"status": "ok", "retcode": 0}

            async def call_action(self, action, **kwargs):
                return {"data": {"card": "群名片", "nickname": "昵称"}}

        segments = [
            {"type": "text", "data": {"text": "/大富翁 交易 "}},
            {"type": "at", "data": {"qq": "2"}},
            {"type": "text", "data": {"text": " 1 20 9 10"}},
        ]
        self.assertEqual(command_parts(segments, ""), ["交易", "1", "20", "9", "10"])
        self.assertEqual(mentioned_user(segments, "99"), "2")
        segments[-1]["data"]["text"] = " 索取地块 01"
        self.assertEqual(command_parts(segments, ""), ["交易", "索取地块", "01"])
        bot = Bot()
        io = OneBotIO(bot, "99", "100")
        self.assertEqual(await io.member_name("2"), "群名片")
        await io.group([{"type": "at", "data": {"qq": "2"}}])
        await io.image(b"\x89PNG")
        await io.send_state_update(b"\x89PNG-A", [
            {"type": "at", "data": {"qq": "2"}},
            {"type": "text", "data": {"text": " 已更新"}},
        ])
        self.assertEqual(bot.sent[0]["message"][0]["type"], "at")
        self.assertTrue(bot.sent[1]["message"][0]["data"]["file"].startswith("base64://"))
        self.assertEqual([segment["type"] for segment in bot.sent[2]["message"]],
                         ["image", "at", "text"])

    async def test_board_permissions_and_card_render(self):
        self.assertEqual(len(BOARD), 40)
        self.assertEqual(len(color_group("brown")), 2)
        self.assertTrue(allowed("1", ["1"], ["1"]))
        self.assertFalse(allowed("2", ["1"], []))
        self.assertFalse(allowed("2", [], ["2"]))
        self.assertTrue(render_event("意外奖金", "获得 ¥100").startswith(b"\x89PNG"))

    async def test_six_players_share_tile_with_outer_arrows(self):
        from astrbot_plugin_monopoly.engine import Game, Player

        players = {str(i): Player(str(i), f"玩家{i}", position=30) for i in range(1, 7)}
        game = Game("100", FakeIO(), Settings(player_count=6), players, list(players))
        game.deeds[1].owner = "1"
        with Image.open(io.BytesIO(render_board(game))) as image:
            self.assertEqual(image.size, (2640, 1750))
            # Six distinct markers remain visible above the top-right tile (30).
            colors = {image.getpixel((x, 60)) for x in range(2330, 2550)}
            self.assertGreaterEqual(len(colors), 6)
            x, y, _, _ = _tile_rect(1)
            self.assertEqual(image.getpixel((x + 2, y + 65)), (220, 70, 59))

    async def test_center_panel_fills_fixed_bounds_with_two_or_six_players(self):
        from astrbot_plugin_monopoly.engine import Game, Player
        from astrbot_plugin_monopoly.render import INK
        ink = tuple(int(INK[i:i+2], 16) for i in (1, 3, 5))
        left, top, right, bottom = CENTER_RECT
        for count in (2, 6):
            players = {str(i): Player(str(i), f"玩家{i}") for i in range(count)}
            game = Game("g", FakeIO(), Settings(player_count=count), players, list(players))
            game.phase = "manage"
            with Image.open(io.BytesIO(render_board(game))) as image:
                self.assertEqual(image.getpixel(((left+right)//2, top+30)), ink)
                self.assertEqual(image.getpixel(((left+right)//2, bottom-2)), (255, 255, 255))

    async def test_property_color_names_are_short_and_palette_is_distinct(self):
        from astrbot_plugin_monopoly.board import COLOR_NAMES
        from astrbot_plugin_monopoly.render import COLORS
        self.assertEqual(set(COLOR_NAMES.values()), {"棕", "浅蓝", "粉", "橙", "红", "黄", "绿", "深蓝"})
        rgb = [tuple(int(c[i:i+2], 16) for i in (1,3,5)) for c in COLORS.values()]
        self.assertTrue(all(sum((x-y)**2 for x,y in zip(a,b)) > 70**2
                            for i,a in enumerate(rgb) for b in rgb[i+1:]))

    async def test_board_tiles_share_one_size_and_clear_the_center(self):
        rects = [_tile_rect(tile.index) for tile in BOARD]
        self.assertEqual(len(set(rects)), len(BOARD))
        self.assertEqual({rect[2:] for rect in rects}, {(220, 140)})
        for i, (x1, y1, w1, h1) in enumerate(rects):
            for x2, y2, w2, h2 in rects[i + 1:]:
                self.assertFalse(x1 < x2 + w2 and x2 < x1 + w1
                                 and y1 < y2 + h2 and y2 < y1 + h1)
        left, top, right, bottom = CENTER_RECT
        self.assertEqual((left, top, right, bottom), (314, 229, 2326, 1521))
        for x, y, width, height in rects:
            self.assertFalse(x < right and left < x + width
                             and y < bottom and top < y + height)
