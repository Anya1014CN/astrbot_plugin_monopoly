"""AstrBot QQ official transport and inline-keyboard renderer."""

from __future__ import annotations

import logging
import re
from typing import Any

from astrbot.api.event import MessageChain
import astrbot.api.message_components as Comp

from . import render
from .buttons import Choice, menu_choices
from .onebot import command_parts

LOG = logging.getLogger(__name__)
BUTTON_PREFIX = "monopoly:"
MENTION = re.compile(r'<qqbot-at-user\s+id="([^"]+)"\s*/?>')


def official_command_parts(event: Any) -> tuple[list[str], list[str]]:
    raw = getattr(event.message_obj, "raw_message", None)
    content = getattr(raw, "content", None) or event.get_message_str()
    mentions = MENTION.findall(content)
    cleaned = MENTION.sub(" ", content)
    return command_parts([{"type": "text", "data": {"text": cleaned}}], cleaned), mentions


class QQOfficialIO:
    separate_images = True

    def __init__(self, context: Any, origin: str, group_id: str) -> None:
        self.context = context
        self.origin = origin
        self.group_id = group_id
        self.game: Any = None
        self.names: dict[str, str] = {}

    def bind_game(self, game: Any) -> None:
        self.game = game

    def remember_name(self, user_id: str, name: str | None) -> None:
        if name and name.strip():
            self.names[user_id] = name.strip()

    async def send_entry(self, text: str) -> None:
        row = Comp.ActionRow(buttons=[Comp.Button(
            id=f"{BUTTON_PREFIX}create",
            label="创建游戏",
            action=Comp.Button.CallbackAction(data={"g": self.group_id, "op": "create"}),
            style=Comp.Button.Style.PRIMARY,
        )], action_timeout=3600)
        try:
            await self.context.send_message(self.origin,
                                            MessageChain(chain=[Comp.Plain(text), row]))
        except Exception:
            LOG.exception("QQ official entry keyboard failed; retrying as text")
            await self.context.send_message(self.origin, MessageChain(chain=[Comp.Plain(text)]))

    async def member_name(self, user_id: str) -> str:
        return self.names.get(user_id, f"玩家{user_id[-6:]}")

    @staticmethod
    def _components(message: str | list[dict[str, Any]]) -> list[Any]:
        if isinstance(message, str):
            return [Comp.Plain(message)]
        result = []
        for part in message:
            if part.get("type") == "at":
                result.append(Comp.At(qq=str(part.get("data", {}).get("qq", ""))))
            elif part.get("type") == "text":
                result.append(Comp.Plain(str(part.get("data", {}).get("text", ""))))
        return result

    @staticmethod
    def _timeout(game: Any) -> float:
        if game.phase == "lobby":
            return float(game.settings.inactivity_minutes * 60)
        if game.phase == "roll":
            return float(game.settings.jail_roll_delay_seconds if game.players[game.current_id].jailed
                         else game.settings.roll_delay_seconds)
        if game.phase == "auction":
            return float(game.settings.auction_seconds)
        return float(game.settings.choice_seconds)

    @staticmethod
    def _rows(game: Any, choices: list[Choice]) -> list[Any]:
        if len(choices) > 25:
            raise ValueError("QQ inline keyboard supports at most 25 choices")
        buttons = []
        for index, choice in enumerate(choices):
            data = {"g": game.group_id, "n": game.game_id, "t": game.phase_token, **choice.data}
            buttons.append(Comp.Button(
                id=f"{BUTTON_PREFIX}{index}",
                label=choice.label[:10],
                action=Comp.Button.CallbackAction(data=data),
                style=Comp.Button.Style(choice.style),
            ))
        return [Comp.ActionRow(buttons=buttons[i:i + 5], action_timeout=QQOfficialIO._timeout(game))
                for i in range(0, len(buttons), 5)]

    async def group(self, message: str | list[dict[str, Any]], *, menu: str | None = None) -> None:
        components = self._components(message)
        rows = self._rows(self.game, menu_choices(self.game, menu)) if menu and self.game else []
        try:
            await self.context.send_message(self.origin, MessageChain(chain=components + rows))
        except Exception:
            if not rows:
                raise
            LOG.exception("QQ official keyboard failed; retrying prompt as text")
            await self.context.send_message(self.origin, MessageChain(chain=components))

    async def send_options(self, title: str, choices: list[Choice]) -> None:
        if not self.game:
            raise RuntimeError("QQ official game is not bound")
        components = [Comp.Plain(title)]
        rows = self._rows(self.game, choices)
        try:
            await self.context.send_message(self.origin, MessageChain(chain=components + rows))
        except Exception:
            LOG.exception("QQ official option menu failed")
            await self.context.send_message(
                self.origin,
                MessageChain(chain=[Comp.Plain("按钮发送失败，请使用 /大富翁 帮助 查看文字指令。")]),
            )

    async def image(self, data: bytes) -> None:
        await self.context.send_message(self.origin, MessageChain(chain=[Comp.Image.fromBytes(data)]))

    async def send_images(self, *data: bytes) -> None:
        for item in data:
            await self.image(item)

    @staticmethod
    def render_board(game: Any) -> bytes:
        return render.render_board(game)

    @staticmethod
    def render_status(game: Any) -> bytes:
        return render.render_status(game)

    @staticmethod
    def render_event(title: str, description: str) -> bytes:
        return render.render_event(title, description)
