"""In-memory Monopoly rules, timers and per-group concurrency control."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .board import BOARD, COLOR_NAMES, JAIL_INDEX, RAIL_INDICES, Tile, color_group, tile_label
from .errors import describe_error
from .events import CARDS

LOG = logging.getLogger(__name__)
RUNNING_PHASES = frozenset({"roll", "inherit", "buy", "auction", "manage_prompt", "manage", "trade", "debt"})
PHASE_NAMES = {"lobby": "报名", "roll": "等待掷骰", "buy": "等待购地", "auction": "竞拍",
               "manage_prompt": "选择经营", "manage": "经营", "trade": "交易确认",
               "debt": "欠款自救", "inherit": "抵押地产继承", "finished": "已结束"}


class GameIO(Protocol):
    async def group(self, message: str | list[dict[str, Any]], *, menu: str | None = None) -> None: ...
    async def image(self, data: bytes) -> None: ...
    async def member_name(self, user_id: str) -> str: ...
    def render_board(self, game: "Game") -> bytes: ...
    def render_event(self, title: str, description: str) -> bytes: ...


def allowed(user_id: str, whitelist: list[Any], blacklist: list[Any]) -> bool:
    white = {str(value).strip() for value in whitelist if str(value).strip()}
    black = {str(value).strip() for value in blacklist if str(value).strip()}
    return str(user_id) in white if white else str(user_id) not in black


def at_message(user_id: str, text: str) -> list[dict[str, Any]]:
    return [
        {"type": "at", "data": {"qq": user_id}},
        {"type": "text", "data": {"text": " " + text}},
    ]


def player_message(*parts: str | Player) -> list[dict[str, Any]]:
    message: list[dict[str, Any]] = []
    for part in parts:
        if isinstance(part, Player):
            message.append({"type": "at", "data": {"qq": part.user_id}})
        elif part:
            message.append({"type": "text", "data": {"text": part}})
    return message


def addressed_message(message: str | list[dict[str, Any]], user_id: str) -> list[dict[str, Any]]:
    parts = ([{"type": "text", "data": {"text": message}}] if isinstance(message, str) else message)
    if parts and parts[0].get("type") == "at":
        return parts
    return [{"type": "at", "data": {"qq": user_id}},
            {"type": "text", "data": {"text": " "}}] + parts


@dataclass(frozen=True)
class Settings:
    player_count: int = 4
    roll_delay_seconds: int = 2
    jail_roll_delay_seconds: int = 15
    debt_seconds: int = 90
    quick_manage_seconds: int = 12
    choice_seconds: int = 60
    auction_seconds: int = 30
    inactivity_minutes: int = 60
    free_parking_bonus: int = 0

    @classmethod
    def from_mapping(cls, values: Any) -> "Settings":
        data = {name: int(values.get(name, getattr(cls, name))) for name in cls.__dataclass_fields__}
        settings = cls(**data)
        if not 2 <= settings.player_count <= 6:
            raise ValueError("满员人数须为 2–6")
        if min(settings.roll_delay_seconds, settings.jail_roll_delay_seconds, settings.quick_manage_seconds,
               settings.choice_seconds, settings.debt_seconds,
               settings.auction_seconds, settings.inactivity_minutes) < 1:
            raise ValueError("超时时长须大于 0")
        if settings.free_parking_bonus < 0:
            raise ValueError("免费停车奖励不能为负数")
        return settings


@dataclass
class Player:
    user_id: str
    name: str
    cash: int = 1500
    position: int = 0
    jailed: bool = False
    jail_attempts: int = 0
    bankrupt: bool = False
    jail_cards: list[str] = field(default_factory=list)


@dataclass
class Deed:
    owner: str | None = None
    buildings: int = 0  # 0–4 houses; 5 is a hotel.
    mortgaged: bool = False
    acquisition_price: int | None = None
    acquisition_method: str = ""
    acquired_from: str | None = None


@dataclass
class Trade:
    from_id: str
    to_id: str
    give_tile: int | None
    give_cash: int
    take_tile: int | None
    take_cash: int


@dataclass
class Debt:
    amount: int
    creditor_id: str | None
    deadline: float
    resume: tuple[str, int] = ("manage", 0)


@dataclass(frozen=True)
class TradeDraft:
    user_id: str
    target_id: str
    mode: str
    tile: int
    take: int | None
    phase_token: int


def trade_help() -> str:
    return (
        "交易只在你自己的经营或欠款自救阶段发起，请从 QQ 成员列表真正 @ 对方。地块编号见地图。\n"
        "买地：/大富翁 交易 @对方 买 01 100（你付 ¥100，取得对方 01 号地）\n"
        "卖地：/大富翁 交易 @对方 卖 01 100（你交出 01 号地，收 ¥100）\n"
        "换地：/大富翁 交易 @对方 换 01 09（用你的 01 号地换对方 09 号地）\n"
        "请求赠地：/大富翁 交易 @对方 索取地块 01（不付钱，需对方同意）\n"
        "换地时还可在末尾写“补 100”或“收 100”。发送时只写编号和金额，不要输入尖括号。"
    )


@dataclass
class Game:
    group_id: str
    io: GameIO
    settings: Settings
    players: dict[str, Player]
    order: list[str]
    host_id: str = ""
    manual_names: set[str] = field(default_factory=set)
    game_id: str = field(default_factory=lambda: secrets.token_hex(6))
    phase: str = "lobby"
    round_no: int = 0
    turn_index: int = 0
    doubles: int = 0
    extra_roll: bool = False
    private_trades: dict[str, tuple[Trade, float]] = field(default_factory=dict)
    inherited_mortgages: list[int] = field(default_factory=list)
    bankruptcy_turn: int | None = None
    pending_tile: int | None = None
    auction_id: str = ""
    auction_deadline: float = 0
    auction_extensions: int = 0
    bids: dict[str, int] = field(default_factory=dict)
    withdrawn: set[str] = field(default_factory=set)
    debt: Debt | None = None
    bank_auctions: list[int] = field(default_factory=list)
    bankruptcy_auction: bool = False
    decks: dict[str, list[int]] = field(default_factory=dict)
    discards: dict[str, list[int]] = field(default_factory=dict)
    trade: Trade | None = None
    trade_drafts: dict[str, TradeDraft] = field(default_factory=dict)
    deeds: dict[int, Deed] = field(default_factory=lambda: {
        tile.index: Deed() for tile in BOARD if tile.purchasable
    })
    last_activity: float = field(default_factory=time.monotonic)
    send_failed: str | None = None
    queued_messages: list[tuple[str | list[dict[str, Any]], str | None]] | None = None
    phase_token: int = 0
    phase_deadline: float = math.inf
    phase_task: asyncio.Task[None] | None = None
    idle_task: asyncio.Task[None] | None = None

    @property
    def current_id(self) -> str:
        return self.order[self.turn_index]

    def active(self) -> list[str]:
        return [user_id for user_id in self.order if not self.players[user_id].bankrupt]

    def price(self, index: int) -> int:
        return BOARD[index].price

    def net_worth(self, user_id: str) -> int:
        total = self.players[user_id].cash
        for index, deed in self.deeds.items():
            if deed.owner == user_id:
                tile = BOARD[index]
                total += self.price(index) + deed.buildings * tile.house_cost
                if deed.mortgaged:
                    total -= self.price(index) // 2
        return total


def building_restriction(game: Game, user_id: str, index: int) -> str | None:
    deed = game.deeds.get(index)
    if deed is None or deed.owner != user_id:
        return "地块不存在或不属于你。"
    tile = BOARD[index]
    group = color_group(tile.color) if tile.kind == "street" else ()
    if not group or deed.mortgaged or deed.buildings >= 5:
        return "此地块不能继续建造。"
    if any(game.deeds[i].owner != user_id or game.deeds[i].mortgaged for i in group):
        return "必须拥有同色全部未抵押地产才能建造。"
    if deed.buildings != min(game.deeds[i].buildings for i in group):
        return "同色地产须均衡建造。"
    houses, hotels = building_stock(game)
    if deed.buildings == 4 and not hotels:
        return "银行的酒店已售罄。"
    if deed.buildings < 4 and not houses:
        return "银行的房屋已售罄。"
    if game.players[user_id].cash < tile.house_cost:
        return "现金不足。"
    return None


def building_stock(game: Game) -> tuple[int, int]:
    return (32 - sum(deed.buildings for deed in game.deeds.values() if deed.buildings < 5),
            12 - sum(deed.buildings == 5 for deed in game.deeds.values()))


class GameManager:
    def __init__(self, *, rng: random.Random | None = None,
                 clock=time.monotonic) -> None:
        self.games: dict[str, Game] = {}
        self.lock = asyncio.Lock()
        self.rng = rng or random.SystemRandom()
        self.clock = clock

    @staticmethod
    def _cancel(task: asyncio.Task[None] | None) -> None:
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()

    def _close(self, game: Game) -> None:
        self._cancel(game.phase_task)
        self._cancel(game.idle_task)
        game.phase = "finished"
        if self.games.get(game.group_id) is game:
            del self.games[game.group_id]

    @staticmethod
    def _material_state(game: Game) -> tuple[Any, ...]:
        players = tuple((user_id, player.cash, player.position, player.jailed,
                         player.jail_attempts, player.bankrupt, tuple(player.jail_cards))
                        for user_id, player in game.players.items())
        deeds = tuple((index, deed.owner, deed.buildings, deed.mortgaged)
                      for index, deed in game.deeds.items())
        return players, deeds, game.debt is not None

    async def shutdown(self) -> None:
        async with self.lock:
            for game in list(self.games.values()):
                self._close(game)

    async def _send_now(self, game: Game, message: str | list[dict[str, Any]], menu: str | None = None) -> bool:
        try:
            await game.io.group(message, menu=menu)
            return True
        except Exception as exc:
            game.send_failed = describe_error(exc)
            LOG.exception("Monopoly group message failed; preserved game %s", game.group_id)
            return False

    async def _say(self, game: Game, message: str | list[dict[str, Any]], menu: str | None = None,
                   target: str | None = None) -> bool:
        if target:
            message = addressed_message(message, target)
        if game.queued_messages is not None:
            game.queued_messages.append((message, menu))
            return True
        return await self._send_now(game, message, menu)

    async def _flush_messages(self, game: Game) -> None:
        messages = game.queued_messages or []
        game.queued_messages = None
        if messages and getattr(game.io, "combine_queued_messages", False):
            combined = self._combined_messages(messages)
            menu = next((menu for _, menu in reversed(messages) if menu), None)
            await self._send_now(game, combined, menu)
            return
        for message, menu in messages:
            await self._send_now(game, message, menu)

    @staticmethod
    def _combined_messages(messages: list[tuple[str | list[dict[str, Any]], str | None]]) -> list[dict[str, Any]]:
        combined: list[dict[str, Any]] = []
        for message, _ in messages:
            if combined:
                combined.append({"type": "text", "data": {"text": "\n"}})
            if isinstance(message, str):
                combined.append({"type": "text", "data": {"text": message}})
            else:
                combined.extend(message)
        return combined

    async def _publish_change(self, game: Game, needs_image: bool,
                              target: str | None = None) -> None:
        combined_sender = getattr(game.io, "send_state_update", None)
        if needs_image and callable(combined_sender) and game.queued_messages is not None:
            try:
                board = game.io.render_board(game)
                message = self._combined_messages(game.queued_messages)
                if getattr(game.io, "combine_state_markdown", False):
                    menu = next((menu for _, menu in reversed(game.queued_messages) if menu), None)
                    await combined_sender(board, message, menu=menu)
                else:
                    await combined_sender(board, message)
                game.queued_messages = None
                return
            except Exception as exc:
                if getattr(game.io, "combine_state_markdown", False):
                    LOG.exception("QQ combined Markdown state update failed")
                    game.queued_messages = None
                    status = ("本群对局已保留，请点「地图」重试。"
                              if self.games.get(game.group_id) is game else
                              "本局已结束，最终图片未能发送，请查看此前的游戏记录。")
                    await self._send_now(game, addressed_message(
                        f"地图状态消息发送失败：{describe_error(exc)}。{status}",
                        target or game.current_id))
                    return
                LOG.exception("Combined state update failed; retrying separate messages")
        if needs_image:
            await self._state_image(game, target)
        await self._flush_messages(game)

    async def take_send_failure(self, group_id: str) -> str | None:
        async with self.lock:
            game = self.games.get(group_id)
            if not game:
                return None
            failed = game.send_failed
            game.send_failed = None
            return failed

    @staticmethod
    def _lobby_message(game: Game, heading: str) -> list[dict[str, Any]]:
        interactive = getattr(game.io, "interactive_buttons", False)
        join_hint = ("点击下方「加入游戏」按钮" if interactive
                     else "发送 /大富翁 加入")
        parts: list[str | Player] = [heading,
            f"\n报名人数：{len(game.players)}/{game.settings.player_count}。",
            "\n加入者："]
        for index, user_id in enumerate(game.order, 1):
            parts.extend((f"\n{index}. ", game.players[user_id]))
        if len(game.players) == game.settings.player_count:
            parts.append("\n人数已满，正在抽签开局。")
        elif len(game.players) >= 2:
            start_hint = "点击「开始」" if interactive else "发送 /大富翁 开始"
            parts.append(f"\n其他玩家{join_hint}。满员自动开局，房主也可{start_hint}。")
        else:
            parts.append(f"\n{join_hint}；至少 2 人后房主可手动开始。")
        return player_message(*parts)

    @staticmethod
    def _name_reminder(game: Game, user_id: str) -> list[dict[str, Any]]:
        if user_id not in getattr(game.io, "unresolved_names", set()):
            return []
        return player_message("\n", game.players[user_id],
                              " QQ 未提供昵称，已使用默认显示名。")

    async def _image(self, game: Game, data: bytes) -> bool:
        try:
            await game.io.image(data)
            return True
        except Exception:
            LOG.exception("Monopoly image failed; text game continues")
            return False

    async def _state_image(self, game: Game, target: str | None = None) -> bool:
        try:
            board = game.io.render_board(game)
        except Exception as exc:
            LOG.exception("Monopoly board rendering failed")
            await self._say(game, f"地图生成失败：{describe_error(exc)}",
                            target=target or game.current_id)
            return False
        try:
            await game.io.image(board)
            return True
        except Exception as exc:
            LOG.exception("Monopoly board image failed")
            await self._say(game, f"地图发送失败：{describe_error(exc)}",
                            target=target or game.current_id)
            return False

    async def _event_image(self, game: Game, title: str, description: str) -> None:
        try:
            data = game.io.render_event(title, description)
        except Exception:
            LOG.exception("Monopoly event rendering failed")
            return
        await self._image(game, data)

    def _touch(self, game: Game) -> None:
        game.last_activity = self.clock()
        self._cancel(game.idle_task)
        game.idle_task = asyncio.create_task(self._idle_timer(game))

    def _phase(self, game: Game, phase: str, seconds: float) -> None:
        self._cancel(game.phase_task)
        if game.debt is not None:
            remaining = max(0, game.debt.deadline - self.clock())
            seconds = remaining if phase == "debt" else min(seconds, remaining)
        game.phase = phase
        game.phase_deadline = self.clock() + seconds
        game.phase_token += 1
        game.trade_drafts.clear()
        token = game.phase_token
        game.phase_task = asyncio.create_task(self._phase_timer(game, phase, token, seconds))

    async def _idle_timer(self, game: Game) -> None:
        try:
            await asyncio.sleep(game.settings.inactivity_minutes * 60)
            async with self.lock:
                if (self.games.get(game.group_id) is game and
                        self.clock() - game.last_activity >= game.settings.inactivity_minutes * 60):
                    notice = ("报名房间因长时间无人有效操作，已自动取消。" if game.phase == "lobby" else
                              "本群大富翁因长时间无人有效操作，已自动结束。")
                    self._close(game)
                    try:
                        await game.io.group(addressed_message(notice, game.current_id))
                    except Exception:
                        LOG.exception("Could not announce inactivity close")
        except asyncio.CancelledError:
            pass

    async def _phase_timer(self, game: Game, phase: str, token: int, seconds: float) -> None:
        try:
            await asyncio.sleep(seconds)
            async with self.lock:
                if (self.games.get(game.group_id) is game and game.phase == phase
                        and game.phase_token == token):
                    before = self._material_state(game)
                    game.queued_messages = []
                    try:
                        await self._on_timeout(game)
                    finally:
                        changed = (game.phase == "finished" or
                                   (self.games.get(game.group_id) is game and
                                    (phase == "roll" or self._material_state(game) != before)))
                        await self._publish_change(game, changed)
        except asyncio.CancelledError:
            pass
        except Exception:
            LOG.exception("Monopoly phase timer failed")
            self._close(game)

    async def _on_timeout(self, game: Game) -> None:
        if game.debt is not None:
            if game.phase == "trade" and self.clock() < game.debt.deadline:
                trade = game.trade
                game.trade = None
                if trade:
                    await self._say(game, at_message(trade.to_id, "交易等待超时，提案取消；欠款自救继续按原时限计时。"))
                await self._debt_prompt(game)
            else:
                await self._say(game, at_message(game.current_id, "欠款自救时间已到，开始自动清算。"))
                await self._settle_debt(game, liquidate=True)
        elif game.phase == "inherit":
            await self._resolve_inheritance(game, False)
        elif game.phase == "roll":
            await self._roll(game)
        elif game.phase == "buy":
            await self._say(game, at_message(game.current_id, "购买等待超时，地产进入竞拍。"))
            await self._start_auction(game)
        elif game.phase == "auction":
            await self._finish_auction(game)
        elif game.phase == "trade":
            trade = game.trade
            game.trade = None
            if trade:
                await self._say(game, player_message(game.players[trade.to_id], " 交易等待超时，提案已取消。"))
            await self._manage(game)
        elif game.phase in {"manage", "manage_prompt"}:
            await self._next_turn(game)

    async def create(self, group_id: str, user_id: str, io: GameIO, settings: Settings,
                     display_name: str | None = None) -> str:
        async with self.lock:
            if group_id in self.games:
                if self.games[group_id].phase == "lobby":
                    return "本群已有报名房间，请加入，或先取消该房间。"
                return "本群已有大富翁游戏，请先结束或重置。"
            if any(user_id in game.active() for game in self.games.values()):
                return "你已在其他群的大富翁报名或参赛，请先退出报名或等对局结束。"
            if display_name:
                name = display_name
            else:
                try:
                    name = await io.member_name(user_id)
                except Exception:
                    name = f"QQ {user_id}"
            game = Game(group_id, io, settings, {user_id: Player(user_id, name)}, [user_id],
                        host_id=user_id)
            bind_game = getattr(io, "bind_game", None)
            if callable(bind_game):
                bind_game(game)
            self.games[group_id] = game
            self._touch(game)
            message = self._lobby_message(game, "大富翁房间已创建，等待报名。")
            await self._say(game, message + self._name_reminder(game, user_id), menu="lobby")
            return ""

    async def join(self, group_id: str, user_id: str, display_name: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if not game or game.phase != "lobby":
                return "本群没有可加入的报名局。"
            if user_id in game.players:
                return "你已经报名。"
            if any(user_id in other.active() for other in self.games.values() if other is not game):
                return "你已在其他群的大富翁报名或参赛，请先退出报名或等对局结束。"
            if display_name:
                name = display_name
            else:
                try:
                    name = await game.io.member_name(user_id)
                except Exception:
                    name = f"QQ {user_id}"
            game.players[user_id] = Player(user_id, name)
            game.order.append(user_id)
            self._touch(game)
            if len(game.players) == game.settings.player_count:
                await self._start(game)
            else:
                message = self._lobby_message(game, "加入成功。")
                await self._say(game, message + self._name_reminder(game, user_id),
                                menu="lobby", target=user_id)
            return ""

    async def rename(self, group_id: str, user_id: str, name: str) -> str:
        name = name.strip()
        if not name or len(name) > 12 or any(char in name for char in "\r\n<>[]"):
            return "昵称限 1–12 字，不能包含换行或特殊标记。"
        async with self.lock:
            game = self.games.get(group_id)
            if not game or user_id not in game.players:
                return "请先创建或加入本群大富翁游戏，再设置昵称。"
            player = game.players[user_id]
            player.name = name
            game.manual_names.add(user_id)
            getattr(game.io, "unresolved_names", set()).discard(user_id)
            self._touch(game)
            if game.phase == "lobby":
                await self._say(game, self._lobby_message(game, "昵称已更新。"), menu="lobby", target=user_id)
            elif getattr(game.io, "combine_state_markdown", False):
                game.queued_messages = []
                await self._say(game, player_message(player, f" 的显示名已改为「{name}」。"))
                await self._publish_change(game, True, user_id)
            else:
                await self._state_image(game, user_id)
                await self._say(game, player_message(player, f" 的显示名已改为「{name}」。"))
            return ""

    async def leave(self, group_id: str, user_id: str, *, expected_game: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if expected_game is not None and (game is None or game.game_id != expected_game):
                return "这枚按钮属于已结束的对局。"
            if not game or game.phase != "lobby":
                return "只有报名阶段可以退出。"
            if user_id not in game.players:
                return "你尚未报名。"
            player = game.players.pop(user_id)
            game.manual_names.discard(user_id)
            game.order.remove(user_id)
            if not game.order:
                self._close(game)
                return "所有玩家已退出，报名结束。"
            if game.host_id == user_id:
                game.host_id = game.order[0]
            self._touch(game)
            await self._say(game, player_message(player, " 已退出。\n") +
                            self._lobby_message(game, "当前报名。"), menu="lobby", target=user_id)
            return ""

    async def start(self, group_id: str, user_id: str, *, expected_game: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if expected_game is not None and (game is None or game.game_id != expected_game):
                return "这枚按钮属于已结束的对局。"
            if not game:
                return "本群没有等待开局的大富翁房间，请先创建房间。"
            if game.phase != "lobby":
                return "本群大富翁已经开局。"
            if user_id != game.host_id:
                return "只有房主可以手动开始游戏。"
            if len(game.players) < 2:
                return "至少需要 2 名玩家才能开始游戏。"
            self._touch(game)
            await self._start(game)
            return ""

    async def end(self, group_id: str, actor_id: str | None = None, *,
                  expected_game_id: str | None = None, lobby_only: bool = False) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if not game:
                return "本群没有进行中的大富翁游戏。"
            if expected_game_id is not None and expected_game_id != game.game_id:
                return "这枚按钮属于已结束的对局，请查看最新游戏消息。"
            if lobby_only and game.phase != "lobby":
                return "游戏已经开始，取消房间按钮已失效。"
            was_lobby = game.phase == "lobby"
            self._close(game)
            try:
                notice = "报名房间已取消，可重新创建。" if was_lobby else "本群大富翁已结束，可重新创建。"
                await game.io.group(addressed_message(notice, actor_id or game.current_id))
            except Exception:
                LOG.exception("Could not announce manual close")
            return ""

    async def status(self, group_id: str, requester_id: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if not game:
                return "本群没有进行中的大富翁游戏。"
            if game.phase == "lobby":
                message = self._lobby_message(game, "大富翁仍在报名。")
                if await self._say(game, message, menu="lobby", target=requester_id):
                    return ""
                return (f"报名中：{len(game.players)}/{game.settings.player_count} 人；"
                        "至少 2 人后房主可开局。")
            parts: list[str | Player] = [
                f"第 {game.round_no} 轮，阶段：{PHASE_NAMES.get(game.phase, '进行中')}。当前玩家：",
                game.players[game.current_id], "。\n玩家状态："]
            for player_id in game.order:
                player = game.players[player_id]
                owned = [index for index, deed in game.deeds.items() if deed.owner == player_id]
                colors = [f"{name}×{sum(BOARD[index].color == color for index in owned)}"
                          for color, name in COLOR_NAMES.items()
                          if any(BOARD[index].color == color for index in owned)]
                for kind, label in (("rail", "铁路"), ("utility", "公用事业")):
                    count = sum(BOARD[index].kind == kind for index in owned)
                    if count:
                        colors.append(f"{label}×{count}")
                condition = "已破产" if player.bankrupt else "监狱中" if player.jailed else "正常"
                summary = "、".join(colors) if colors else "无"
                parts.extend(("\n\n", player,
                              f"\n位置：{player.position:02d} {tile_label(BOARD[player.position])}"
                              f"\n现金 ¥{player.cash}\n总资产 ¥{game.net_worth(player_id)}"
                              f"\n地产 {len(owned)} 处（{summary}）\n状态：{condition}"
                              f"\n免出狱卡 {len(player.jail_cards)} 张"))
            if await self._say(game, player_message(*parts), target=requester_id):
                return ""
            return (f"第 {game.round_no} 轮，阶段：{game.phase}；"
                    f"当前：{game.players[game.current_id].name}。")

    async def bank_status(self, group_id: str, requester_id: str | None = None, *,
                          expected_game: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if game is None or game.phase == "lobby":
                return "开局后可查询本局银行。"
            if expected_game is not None and game.game_id != expected_game:
                return ""
            houses, hotels = building_stock(game)
            unowned = sum(deed.owner is None for deed in game.deeds.values())
            status = [f"银行库存\n未售地产 {unowned} 块 · 房屋 {houses}/32 栋 · 酒店 {hotels}/12 座"]
            if game.phase == "auction" and game.pending_tile is not None:
                status.append(f"正在拍卖 {tile_label(BOARD[game.pending_tile])}。")
            if game.bank_auctions:
                status.append(f"另有 {len(game.bank_auctions)} 块收回地产等待拍卖。")
            status.append("机器人负责售地、竞拍、发薪、收税、抵押赎回和破产清算。")
            message = "\n".join(status)
            if requester_id is not None:
                await self._say(game, message, target=requester_id)
                return ""
            return message

    async def map(self, group_id: str, requester_id: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if not game:
                return "本群没有进行中的大富翁游戏。"
            if game.phase == "lobby":
                return "游戏尚未开始，开局后才能查看地图。"
            return "" if await self._state_image(game, requester_id) else "地图图片发送失败，可查看状态。"

    async def _start(self, game: Game) -> None:
        combine = getattr(game.io, "combine_queued_messages", False)
        if combine:
            game.queued_messages = []
        first = self.rng.choice(game.order)
        index = game.order.index(first)
        game.order[:] = game.order[index:] + game.order[:index]
        game.round_no = 1
        parts: list[str | Player] = ["房主已开始游戏，抽签顺序：" if len(game.order) < game.settings.player_count
                                      else "报名已满，抽签顺序："]
        for index, user_id in enumerate(game.order, 1):
            parts.extend((f"\n{index}. ", game.players[user_id]))
        parts.append("\n每人初始 ¥1500，无轮数上限。")
        for user_id in game.order:
            if user_id in getattr(game.io, "unresolved_names", set()):
                parts.extend(("\n", game.players[user_id],
                              " QQ 未提供昵称，已使用默认显示名。"))
        await self._say(game, player_message(*parts))
        await self._prompt_roll(game)
        if combine:
            await self._flush_messages(game)

    async def _prompt_roll(self, game: Game) -> None:
        player = game.players[game.current_id]
        delay = game.settings.jail_roll_delay_seconds if player.jailed else game.settings.roll_delay_seconds
        self._phase(game, "roll", delay)
        suffix = f"轮到你，{delay} 秒后自动掷骰。"
        if player.jailed and not getattr(game.io, "interactive_buttons", False):
            suffix += "监狱中可先发送 /大富翁 保释；持有免出狱卡时也可发送 /大富翁 出狱卡。"
        await self._say(game, at_message(player.user_id, suffix), menu="roll")

    async def action(self, group_id: str, user_id: str, command: str, args: list[str],
                     target: str | None = None, *, private: bool = False,
                     expected_phase: int | None = None, expected_game: str | None = None) -> str:
        async with self.lock:
            game = self.games.get(group_id)
            if not game:
                return "本群没有进行中的大富翁游戏，请先创建房间。"
            if expected_game is not None and game.game_id != expected_game:
                return "这条操作属于已结束的对局。"
            if expected_phase is not None and game.phase_token != expected_phase:
                return "游戏已经进入下一阶段，请使用最新消息中的按钮。"
            if expected_phase is not None and self.clock() >= game.phase_deadline:
                return ""
            if game.phase == "lobby":
                return (f"本群仍在报名（{len(game.players)}/{game.settings.player_count}），"
                        "满员后自动开局，至少 2 人时房主可开局。")
            before = self._material_state(game)
            game.queued_messages = []
            try:
                if game.debt is not None and self.clock() >= game.debt.deadline:
                    if expected_phase is None:
                        await self._on_timeout(game)
                    return "欠款自救时间已到，请使用最新消息中的按钮。"
                if getattr(game.io, "private_actions", False):
                    if private:
                        return await self._private_action(game, user_id, command, args, target)
                    if command in {"建房", "交易", "报价", "接受", "拒绝"}:
                        return "请点击群内「私聊建房」或「私聊交易」。"
                return await self._action_locked(game, user_id, command, args, target)
            finally:
                changed = (game.phase == "finished" or
                           (self.games.get(group_id) is game and self._material_state(game) != before))
                await self._publish_change(game, changed, user_id)

    async def _private_action(self, game: Game, user_id: str, command: str,
                              args: list[str], target: str | None) -> str:
        if user_id not in game.active():
            return "你已不在本局中。"
        if command == "建房":
            if game.debt is not None and game.current_id == user_id:
                return "请先偿还当前欠款。"
            if len(args) != 1 or not args[0].isdecimal():
                return "请选择要建房的地块。"
            index = int(args[0])
            restriction = building_restriction(game, user_id, index)
            if restriction:
                return restriction
            tile = BOARD[index]
            game.players[user_id].cash -= tile.house_cost
            game.deeds[index].buildings += 1
            self._touch(game)
            asset = "酒店" if game.deeds[index].buildings == 5 else "房屋"
            await self._say(game, player_message(game.players[user_id],
                            f" 在{tile_label(tile)}建造{asset}，支付 ¥{tile.house_cost}。"))
            return (f"建造完成。在{tile_label(tile)}建造{asset}，花费 ¥{tile.house_cost}。"
                    f"当前余额 ¥{game.players[user_id].cash}。")
        now = self.clock()
        game.private_trades = {code: entry for code, entry in game.private_trades.items()
                               if entry[1] > now}
        if command == "交易":
            if target not in game.active() or target == user_id:
                return "请选择本局其他玩家。"
            try:
                give, cash, take, requested = self._trade_terms(args)
            except ValueError as exc:
                return str(exc)
            trade = Trade(user_id, target, give, cash, take, requested)
            problem = self._private_trade_error(game, trade)
            if problem:
                return problem
            if any(pending == trade for pending, _ in game.private_trades.values()):
                return "同一笔交易已经发送，正在等待对方确认。"
            code = secrets.token_hex(4)
            description = self._private_trade_description(game, trade)
            try:
                await game.io.private_message(target, description, [
                    ("接受交易", f"/大富翁 接受 {code}", True),
                    ("拒绝交易", f"/大富翁 拒绝 {code}", True),
                ])
            except Exception as exc:
                return (f"无法私聊通知对方。{describe_error(exc)}\n"
                        "请让对方打开机器人单聊并发一条消息，再点「重试发送」。")
            game.private_trades[code] = trade, self.clock() + game.settings.choice_seconds
            return f"已私信发送提案，{game.settings.choice_seconds} 秒内可确认。"
        if command not in {"接受", "拒绝"} or len(args) != 1:
            return "请使用私聊菜单中的按钮。"
        entry = game.private_trades.get(args[0])
        if entry is None or entry[0].to_id != user_id:
            return "提案已过期或不属于你。"
        trade = entry[0]
        if command == "拒绝":
            try:
                await game.io.private_message(trade.from_id, f"{game.players[user_id].name} 已拒绝你的交易。")
            except Exception as exc:
                return (f"拒绝通知未送达，提案仍待确认。{describe_error(exc)}\n"
                        "请让发起者在单聊发一条消息，再点「拒绝交易」。")
            del game.private_trades[args[0]]
            return "已拒绝，并私信通知发起者。"
        del game.private_trades[args[0]]
        problem = self._private_trade_error(game, trade)
        if problem:
            return f"提案已取消。{problem}"
        giver, receiver = game.players[trade.from_id], game.players[trade.to_id]
        giver.cash += trade.take_cash - trade.give_cash
        receiver.cash += trade.give_cash - trade.take_cash
        for index, previous, owner, paid in (
            (trade.give_tile, giver, receiver, trade.take_cash if trade.take_tile is None else 0),
            (trade.take_tile, receiver, giver, trade.give_cash if trade.give_tile is None else 0),
        ):
            if index is not None:
                deed = game.deeds[index]
                deed.owner = owner.user_id
                deed.acquired_from = previous.user_id
                deed.acquisition_price = paid or None
                deed.acquisition_method = "交易" if paid else "换得" if (
                    trade.give_tile is not None and trade.take_tile is not None) else "赠与"
        self._touch(game)
        await self._say(game, self._private_trade_description(game, trade) + "。交易已完成。")
        if game.debt and game.players[game.current_id].cash >= game.debt.amount:
            await self._settle_debt(game)
        return "交易完成。"

    def _private_trade_error(self, game: Game, trade: Trade) -> str:
        if any(uid not in game.active() for uid in (trade.from_id, trade.to_id)):
            return "有玩家已离场。"
        if trade.give_tile is None and trade.take_tile is None:
            return "交易至少须包含一块地产。"
        for uid, index, cash in ((trade.from_id, trade.give_tile, trade.give_cash),
                                 (trade.to_id, trade.take_tile, trade.take_cash)):
            if game.players[uid].cash < cash:
                return "交易金额超过当前现金。"
            if index is not None:
                deed = game.deeds.get(index)
                if (deed is None or deed.owner != uid or deed.mortgaged or
                        any(game.deeds[i].buildings for i in color_group(BOARD[index].color))):
                    return "地产归属、抵押或建筑状态不允许这笔交易。"
        return ""

    def _private_trade_description(self, game: Game, trade: Trade) -> str:
        give = self._tile_name(trade.give_tile) if trade.give_tile is not None else ""
        take = self._tile_name(trade.take_tile) if trade.take_tile is not None else ""
        return (f"{game.players[trade.from_id].name} 向 {game.players[trade.to_id].name} 交付"
                f" {give}{f'及现金 ¥{trade.give_cash}' if trade.give_cash else ''}"
                f"；对方交付 {take}{f'及现金 ¥{trade.take_cash}' if trade.take_cash else ''}")

    async def _action_locked(self, game: Game, user_id: str, command: str,
                             args: list[str], target: str | None) -> str:
        if user_id not in game.players or game.players[user_id].bankrupt:
            return "你不是本局仍在场的玩家。"
        if command in {"继承赎回", "继承付息"}:
            if game.phase != "inherit" or user_id != game.current_id:
                return "当前没有你的待结算抵押地产。"
            return await self._resolve_inheritance(game, command == "继承赎回")
        if command == "出价":
            return await self._bid(game, user_id, args)
        if command == "弃拍":
            return await self._withdraw(game, user_id)
        if command in {"接受", "拒绝"}:
            return await self._trade_response(game, user_id, command)
        if user_id != game.current_id:
            return "尚未轮到你。"
        if command == "掷骰" and game.phase == "roll":
            delay = game.settings.jail_roll_delay_seconds if game.players[user_id].jailed else game.settings.roll_delay_seconds
            return f"骰子会在提示后的 {delay} 秒自动掷出，无需发送指令。"
        if command == "保释" and game.phase == "roll":
            return await self._bail(game)
        if command == "出狱卡" and game.phase == "roll":
            return await self._use_jail_card(game)
        if game.phase == "debt":
            if command == "偿还":
                if game.players[user_id].cash < game.debt.amount:
                    return f"还差 ¥{game.debt.amount - game.players[user_id].cash}，请先卖房、抵押或交易。"
                self._touch(game)
                await self._settle_debt(game)
                return ""
            if command == "清算":
                self._touch(game)
                await self._settle_debt(game, liquidate=True)
                return ""
            if command not in {"卖房", "抵押", "交易", "报价"}:
                return "欠款自救中，只能卖房、抵押、交易、偿还或清算。"
            if command != "报价":
                return await self._manage_action(game, user_id, command, args, target)
        if command == "报价":
            return await self._quote_trade(game, user_id, args)
        if command in {"购买", "放弃"} and game.phase == "buy":
            self._touch(game)
            if command == "购买":
                return await self._buy(game)
            await self._start_auction(game)
            return ""
        if game.phase == "manage_prompt":
            if command == "经营":
                self._touch(game)
                await self._manage(game)
                return ""
            if command == "结束回合":
                self._touch(game)
                await self._next_turn(game)
                return ""
            if command in {"建房", "卖房", "抵押", "赎回", "交易"}:
                self._phase(game, "manage", game.settings.choice_seconds)
                return await self._manage_action(game, user_id, command, args, target)
            return "请点「经营」进入完整操作，或等待自动结束回合。"
        if game.phase == "manage":
            return await self._manage_action(game, user_id, command, args, target)
        return f"当前阶段为 {PHASE_NAMES.get(game.phase, '进行中')}，此时不能执行 {command}。"

    async def _use_jail_card(self, game: Game) -> str:
        player = game.players[game.current_id]
        if not player.jailed or not player.jail_cards:
            return "只有被关押且持有免出狱卡时才能使用。"
        kind = player.jail_cards.pop()
        card_index = next(i for i, card in enumerate(CARDS[kind]) if card[2] == "jail_card")
        game.discards.setdefault(kind, []).append(card_index)
        player.jailed = False
        player.jail_attempts = 0
        self._touch(game)
        self._phase(game, "roll", game.settings.roll_delay_seconds)
        await self._say(game, player_message(player,
            f" 使用免出狱卡，{game.settings.roll_delay_seconds} 秒后自动掷骰。"), menu="roll")
        return ""

    async def _bail(self, game: Game) -> str:
        player = game.players[game.current_id]
        if not player.jailed:
            return "你不在监狱。"
        if player.cash < 50:
            return "现金不足 ¥50，无法主动保释。"
        player.cash -= 50
        player.jailed = False
        player.jail_attempts = 0
        self._touch(game)
        self._phase(game, "roll", game.settings.roll_delay_seconds)
        await self._say(game, player_message(player,
            f" 支付 ¥50 保释，{game.settings.roll_delay_seconds} 秒后自动掷骰。"), menu="roll")
        return ""

    async def _roll(self, game: Game) -> None:
        player = game.players[game.current_id]
        first, second = self.rng.randint(1, 6), self.rng.randint(1, 6)
        total = first + second
        doubles = first == second
        game.extra_roll = False
        await self._say(game, player_message(player, f" 掷出 {first} 和 {second}，合计 {total}。"))
        if player.jailed:
            if doubles:
                player.jailed = False
                player.jail_attempts = 0
                await self._say(game, player_message(player, " 掷出同点，离开监狱。"))
            else:
                player.jail_attempts += 1
                if player.jail_attempts < 3:
                    await self._say(game, player_message(player, f" 未掷出同点（{player.jail_attempts}/3）。"))
                    await self._next_turn(game)
                    return
                player.jailed = False
                player.jail_attempts = 0
                await self._say(game, player_message(player, " 第三次未掷出同点，支付 ¥50 后移动。"))
                if not await self._charge(game, player.user_id, 50, resume=("move", total)):
                    if game.debt is None:
                        await self._next_turn(game)
                    return
        elif doubles:
            game.doubles += 1
            if game.doubles == 3:
                await self._send_to_jail(game, " 连续三次掷出同点，直接前往监狱。")
                return
            game.extra_roll = True
        await self._move(game, total)

    async def _send_to_jail(self, game: Game, message: str) -> None:
        player = game.players[game.current_id]
        player.position = JAIL_INDEX
        player.jailed = True
        player.jail_attempts = 0
        game.extra_roll = False
        await self._say(game, player_message(player, message))
        await self._next_turn(game)

    async def _move(self, game: Game, total: int) -> None:
        player = game.players[game.current_id]
        old = player.position
        player.position = (old + total) % len(BOARD)
        crossed_go = old + total >= len(BOARD)
        if crossed_go:
            player.cash += 200
        tile = BOARD[player.position]
        await self._say(game, player_message(player,
            f" 来到 {player.position:02d} 号「{tile_label(tile)}」。"
            + (" 领取起点薪水 ¥200。" if crossed_go else "")))
        await self._land(game, total)

    async def _land(self, game: Game, dice_total: int, depth: int = 0, special_rent: str = "") -> None:
        player = game.players[game.current_id]
        tile = BOARD[player.position]
        if tile.purchasable:
            deed = game.deeds[tile.index]
            if deed.owner is None:
                game.pending_tile = tile.index
                self._phase(game, "buy", game.settings.choice_seconds)
                prompt = (f" 「{tile_label(tile)}」售价 ¥{game.price(tile.index)}。请选择购买或放弃，放弃后竞拍。"
                          if getattr(game.io, "interactive_buttons", False) else
                          f" 「{tile_label(tile)}」售价 ¥{game.price(tile.index)}。发送 /大富翁 购买 或 /大富翁 放弃；放弃后竞拍。")
                await self._say(game, player_message(player, prompt), menu="buy")
                return
            if deed.owner != player.user_id and not deed.mortgaged:
                rent = self._rent(game, tile, dice_total)
                if special_rent == "rail":
                    rent *= 2
                elif special_rent == "utility":
                    rent = 10 * (self.rng.randint(1, 6) + self.rng.randint(1, 6))
                owner = game.players[deed.owner]
                if not await self._charge(game, player.user_id, rent, owner.user_id):
                    await self._say(game, player_message(player,
                        f" 欠 ", owner, f" 租金 ¥{rent}。"))
                    return
                await self._say(game, player_message(player,
                    f" 向 ", owner, f" 支付租金 ¥{rent}。"))
        elif tile.kind == "tax":
            await self._say(game, player_message(player, f" 支付{tile.name} ¥{tile.tax}。"))
            if not await self._charge(game, player.user_id, tile.tax):
                if game.debt is None:
                    await self._next_turn(game)
                return
        elif tile.kind == "goto_jail":
            await self._send_to_jail(game, " 前往监狱，下回合可交 ¥50 保释或掷出同点。")
            return
        elif tile.kind == "jail":
            inmates = [game.players[user_id] for user_id in game.active()
                       if game.players[user_id].jailed]
            if inmates:
                parts: list[str | Player] = [player, " 来到监狱探访区。当前关押："]
                for index, inmate in enumerate(inmates):
                    parts.extend(("、" if index else "", inmate))
                parts.append("；你只是探访，不会入狱。")
                await self._say(game, player_message(*parts))
            else:
                await self._say(game, player_message(player,
                    " 来到监狱探访区，目前无人关押；你只是探访，不会入狱。"))
        elif tile.kind == "free":
            bonus = game.settings.free_parking_bonus
            if bonus:
                player.cash += bonus
                await self._say(game, player_message(player,
                    f" 停在免费停车场，领取本群房规奖励 ¥{bonus}。"))
            else:
                await self._say(game, player_message(player,
                    " 停在免费停车场，免费休息；不收费用，也没有额外奖励。"))
        elif tile.kind in {"chance", "community"} and depth == 0:
            if await self._event(game, tile.kind, dice_total):
                return
        if self.games.get(game.group_id) is game:
            await self._offer_management(game)

    async def _event(self, game: Game, kind: str, dice_total: int) -> bool:
        deck = game.decks.setdefault(kind, [])
        discard = game.discards.setdefault(kind, [])
        if not deck:
            if discard:
                deck.extend(reversed(discard))
                discard.clear()
            else:
                deck.extend(range(len(CARDS[kind])))
                self.rng.shuffle(deck)
        index = deck.pop()
        title, detail, action, value = CARDS[kind][index]
        if action != "jail_card":
            discard.append(index)
        await self._say(game, player_message(game.players[game.current_id],
            f" 抽到{kind == 'chance' and '机会' or '社区宝箱'}：{title}。{detail}"))
        if not getattr(game.io, "combine_state_markdown", False):
            await self._event_image(game, title, detail)
        player = game.players[game.current_id]
        if action == "cash":
            if value >= 0:
                player.cash += value
            elif not await self._charge(game, player.user_id, -value):
                if game.debt is None:
                    await self._next_turn(game)
                return True
        elif action == "jail_card":
            player.jail_cards.append(kind)
        elif action == "repairs":
            house, hotel = value
            cost = sum((hotel if d.buildings == 5 else house * d.buildings)
                       for d in game.deeds.values() if d.owner == player.user_id)
            await self._say(game, player_message(player, f" 本次建筑维修共需 ¥{cost}。"))
            if not await self._charge(game, player.user_id, cost):
                return True
        elif action == "collect":
            parts: list[str | Player] = [player, " 收到邻里祝福："]
            for other_id in game.active():
                if other_id != player.user_id:
                    other = game.players[other_id]
                    paid = min(value, other.cash)
                    other.cash -= paid
                    player.cash += paid
                    parts.extend(("\n", other, f" 支付 ¥{paid}。"))
            await self._say(game, player_message(*parts))
        elif action == "move":
            old = player.position
            player.position = value
            if value < old:
                player.cash += 200
            await self._say(game, player_message(player,
                f" 到达 {value:02d} 号「{tile_label(BOARD[value])}」。"))
            await self._land(game, dice_total, depth=1)
            return True
        elif action == "go":
            player.position = 0
            player.cash += 200
        elif action == "jail":
            await self._send_to_jail(game, " 按卡片指示前往监狱。")
            return True
        elif action in {"rail", "utility", "back"}:
            old = player.position
            if action == "back":
                player.position = (old - value) % len(BOARD)
            else:
                indices = RAIL_INDICES if action == "rail" else (12, 28)
                player.position = next((i for i in indices if i > old), indices[0])
            if action != "back" and player.position < old:
                player.cash += 200
            await self._say(game, player_message(player,
                f" 到达 {tile_label(BOARD[player.position])}。"))
            await self._land(game, dice_total, depth=0 if action == "back" else 1,
                             special_rent=action)
            return True
        elif action == "pay_each":
            recipients = [p for p in game.active() if p != player.user_id]
            if not await self._charge(game, player.user_id, value * len(recipients),
                                      resume=("pay_each", value)):
                return True
            for recipient in recipients:
                game.players[recipient].cash += value
        return False

    def _rent(self, game: Game, tile: Tile, dice_total: int) -> int:
        deed = game.deeds[tile.index]
        if tile.kind == "street":
            if deed.buildings:
                return tile.rent[deed.buildings]
            monopoly = all(game.deeds[i].owner == deed.owner
                           for i in color_group(tile.color))
            return tile.rent[0] * (2 if monopoly else 1)
        if tile.kind == "rail":
            count = sum(1 for i, other in game.deeds.items()
                        if BOARD[i].kind == "rail" and other.owner == deed.owner)
            return 25 * (2 ** (count - 1))
        count = sum(1 for i, other in game.deeds.items()
                    if BOARD[i].kind == "utility" and other.owner == deed.owner)
        return dice_total * (10 if count == 2 else 4)

    async def _buy(self, game: Game) -> str:
        index = game.pending_tile
        assert index is not None
        tile = BOARD[index]
        player = game.players[game.current_id]
        price = game.price(index)
        if player.cash < price:
            if getattr(game.io, "interactive_buttons", False):
                return "现金不足，可点「放弃竞拍」。"
            return "现金不足；可发送 /大富翁 放弃进入竞拍。"
        player.cash -= price
        deed = game.deeds[index]
        deed.owner = player.user_id
        deed.acquisition_price = price
        deed.acquisition_method = "购入"
        deed.acquired_from = None
        game.pending_tile = None
        await self._say(game, player_message(player,
            f" 购买 {tile_label(tile)}，支付 ¥{price}，剩余 ¥{player.cash}。"))
        await self._manage(game)
        return ""

    def _auction_highest(self, game: Game) -> tuple[int, str | None]:
        valid = [(amount, user) for user, amount in game.bids.items()
                 if user in game.active() and user not in game.withdrawn
                 and game.players[user].cash >= amount]
        return max(valid, key=lambda item: item[0]) if valid else (0, None)

    def _auction_decided(self, game: Game) -> bool:
        high, leader = self._auction_highest(game)
        challengers = [user for user in game.active()
                       if user not in game.withdrawn and user != leader
                       and game.players[user].cash >= (high + 1 if leader else 10)]
        # A lone unbid participant must still submit a price; never give away the deed.
        return not challengers if leader is not None else not any(
            user not in game.withdrawn and game.players[user].cash >= 10 for user in game.active())

    async def _start_auction(self, game: Game) -> None:
        game.bids.clear()
        game.withdrawn.clear()
        game.auction_id = secrets.token_hex(4)
        game.auction_deadline = self.clock() + game.settings.auction_seconds
        game.auction_extensions = 0
        self._phase(game, "auction", game.settings.auction_seconds)
        tile = BOARD[game.pending_tile]
        if self._auction_decided(game):
            await self._finish_auction(game)
            return
        prompt = (f"{tile_label(tile)} 开始竞拍。点击「输入出价」，补金额后发送；可点「弃拍」。"
                  if getattr(game.io, "interactive_buttons", False) else
                  f"{tile_label(tile)} 开始竞拍。出价：/大富翁 出价 100；弃拍：/大富翁 弃拍。")
        prompt += (f"¥10 起拍，每次至少加 ¥1；{game.settings.auction_seconds} 秒后结算。"
                   "只剩一位有效出价者时立即成交；领先者不能撤价。"
                   "最后 5 秒有效出价延长 5 秒，最多 3 次。")
        await self._say(game, prompt, menu="auction")

    async def _bid(self, game: Game, user_id: str, args: list[str]) -> str:
        if game.phase != "auction":
            return "当前没有竞拍。"
        if self.clock() >= game.auction_deadline:
            await self._finish_auction(game)
            return "竞拍时间已到，本次出价未提交。"
        if len(args) == 2:
            token, amount_text = args
            if token != game.auction_id:
                return "这条出价属于上一场拍卖，请点击当前拍卖的「输入出价」。"
        elif len(args) == 1:
            amount_text = args[0]
        else:
            return "请填写整数金额。"
        if user_id in game.withdrawn:
            return "你已退出本次竞拍。"
        high, leader = self._auction_highest(game)
        if user_id == leader:
            return "你当前领先，无需重复出价。"
        if not amount_text.isdecimal():
            return "出价须为整数。"
        amount = int(amount_text)
        minimum = high + 1 if leader else 10
        if amount < minimum or amount > game.players[user_id].cash:
            return f"本次出价至少 ¥{minimum}，且不能超过当前现金。"
        game.bids[user_id] = amount
        self._touch(game)
        if self._auction_decided(game):
            await self._finish_auction(game)
            return ""
        remaining = game.auction_deadline - self.clock()
        extra = ""
        if 0 < remaining <= 5 and game.auction_extensions < 3:
            game.auction_extensions += 1
            game.auction_deadline += 5
            self._phase(game, "auction", game.auction_deadline - self.clock())
            extra = f" 临近结束，竞拍延长 5 秒（{game.auction_extensions}/3）。"
        await self._say(game, player_message(game.players[user_id],
            f" 出价 ¥{amount}，当前领先；下一口至少 ¥{amount + 1}。" + extra), menu="auction")
        return ""

    async def _withdraw(self, game: Game, user_id: str) -> str:
        if game.phase != "auction":
            return "当前没有竞拍。"
        if self.clock() >= game.auction_deadline:
            await self._finish_auction(game)
            return "竞拍时间已到，已完成结算。"
        if user_id in game.withdrawn:
            return "你已退出本次竞拍。"
        _, leader = self._auction_highest(game)
        if user_id == leader:
            return "你当前领先，不能撤回已经提交的出价。"
        game.withdrawn.add(user_id)
        game.bids.pop(user_id, None)
        self._touch(game)
        decided = self._auction_decided(game)
        await self._say(game, player_message(game.players[user_id], " 已弃拍。"),
                        menu=None if decided else "auction")
        if decided:
            await self._finish_auction(game)
        return ""

    async def _finish_auction(self, game: Game) -> None:
        if game.phase != "auction" or game.pending_tile is None:
            return
        self._cancel(game.phase_task)
        index = game.pending_tile
        tile = BOARD[index]
        valid = [(amount, user_id) for user_id, amount in game.bids.items()
                 if user_id in game.active() and user_id not in game.withdrawn
                 and game.players[user_id].cash >= amount]
        if valid:
            amount, winner = max(valid, key=lambda item: item[0])
            game.players[winner].cash -= amount
            deed = game.deeds[index]
            deed.owner = winner
            deed.acquisition_price = amount
            deed.acquisition_method = "竞拍"
            deed.acquired_from = None
            await self._say(game, player_message("竞拍结束：", game.players[winner],
                                                f" 以 ¥{amount} 获得 {tile_label(tile)}。"))
        else:
            await self._say(game, f"{tile_label(tile)} 无人出价，仍归银行。")
        game.pending_tile = None
        game.auction_id = ""
        game.bids.clear()
        game.withdrawn.clear()
        if game.bankruptcy_auction:
            game.bankruptcy_auction = False
            await self._next_turn(game, announce=False)
        else:
            await self._manage(game)

    async def _manage(self, game: Game) -> None:
        if game.debt is not None:
            await self._debt_prompt(game)
            return
        self._phase(game, "manage", game.settings.choice_seconds)
        if getattr(game.io, "interactive_buttons", False):
            next_action = "点「继续掷骰」后自动掷骰" if game.extra_roll else "完成后结束回合"
            await self._say(game, at_message(game.current_id,
                f"请选择经营操作，{next_action}。"), menu="manage")
            return
        await self._say(game, at_message(game.current_id,
            "进入经营阶段。以下编号和金额只是例子，请按地图选地：\n"
            "建房：/大富翁 建房 01（你须持有同色整组）\n"
            "卖房：/大富翁 卖房 01；抵押：/大富翁 抵押 01；赎回：/大富翁 赎回 01\n"
            "买别人的地：/大富翁 交易 @对方 买 01 100（对方须拥有 01 号地）\n"
            "其他交易写法：/大富翁 帮助 交易\n"
            "不再操作：/大富翁 结束回合"), menu="manage")

    async def _offer_management(self, game: Game) -> None:
        seconds = game.settings.quick_manage_seconds
        self._phase(game, "manage_prompt", seconds)
        if game.extra_roll and getattr(game.io, "interactive_buttons", False):
            await self._say(game, at_message(game.current_id,
                f"掷出同点。{seconds} 秒内可进入经营，也可点「继续掷骰」；超时自动续掷。"),
                menu="manage_prompt")
            return
        prompt = (f"本回合结算完成。{seconds} 秒内点「经营」可建房、抵押或交易；"
                  "未选择则自动结束回合，也可立即点「结束回合」。"
                  if getattr(game.io, "interactive_buttons", False) else
                  f"本回合结算完成。{seconds} 秒内发送 /大富翁 经营 可管理地产或交易；"
                  "未操作则自动结束回合，也可发送 /大富翁 结束回合。")
        await self._say(game, at_message(game.current_id, prompt), menu="manage_prompt")

    async def _manage_action(self, game: Game, user_id: str, command: str, args: list[str], target: str | None) -> str:
        if command == "结束回合":
            self._touch(game)
            await self._next_turn(game)
            return ""
        if command == "交易":
            return await self._offer_trade(game, user_id, args, target)
        if command not in {"建房", "卖房", "抵押", "赎回"}:
            return "经营阶段可建房、卖房、抵押、赎回或交易。发送 /大富翁 帮助 查看例子。"
        if len(args) != 1 or not args[0].isdecimal():
            return f"请填写地图上的地块编号，例如：/大富翁 {command} 01。"
        index = int(args[0])
        deed = game.deeds.get(index)
        if deed is None or deed.owner != user_id:
            return "地块不存在或不属于你。"
        tile = BOARD[index]
        player = game.players[user_id]
        group = color_group(tile.color) if tile.kind == "street" else ()
        if command == "建房":
            restriction = building_restriction(game, user_id, index)
            if restriction:
                return restriction
            player.cash -= tile.house_cost
            deed.buildings += 1
            detail = "酒店" if deed.buildings == 5 else f"{deed.buildings} 栋房屋"
            message = f" 在 {tile_label(tile)} 建成{detail}，支付 ¥{tile.house_cost}。"
        elif command == "卖房":
            if not group or deed.buildings == 0:
                return "此地块没有可出售建筑。"
            if deed.buildings != max(game.deeds[i].buildings for i in group):
                return "同色地产须均衡出售建筑。"
            if deed.buildings == 5 and building_stock(game)[0] < 4:
                return "银行不足四栋房屋，暂不能把酒店降级。"
            deed.buildings -= 1
            player.cash += tile.house_cost // 2
            message = f" 出售 {tile_label(tile)} 的一档建筑，获得 ¥{tile.house_cost // 2}。"
        elif command == "抵押":
            if deed.mortgaged:
                return "该地块已抵押。"
            if group and any(game.deeds[i].buildings for i in group):
                return "抵押前须卖掉同色组的全部建筑。"
            deed.mortgaged = True
            player.cash += game.price(index) // 2
            message = f" 抵押 {tile_label(tile)}，获得 ¥{game.price(index) // 2}。"
        else:
            if not deed.mortgaged:
                return "该地块没有抵押。"
            principal = game.price(index) // 2
            cost = principal + (principal + 9) // 10
            if player.cash < cost:
                return f"赎回需要 ¥{cost}，现金不足。"
            deed.mortgaged = False
            player.cash -= cost
            message = f" 赎回 {tile_label(tile)}，支付 ¥{cost}。"
        self._touch(game)
        if game.debt is not None:
            await self._say(game, player_message(player, message))
            if player.cash >= game.debt.amount:
                await self._settle_debt(game)
            else:
                await self._debt_prompt(game)
        else:
            self._phase(game, "manage", game.settings.choice_seconds)
            await self._say(game, player_message(player, message), menu="manage")
        return ""

    @staticmethod
    def _tile_arg(value: str) -> int | None:
        if value == "-":
            return None
        if not value.isdecimal():
            raise ValueError("地块编号必须为整数或 -")
        return int(value)

    @classmethod
    def _trade_terms(cls, args: list[str]) -> tuple[int | None, int, int | None, int]:
        if not args or any("<" in arg or ">" in arg for arg in args):
            raise ValueError("尖括号只是旧提示里的说明文字，不需要输入。")
        verb = args[0]
        if verb in {"买", "买地", "购买"} and len(args) in {3, 4}:
            amount = args[-1]
            if len(args) == 4 and args[2] != "出价":
                raise ValueError("买地时请写：买 01 100。")
            if not amount.isdecimal():
                raise ValueError("买地出价须为非负整数。")
            return None, int(amount), cls._tile_arg(args[1]), 0
        if verb in {"卖", "卖地", "出售"} and len(args) in {3, 4}:
            amount = args[-1]
            if len(args) == 4 and args[2] != "售价":
                raise ValueError("卖地时请写：卖 01 100。")
            if not amount.isdecimal():
                raise ValueError("卖地售价须为非负整数。")
            return cls._tile_arg(args[1]), 0, None, int(amount)
        if verb in {"换", "换地", "交换"} and len(args) in {3, 5}:
            give_tile, take_tile = cls._tile_arg(args[1]), cls._tile_arg(args[2])
            give_cash = take_cash = 0
            if len(args) == 5:
                if args[3] not in {"补", "收"} or not args[4].isdecimal():
                    raise ValueError("换地补差价示例：换 01 09 补 100。")
                if args[3] == "补":
                    give_cash = int(args[4])
                else:
                    take_cash = int(args[4])
            return give_tile, give_cash, take_tile, take_cash
        if verb in {"索取", "索取地块", "要地"} and len(args) == 2:
            return None, 0, cls._tile_arg(args[1]), 0
        if verb in {"送", "赠送", "赠送地块"} and len(args) == 2:
            return cls._tile_arg(args[1]), 0, None, 0
        if len(args) == 4 and args[1].isdecimal() and args[3].isdecimal():
            return cls._tile_arg(args[0]), int(args[1]), cls._tile_arg(args[2]), int(args[3])
        raise ValueError("没有识别出交易方式。")

    async def _quote_trade(self, game: Game, user_id: str, args: list[str]) -> str:
        if game.phase not in {"manage", "debt"}:
            return "这笔报价已过期，请重新从经营按钮选择交易对象和地产。"
        if len(args) == 2:
            token, amount = args
        elif len(args) == 1 and len(args[0]) > 8:
            token, amount = args[0][:8], args[0][8:]
        else:
            return "请点击「输入金额」，在预填命令末尾补金额后发送。"
        draft = game.trade_drafts.get(token)
        if not draft or draft.user_id != user_id or draft.phase_token != game.phase_token:
            return "报价按钮已过期，请重新选择交易对象和地产。"
        if not amount.isdecimal() or int(amount) <= 0:
            return "金额须为大于 0 的整数；请在预填命令末尾输入数字。"
        if draft.mode in {"buy", "sell"}:
            terms = ["买" if draft.mode == "buy" else "卖", str(draft.tile), amount]
        elif draft.mode in {"swap_pay", "swap_receive"} and draft.take is not None:
            terms = ["换", str(draft.tile), str(draft.take),
                     "补" if draft.mode == "swap_pay" else "收", amount]
        else:
            return "报价类型已失效，请重新选择。"
        return await self._offer_trade(game, user_id, terms, draft.target_id)

    async def _offer_trade(self, game: Game, user_id: str, args: list[str], target: str | None) -> str:
        if target is None or target == user_id or target not in game.active():
            return "请从 QQ 成员列表真正 @ 本局其他玩家。例如：/大富翁 交易 @对方 买 01 100。"
        try:
            give_tile, give_cash, take_tile, take_cash = self._trade_terms(args)
        except ValueError as exc:
            return f"{exc}\n{trade_help()}"
        if give_tile is None and take_tile is None:
            return "这笔交易至少需要包含一块地产。"
        if give_cash > game.players[user_id].cash or take_cash > game.players[target].cash:
            return "交易现金超过当前余额。"
        for index, owner in ((give_tile, user_id), (take_tile, target)):
            if index is None:
                continue
            deed = game.deeds.get(index)
            if deed is None:
                return f"地图上没有 {index:02d} 号地产，请查看 /大富翁 地图。"
            if deed.owner != owner:
                holder = "你" if owner == user_id else "被 @ 的玩家"
                return f"{index:02d} 号「{tile_label(BOARD[index])}」不属于{holder}，请先核对地图中央资产栏。"
            tile = BOARD[index]
            if deed.mortgaged or deed.buildings or (tile.kind == "street" and
                    any(game.deeds[i].buildings for i in color_group(tile.color))):
                return "有抵押或同色组存在建筑的地产不能交易。"
        game.trade = Trade(user_id, target, give_tile, give_cash, take_tile, take_cash)
        self._touch(game)
        self._phase(game, "trade", game.settings.choice_seconds)
        offered = "、".join(part for part in (self._tile_name(give_tile) if give_tile is not None else "",
                                           f"¥{give_cash}" if give_cash else "") if part) or "无"
        requested = "、".join(part for part in (self._tile_name(take_tile) if take_tile is not None else "",
                                             f"¥{take_cash}" if take_cash else "") if part) or "无"
        prompt = ("请点击下方按钮接受或拒绝。" if getattr(game.io, "interactive_buttons", False)
                  else "同意发送 /大富翁 接受；不同意发送 /大富翁 拒绝。")
        await self._say(game, player_message(
            game.players[target], "，请确认 ", game.players[user_id], " 的交易提案：\n",
            f"你获得：{offered}\n你交出：{requested}\n",
            prompt), menu="trade_confirm")
        return ""

    @staticmethod
    def _tile_name(index: int | None) -> str:
        return tile_label(BOARD[index]) if index is not None else "无地块"

    async def _trade_response(self, game: Game, user_id: str, command: str) -> str:
        trade = game.trade
        if game.phase != "trade" or trade is None:
            return "当前没有待确认交易。"
        if user_id != trade.to_id:
            return "只有被邀请的玩家可以确认交易。"
        self._touch(game)
        game.trade = None
        if command == "拒绝":
            await self._say(game, player_message(game.players[user_id], " 已拒绝交易。"))
        else:
            if (game.players[trade.from_id].cash < trade.give_cash or
                    game.players[trade.to_id].cash < trade.take_cash or
                    (trade.give_tile is not None and game.deeds[trade.give_tile].owner != trade.from_id) or
                    (trade.take_tile is not None and game.deeds[trade.take_tile].owner != trade.to_id)):
                await self._say(game, player_message(game.players[trade.from_id], " 的交易状态已变化，提案取消。"))
            else:
                game.players[trade.from_id].cash += trade.take_cash - trade.give_cash
                game.players[trade.to_id].cash += trade.give_cash - trade.take_cash
                if trade.give_tile is not None:
                    deed = game.deeds[trade.give_tile]
                    deed.owner = trade.to_id
                    deed.acquisition_price = trade.take_cash if trade.take_tile is None and trade.take_cash else None
                    if trade.take_tile is not None:
                        difference = trade.take_cash - trade.give_cash
                        deed.acquisition_method = (f"换得·补差 ¥{difference}" if difference > 0 else
                                                   f"换得·收差 ¥{-difference}" if difference < 0 else "换得")
                    else:
                        deed.acquisition_method = "交易" if deed.acquisition_price is not None else "赠与"
                    deed.acquired_from = trade.from_id
                if trade.take_tile is not None:
                    deed = game.deeds[trade.take_tile]
                    deed.owner = trade.from_id
                    deed.acquisition_price = trade.give_cash if trade.give_tile is None and trade.give_cash else None
                    if trade.give_tile is not None:
                        difference = trade.give_cash - trade.take_cash
                        deed.acquisition_method = (f"换得·补差 ¥{difference}" if difference > 0 else
                                                   f"换得·收差 ¥{-difference}" if difference < 0 else "换得")
                    else:
                        deed.acquisition_method = "交易" if deed.acquisition_price is not None else "赠与"
                    deed.acquired_from = trade.to_id
                await self._say(game, player_message(game.players[trade.from_id], " 与 ",
                                                    game.players[trade.to_id], " 的交易已完成。"))
        if game.debt is not None and game.players[game.current_id].cash >= game.debt.amount:
            await self._settle_debt(game)
        else:
            await self._manage(game)
        return ""

    async def _debt_prompt(self, game: Game) -> None:
        debt = game.debt
        assert debt is not None
        seconds = max(0, math.ceil(debt.deadline - self.clock()))
        self._phase(game, "debt", seconds)
        player = game.players[game.current_id]
        text_hint = ("" if getattr(game.io, "interactive_buttons", False) else
                     "\n文字指令：/大富翁 卖房 01、/大富翁 抵押 01、/大富翁 交易、/大富翁 偿还、/大富翁 清算。")
        await self._say(game, player_message(player,
            f" 欠款 ¥{debt.amount}，现金 ¥{player.cash}，还差 ¥{max(0, debt.amount-player.cash)}。"
            f"剩余 {seconds} 秒可卖房、抵押或交易筹款；筹足后自动偿还。"
            "倒计时不会因操作延长，超时或选择清算后自动变卖／抵押，仍不足则破产。"
            + text_hint), menu="debt")

    async def _settle_debt(self, game: Game, *, liquidate: bool = False) -> None:
        debt = game.debt
        if debt is None:
            return
        game.trade = None
        paid = await self._charge(game, game.current_id, debt.amount, debt.creditor_id,
                                  liquidate=liquidate)
        if not paid and not game.players[game.current_id].bankrupt:
            await self._debt_prompt(game)
            return
        game.debt = None
        if paid:
            await self._say(game, at_message(game.current_id, f"欠款 ¥{debt.amount} 已偿清，继续本回合。"))
        if not paid:
            if debt.resume[0] == "inherit":
                game.inherited_mortgages.clear()
                await self._continue_inheritance(game)
            else:
                await self._next_turn(game)
        elif debt.resume[0] == "move":
            await self._move(game, debt.resume[1])
        elif debt.resume[0] == "inherit":
            await self._continue_inheritance(game)
        else:
            if debt.resume[0] == "pay_each":
                for recipient in game.active():
                    if recipient != game.current_id:
                        game.players[recipient].cash += debt.resume[1]
            await self._offer_management(game)

    async def _charge(self, game: Game, debtor_id: str, amount: int, creditor_id: str | None = None,
                      *, resume: tuple[str, int] = ("manage", 0), liquidate: bool = False) -> bool:
        player = game.players[debtor_id]
        if amount <= player.cash:
            player.cash -= amount
            if creditor_id:
                game.players[creditor_id].cash += amount
            return True
        if not liquidate:
            if game.debt is None:
                game.debt = Debt(amount, creditor_id, self.clock() + game.settings.debt_seconds, resume)
            await self._debt_prompt(game)
            return False
        # After the fixed rescue window, liquidate buildings then mortgage deeds.
        while player.cash < amount:
            built = [(game.deeds[i].buildings, i) for i in game.deeds
                     if game.deeds[i].owner == debtor_id and game.deeds[i].buildings]
            if not built:
                break
            _, index = max(built)
            deed = game.deeds[index]
            if deed.buildings == 5 and building_stock(game)[0] < 4:
                for group_index in color_group(BOARD[index].color):
                    group_deed = game.deeds[group_index]
                    player.cash += group_deed.buildings * (BOARD[group_index].house_cost // 2)
                    group_deed.buildings = 0
            else:
                deed.buildings -= 1
                player.cash += BOARD[index].house_cost // 2
        for index, deed in game.deeds.items():
            if player.cash >= amount:
                break
            if deed.owner == debtor_id and not deed.mortgaged:
                deed.mortgaged = True
                player.cash += game.price(index) // 2
        if player.cash >= amount:
            player.cash -= amount
            if creditor_id:
                game.players[creditor_id].cash += amount
            await self._say(game, player_message(player, f" 自动出售建筑/抵押地产后，支付 ¥{amount}。"))
            return True
        if creditor_id:
            game.players[creditor_id].cash += player.cash
        player.cash = 0
        player.bankrupt = True
        player.jailed = False
        for kind in player.jail_cards:
            card_index = next(i for i, card in enumerate(CARDS[kind]) if card[2] == "jail_card")
            if creditor_id:
                game.players[creditor_id].jail_cards.append(kind)
            else:
                game.discards.setdefault(kind, []).append(card_index)
        player.jail_cards.clear()
        for index, deed in game.deeds.items():
            if deed.owner == debtor_id:
                deed.owner = creditor_id
                deed.acquisition_price = None
                deed.acquisition_method = "抵债" if creditor_id else ""
                deed.acquired_from = debtor_id if creditor_id else None
                if creditor_id is None:
                    deed.mortgaged = False
                    game.bank_auctions.append(index)
                elif deed.mortgaged and getattr(game.io, "private_actions", False):
                    game.inherited_mortgages.append(index)
                deed.buildings = 0
        await self._say(game, player_message(player, f" 无力偿付 ¥{amount}，已破产。"))
        return False

    async def _resolve_inheritance(self, game: Game, redeem: bool) -> str:
        index = game.inherited_mortgages[0]
        principal = game.price(index) // 2
        interest = (principal + 9) // 10
        player = game.players[game.current_id]
        amount = interest + (principal if redeem else 0)
        if redeem and player.cash < amount:
            return "现金不足以立即赎回，可选择先付利息。"
        game.inherited_mortgages.pop(0)
        if await self._charge(game, player.user_id, amount, resume=("inherit", 0)):
            if redeem:
                game.deeds[index].mortgaged = False
            await self._say(game, player_message(player, f" 为继承的{tile_label(BOARD[index])}支付 ¥{amount}。"))
            await self._continue_inheritance(game)
        return ""

    async def _continue_inheritance(self, game: Game) -> None:
        if game.inherited_mortgages:
            index = game.inherited_mortgages[0]
            game.turn_index = game.order.index(game.deeds[index].owner)
            principal = game.price(index) // 2
            interest = (principal + 9) // 10
            self._phase(game, "inherit", game.settings.choice_seconds)
            await self._say(game, at_message(game.current_id,
                f"接收抵押地产{tile_label(BOARD[index])}。立即赎回 ¥{principal + interest}，"
                f"或先付 ¥{interest} 保留抵押。超时默认付息。"), menu="inherit")
            return
        if game.bankruptcy_turn is not None:
            game.turn_index, game.bankruptcy_turn = game.bankruptcy_turn, None
        await self._next_turn(game, announce=False)

    async def _next_turn(self, game: Game, *, announce: bool = True) -> None:
        if self.games.get(game.group_id) is not game or game.debt is not None:
            return
        player = game.players[game.current_id]
        if game.extra_roll and not player.bankrupt and not player.jailed:
            game.extra_roll = False
            await self._say(game, player_message(player, " 本次掷出同点，将自动再掷一次。"))
            await self._prompt_roll(game)
            return
        game.extra_roll = False
        game.doubles = 0
        if game.inherited_mortgages and game.bankruptcy_turn is None:
            game.bankruptcy_turn = game.turn_index
            await self._continue_inheritance(game)
            return
        if announce:
            await self._say(game, player_message(player,
                f" 本回合结束，现金 ¥{player.cash}，净资产 ¥{game.net_worth(player.user_id)}。"))
        active = game.active()
        if not active or (len(active) == 1 and (not game.bank_auctions or
                                               not getattr(game.io, "private_actions", False))):
            await self._finish(game)
            return
        if game.bank_auctions:
            game.pending_tile = game.bank_auctions.pop(0)
            game.bankruptcy_auction = True
            await self._say(game, at_message(game.current_id, "银行收回的地产将逐块拍卖，结束后继续下一位玩家。"))
            await self._start_auction(game)
            return
        old_index = game.turn_index
        for offset in range(1, len(game.order) + 1):
            index = (old_index + offset) % len(game.order)
            if index == 0:
                await self._round_end(game)
                if self.games.get(game.group_id) is not game:
                    return
            if not game.players[game.order[index]].bankrupt:
                game.turn_index = index
                await self._prompt_roll(game)
                return

    async def _round_end(self, game: Game) -> None:
        ranking = sorted(game.active(), key=game.net_worth, reverse=True)
        parts: list[str | Player] = [f"第 {game.round_no} 轮结束。净资产："]
        for player_id in ranking:
            parts.extend(("\n", game.players[player_id], f" ¥{game.net_worth(player_id)}"))
        await self._say(game, player_message(*parts))
        game.round_no += 1

    async def _finish(self, game: Game) -> None:
        game.phase = "finished"
        if game.queued_messages is None:
            await self._state_image(game)
        ranking = sorted(game.active(), key=game.net_worth, reverse=True)
        if not ranking:
            self._close(game)
            await self._say(game, "大富翁结束，所有玩家均已破产。")
            return
        top_score = game.net_worth(ranking[0])
        label = "并列获胜者" if sum(game.net_worth(p) == top_score for p in ranking) > 1 else "获胜者"
        parts: list[str | Player] = [f"大富翁结束！{label}："]
        for index, player_id in enumerate(p for p in ranking if game.net_worth(p) == top_score):
            if index:
                parts.append("、")
            parts.append(game.players[player_id])
        parts.append("。最终排名：")
        for index, player_id in enumerate(ranking, 1):
            parts.extend((f"\n{index}. ", game.players[player_id], f" ¥{game.net_worth(player_id)}"))
        self._close(game)
        await self._say(game, player_message(*parts))
