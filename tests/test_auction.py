"""Auction completion, input binding, deadlines and concurrent bidding regressions."""
import asyncio
import unittest

from astrbot_plugin_monopoly.engine import GameManager, Settings
from test_progression import IO


class AuctionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 100
        self.manager = GameManager(clock=lambda: self.now)
        self.io = IO()
        await self.manager.create("g", "a", self.io, Settings(player_count=3))
        await self.manager.join("g", "b")
        await self.manager.join("g", "c")
        self.g = self.manager.games["g"]
        self.g.order, self.g.turn_index = ["a", "b", "c"], 0
        self.g.pending_tile = 1
        await self.manager._start_auction(self.g)

    async def asyncTearDown(self):
        await self.manager.shutdown()

    async def bid(self, who, value):
        return await self.manager.action("g", who, "出价", [str(value)])

    async def withdraw(self, who):
        return await self.manager.action("g", who, "弃拍", [])

    async def test_last_unbid_player_bid_immediately_closes_auction(self):
        await self.withdraw("b")
        await self.withdraw("c")
        self.assertEqual(self.g.phase, "auction")
        self.assertIsNone(self.g.deeds[1].owner)
        self.assertEqual(await self.bid("a", 100), "")
        self.assertEqual(self.g.deeds[1].owner, "a")
        self.assertEqual(self.g.players["a"].cash, 1400)
        self.assertEqual(self.g.phase, "manage")

    async def test_outbid_players_remain_eligible_until_they_withdraw(self):
        await self.bid("a", 10)
        await self.bid("b", 20)
        await self.withdraw("c")
        self.assertEqual(self.g.phase, "auction")
        self.assertIsNone(self.g.deeds[1].owner)
        await self.bid("a", 30)
        self.assertEqual(self.g.phase, "auction")
        await self.withdraw("b")
        self.assertEqual(self.g.deeds[1].owner, "a")
        self.assertEqual(self.g.players["a"].cash, 1470)

    async def test_leader_cannot_withdraw_or_raise_own_price(self):
        await self.bid("a", 30)
        deadline = self.g.auction_deadline
        self.assertIn("不能撤回", await self.withdraw("a"))
        self.assertIn("当前领先", await self.bid("a", 100))
        self.assertEqual(self.g.bids["a"], 30)
        self.assertNotIn("a", self.g.withdrawn)
        self.assertEqual(self.g.auction_deadline, deadline)

    async def test_duplicate_withdrawal_has_no_effect(self):
        await self.withdraw("b")
        messages = len(self.io.messages)
        self.assertIn("已退出", await self.withdraw("b"))
        self.assertEqual(self.g.withdrawn, {"b"})
        self.assertEqual(len(self.io.messages), messages)
        self.assertIn("已退出", await self.bid("b", 100))

    async def test_all_withdraw_means_unsold(self):
        for user in ("a", "b", "c"):
            await self.withdraw(user)
        self.assertIsNone(self.g.deeds[1].owner)
        self.assertEqual(self.g.phase, "manage")
        self.assertTrue(all(p.cash == 1500 for p in self.g.players.values()))

    async def test_unaffordable_challengers_do_not_delay_winner(self):
        self.g.players["b"].cash = 10
        self.g.players["c"].cash = 0
        await self.bid("a", 20)
        self.assertEqual(self.g.deeds[1].owner, "a")
        self.assertEqual(self.g.players["a"].cash, 1480)

    async def test_overbudget_negative_and_below_minimum_are_rejected(self):
        for value in (0, -1, "abc", 999999):
            self.assertTrue(await self.bid("a", value))
        self.assertEqual(self.g.bids, {})
        await self.bid("a", 100)
        self.assertIn("至少 ¥101", await self.bid("b", 100))
        self.assertEqual(self.g.bids, {"a": 100})

    async def test_expired_bid_settles_previous_highest_without_accepting_it(self):
        await self.bid("a", 10)
        self.now = self.g.auction_deadline
        self.assertIn("时间已到", await self.bid("b", 100))
        self.assertEqual(self.g.deeds[1].owner, "a")
        self.assertEqual(self.g.players["a"].cash, 1490)
        self.assertEqual(self.g.players["b"].cash, 1500)
        await self.manager._finish_auction(self.g)
        self.assertEqual(self.g.players["a"].cash, 1490)

    async def test_stale_prefilled_bid_cannot_affect_next_property(self):
        token = self.g.auction_id
        await self.manager._finish_auction(self.g)
        self.g.pending_tile = 3
        await self.manager._start_auction(self.g)
        response = await self.manager.action("g", "a", "出价", [token, "100"])
        self.assertIn("上一场拍卖", response)
        self.assertEqual(self.g.bids, {})
        self.assertEqual(await self.manager.action("g", "a", "出价", [self.g.auction_id, "100"]), "")
        self.assertEqual(self.g.bids, {"a": 100})

    async def test_concurrent_bids_are_serialized_and_only_paid_once(self):
        replies = await asyncio.gather(self.bid("a", 100), self.bid("b", 110), self.bid("c", 120))
        self.assertEqual(replies, ["", "", ""])
        self.assertEqual(sum(p.cash for p in self.g.players.values()), 4500)
        self.now = self.g.auction_deadline
        await self.manager._on_timeout(self.g)
        self.assertEqual(self.g.deeds[1].owner, "c")
        self.assertEqual(self.g.players["c"].cash, 1380)
        await self.manager._finish_auction(self.g)
        self.assertEqual(self.g.players["c"].cash, 1380)
