"""Regression coverage for fast turns, deck conservation and bounded debt rescue."""
import asyncio
import unittest

from astrbot_plugin_monopoly.board import BOARD, JAIL_INDEX, color_group
from astrbot_plugin_monopoly.engine import GameManager, Settings, TradeDraft
from astrbot_plugin_monopoly.events import CARDS
from astrbot_plugin_monopoly.buttons import menu_choices


class IO:
    def __init__(self):
        self.messages = []
        self.images = []
    async def group(self, message, *, menu=None):
        self.messages.append((message, menu))
    async def image(self, data):
        self.images.append(data)
    async def member_name(self, user_id):
        return user_id
    def render_board(self, game):
        return b"board"
    def render_event(self, title, description):
        return b"card"


class ProgressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 1000
        self.manager = GameManager(clock=lambda: self.now)
        self.io = IO()
        await self.manager.create("g", "a", self.io, Settings(player_count=3))
        await self.manager.join("g", "b")
        await self.manager.join("g", "c")
        self.game = self.manager.games["g"]
        self.game.order = ["a", "b", "c"]
        self.game.turn_index = 0

    async def asyncTearDown(self):
        await self.manager.shutdown()

    def words(self):
        return str(self.io.messages)

    async def test_expired_private_trade_cannot_rescue_debt(self):
        game = self.game
        self.io.private_actions = True
        deliveries = []

        async def private_message(*args):
            deliveries.append(args)

        self.io.private_message = private_message
        game.players["a"].cash = 0
        game.deeds[1].owner = "a"
        await self.manager._charge(game, "a", 100)
        args = ["卖", "1", "150"]
        await asyncio.gather(*(self.manager.action("g", "a", "交易", args, "b", private=True)
                               for _ in range(2)))
        self.assertEqual(len(deliveries), 1)
        code, = game.private_trades
        self.now = game.debt.deadline
        reply = await self.manager.action("g", "b", "接受", [code], private=True)
        self.assertIn("欠款自救时间已到", reply)
        self.assertTrue(game.players["a"].bankrupt)
        self.assertEqual(game.players["b"].cash, 1500)

    async def test_qq_unaffordable_rent_is_owed_to_landlord(self):
        game = self.game
        self.io.private_actions = True
        game.players["a"].position = 3
        game.players["a"].cash = 0
        game.deeds[3].owner = "b"
        await self.manager._land(game, 3)
        self.assertEqual(game.phase, "debt")
        self.assertEqual(game.debt.creditor_id, "b")
        self.assertEqual(game.debt.amount, 4)
        game.players["a"].cash = 4
        await self.manager.action("g", "a", "偿还", [])
        self.assertEqual(game.players["b"].cash, 1504)
        self.assertEqual(game.phase, "manage_prompt")

    async def test_purchase_button_expires_while_timer_is_waiting(self):
        game = self.game
        game.players["a"].position = 1
        await self.manager._land(game, 2)
        self.now = game.phase_deadline
        result = await self.manager.action("g", "a", "购买", [], expected_phase=game.phase_token)
        self.assertEqual(result, "")
        self.assertIsNone(game.deeds[1].owner)
        self.assertEqual(game.players["a"].cash, 1500)
        await self.manager._on_timeout(game)
        self.assertEqual(game.phase, "auction")

    async def test_no_survivors_after_final_creditors_bankruptcy(self):
        game = self.game
        self.io.private_actions = True
        for player in game.players.values():
            player.bankrupt = True
        game.bank_auctions.append(1)
        await self.manager._next_turn(game)
        self.assertNotIn("g", self.manager.games)
        self.assertIn("所有玩家均已破产", self.words())

    async def test_fast_management_prompt_and_timeout(self):
        await self.manager._offer_management(self.game)
        self.assertEqual(self.game.phase, "manage_prompt")
        self.assertIn("12 秒", self.words())
        self.assertIn("自动结束", self.words())
        self.assertEqual(await self.manager.action("g", "b", "经营", []), "尚未轮到你。")
        await self.manager.action("g", "a", "经营", [])
        self.assertEqual(self.game.phase, "manage")
        await self.manager._offer_management(self.game)
        await self.manager._on_timeout(self.game)
        self.assertEqual(self.game.current_id, "b")
        self.assertEqual(self.game.phase, "roll")

    async def test_debt_waits_without_seizing_assets_then_mortgage_pays_once(self):
        g = self.game
        g.players["a"].cash = 0
        g.deeds[1].owner = "a"
        self.assertFalse(await self.manager._charge(g, "a", 20, "b"))
        self.assertEqual(g.phase, "debt")
        self.assertFalse(g.deeds[1].mortgaged)
        await self.manager._next_turn(g)
        self.assertEqual(g.current_id, "a")
        await self.manager.action("g", "a", "抵押", ["1"])
        self.assertIsNone(g.debt)
        self.assertEqual(g.players["a"].cash, 10)
        self.assertEqual(g.players["b"].cash, 1520)
        self.assertEqual(g.phase, "manage_prompt")
        await self.manager._settle_debt(g)
        self.assertEqual(g.players["b"].cash, 1520)

    async def test_selling_buildings_rescues_without_mortgaging_whole_portfolio(self):
        g = self.game
        group = color_group(BOARD[1].color)
        for i in group:
            g.deeds[i].owner = "a"
            g.deeds[i].buildings = 1
        g.players["a"].cash = 0
        await self.manager._charge(g, "a", BOARD[1].house_cost // 2)
        await self.manager.action("g", "a", "卖房", ["1"])
        self.assertIsNone(g.debt)
        self.assertEqual(g.deeds[1].buildings, 0)
        self.assertFalse(any(g.deeds[i].mortgaged for i in group))

    async def test_trade_rescues_and_returns_to_original_turn(self):
        g = self.game
        g.players["a"].cash = 0
        g.deeds[1].owner = "a"
        await self.manager._charge(g, "a", 80, "c")
        deadline = g.debt.deadline
        self.now += 10
        await self.manager.action("g", "a", "交易", ["卖", "1", "100"], "b")
        self.assertEqual(g.phase, "trade")
        self.assertEqual(g.debt.deadline, deadline)
        await self.manager.action("g", "b", "接受", [])
        self.assertIsNone(g.debt)
        self.assertEqual(g.players["a"].cash, 20)
        self.assertEqual(g.players["c"].cash, 1580)
        self.assertEqual(g.current_id, "a")

    async def test_trade_timeout_keeps_original_debt_deadline(self):
        g = self.game
        g.players["a"].cash = 0
        g.deeds[1].owner = "a"
        await self.manager._charge(g, "a", 100)
        deadline = g.debt.deadline
        await self.manager.action("g", "a", "交易", ["卖", "1", "100"], "b")
        self.now += 60
        await self.manager._on_timeout(g)
        self.assertEqual(g.phase, "debt")
        self.assertEqual(g.debt.deadline, deadline)
        self.assertIsNone(g.trade)
        self.now = deadline
        await self.manager._on_timeout(g)
        self.assertTrue(g.players["a"].bankrupt)
        self.assertEqual(g.phase, "auction")
        self.assertIn("没有待确认", await self.manager.action("g", "b", "接受", []))

    async def test_bank_bankruptcy_auctions_then_next_player(self):
        g = self.game
        g.players["a"].cash = 0
        for i in (1, 3):
            g.deeds[i].owner = "a"
        await self.manager._charge(g, "a", 1000)
        await self.manager.action("g", "a", "清算", [])
        self.assertTrue(g.players["a"].bankrupt)
        self.assertEqual(g.pending_tile, 1)
        await self.manager.action("g", "b", "出价", ["10"])
        await self.manager._finish_auction(g)
        self.assertEqual(g.deeds[1].owner, "b")
        self.assertEqual(g.pending_tile, 3)
        await self.manager._finish_auction(g)
        self.assertEqual(g.current_id, "b")
        self.assertEqual(g.phase, "roll")
        self.assertIsNone(g.pending_tile)

    async def test_player_bankruptcy_transfers_deeds_and_jail_card(self):
        g = self.game
        g.players["a"].cash = 0
        g.players["a"].jail_cards = ["chance"]
        g.deeds[1].owner = "a"
        await self.manager._charge(g, "a", 1000, "b")
        await self.manager.action("g", "a", "清算", [])
        self.assertEqual(g.deeds[1].owner, "b")
        self.assertEqual(g.players["b"].jail_cards, ["chance"])
        self.assertEqual(g.bank_auctions, [])

    async def test_jail_fee_rescue_resumes_same_die_movement(self):
        g = self.game
        p = g.players["a"]
        p.position, p.cash, p.jailed, p.jail_attempts = JAIL_INDEX, 0, True, 2
        g.deeds[3].owner = "a"
        class Dice:
            values = iter((1, 2))
            def randint(self, low, high): return next(self.values)
        self.manager.rng = Dice()
        await self.manager._roll(g)
        self.assertEqual(p.position, JAIL_INDEX)
        self.assertEqual(g.debt.resume, ("move", 3))
        await self.manager.action("g", "a", "交易", ["卖", "3", "100"], "b")
        await self.manager.action("g", "b", "接受", [])
        self.assertEqual(p.position, JAIL_INDEX + 3)
        self.assertEqual(p.cash, 50)
        self.assertEqual(g.phase, "buy")

    async def test_deck_no_replacement_until_exhausted(self):
        g = self.game
        # Exclude movement and arrest here so every draw stays in this turn.
        indices = [i for i, card in enumerate(CARDS["chance"]) if card[2] == "cash" and card[3] > 0]
        g.decks["chance"] = indices.copy()
        for i in reversed(indices):
            await self.manager._event(g, "chance", 1)
            self.assertEqual(g.discards["chance"][-1], i)
        self.assertEqual(g.decks["chance"], [])
        self.assertEqual(set(g.discards["chance"]), set(indices))
        await self.manager._event(g, "chance", 1)
        self.assertEqual(len(g.decks["chance"]), len(indices) - 1)

    async def test_jail_card_held_used_and_returned_to_deck(self):
        g = self.game
        idx = next(i for i, card in enumerate(CARDS["chance"]) if card[2] == "jail_card")
        g.decks["chance"] = [idx]
        await self.manager._event(g, "chance", 1)
        self.assertEqual(g.players["a"].jail_cards, ["chance"])
        self.assertNotIn(idx, g.discards["chance"])
        p = g.players["a"]
        p.jailed = True
        p.position = JAIL_INDEX
        g.phase = "roll"
        self.assertIn("使用免出狱卡", [c.label for c in menu_choices(g, "roll")])
        await self.manager.action("g", "a", "出狱卡", [])
        self.assertFalse(p.jailed)
        self.assertEqual(p.jail_cards, [])
        self.assertIn(idx, g.discards["chance"])
        self.assertEqual(p.cash, 1500)

    async def test_repairs_use_houses_and_hotels(self):
        g = self.game
        for i, count in ((1, 3), (3, 5)):
            g.deeds[i].owner, g.deeds[i].buildings = "a", count
        idx = next(i for i, card in enumerate(CARDS["chance"]) if card[2] == "repairs")
        g.decks["chance"] = [idx]
        await self.manager._event(g, "chance", 1)
        self.assertEqual(g.players["a"].cash, 1500 - 3*25 - 100)

    async def test_collect_card_cannot_create_negative_cash(self):
        g = self.game
        g.players["b"].cash = 5
        idx = next(i for i, card in enumerate(CARDS["community"]) if card[2] == "collect")
        g.decks["community"] = [idx]
        await self.manager._event(g, "community", 1)
        self.assertEqual(g.players["a"].cash, 1515)
        self.assertEqual(g.players["b"].cash, 0)
        self.assertEqual(g.players["c"].cash, 1490)

    async def test_prefilled_trade_owner_expiry_balance_and_duplicate_commands(self):
        g = self.game
        self.manager._phase(g, "manage", 60)
        g.deeds[1].owner = "b"
        token = "1234abcd"
        g.trade_drafts[token] = TradeDraft("a", "b", "buy", 1, None, g.phase_token)
        self.assertIn("尚未轮到", await self.manager.action("g", "b", "报价", [token, "100"]))
        self.assertIn("金额", await self.manager.action("g", "a", "报价", [token, "-1"]))
        self.assertIn("超过", await self.manager.action("g", "a", "报价", [token, "99999"]))
        replies = await asyncio.gather(*[self.manager.action("g", "a", "报价", [token, "100"]) for _ in range(2)])
        self.assertEqual(replies.count(""), 1)
        self.assertEqual(g.phase, "trade")
        await self.manager.action("g", "b", "接受", [])
        self.assertEqual(g.players["a"].cash, 1400)
        self.assertIn("过期", await self.manager.action("g", "a", "报价", [token, "100"]))

    async def test_expired_debt_cannot_accept_late_trade(self):
        g = self.game
        g.players["a"].cash = 0
        g.deeds[1].owner = "a"
        await self.manager._charge(g, "a", 1000)
        await self.manager.action("g", "a", "交易", ["卖", "1", "1200"], "b")
        self.now = g.debt.deadline
        reply = await self.manager.action("g", "b", "接受", [])
        self.assertIn("时间已到", reply)
        self.assertEqual(g.players["b"].cash, 1500)
        self.assertTrue(g.players["a"].bankrupt)

    async def test_auction_extension_is_bounded_and_announced(self):
        g = self.game
        g.pending_tile = 1
        await self.manager._start_auction(g)
        original = g.auction_deadline
        for i in range(4):
            self.now = g.auction_deadline - 1
            await self.manager.action("g", ["a", "b", "a", "b"][i], "出价", [str(10 * (i+1))])
        self.assertEqual(g.auction_extensions, 3)
        self.assertEqual(g.auction_deadline, original + 15)
        self.assertIn("延长 5 秒", self.words())

    async def test_movement_card_settles_destination_without_recursive_draw(self):
        g = self.game
        g.players["a"].position = 32
        idx = next(i for i, card in enumerate(CARDS["chance"])
                   if card[2] == "utility")
        g.decks["chance"] = [idx]
        self.assertTrue(await self.manager._event(g, "chance", 4))
        self.assertEqual(g.players["a"].position, 12)
        self.assertEqual(g.players["a"].cash, 1700)
        self.assertEqual(g.phase, "buy")
        self.assertEqual(g.pending_tile, 12)

    async def test_finished_game_send_failure_does_not_claim_game_still_exists(self):
        g = self.game
        async def fail(board, message, *, menu=None):
            raise RuntimeError("image rejected")
        self.io.combine_state_markdown = True
        self.io.send_state_update = fail
        self.manager._close(g)
        g.phase = "finished"
        g.queued_messages = []
        with self.assertLogs("astrbot_plugin_monopoly.engine", level="ERROR"):
            await self.manager._publish_change(g, True)
        self.assertIn("本局已结束", self.words())
        self.assertNotIn("本群对局已保留", self.words())
        self.assertEqual(self.io.images, [])
