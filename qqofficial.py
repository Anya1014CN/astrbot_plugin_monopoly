"""AstrBot QQ official transport and inline-keyboard renderer."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from typing import Any

from astrbot.api.event import MessageChain
import astrbot.api.message_components as Comp
from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import QQOfficialMessageEvent

from . import render
from .buttons import Choice, menu_choices
from .engine import RUNNING_PHASES
from .onebot import command_parts
from .qqmedia import MarkdownMaterials

BUTTON_PREFIX = "monopoly:"
MENTION = re.compile(r'<qqbot-at-user\s+id="([^"]+)"\s*/?>')
LEADING_BOT_AT = re.compile(r"^\s*<@!?[^>]+>\s*")
LOG = logging.getLogger(__name__)


def entry_components(text: str, group_id: str) -> list[Any]:
    components = [Comp.Plain(text)]
    components.append(Comp.ActionRow(buttons=[Comp.Button(
            id=f"{BUTTON_PREFIX}create",
            label="创建游戏",
            action=Comp.Button.CallbackAction(data={"g": group_id, "op": "create"}),
            style=Comp.Button.Style.PRIMARY,
        )], action_timeout=3600))
    return components


def utility_rows(group_id: str, game: Any = None) -> list[Any]:
    if game is None or game.phase not in RUNNING_PHASES:
        return []
    base = {"g": group_id, "n": game.game_id}
    choices = (("状态", {"op": "query", "cmd": "状态"}),
               ("地图", {"op": "query", "cmd": "地图"}),
               ("结束游戏", {"op": "confirm_end"}),
               ("银行", {"op": "query", "cmd": "银行"}))
    buttons = [Comp.Button(id=f"{BUTTON_PREFIX}utility-{index}", label=label,
                          action=Comp.Button.CallbackAction(data={**base, **data}),
                          style=Comp.Button.Style("danger" if index == 2 else "default"))
               for index, (label, data) in enumerate(choices)]
    # Utility actions do not expire when the turn changes.
    return [Comp.ActionRow(buttons=buttons[:2]), Comp.ActionRow(buttons=buttons[2:])]


def official_command_parts(event: Any) -> tuple[list[str], list[str]]:
    raw = getattr(event.message_obj, "raw_message", None)
    content = getattr(raw, "content", None) or event.get_message_str()
    mentions = MENTION.findall(content)
    cleaned = MENTION.sub(" ", content)
    cleaned = LEADING_BOT_AT.sub("", cleaned)
    return command_parts([{"type": "text", "data": {"text": cleaned}}], cleaned), mentions


class QQOfficialIO:
    combine_queued_messages = True
    interactive_buttons = True
    combine_state_markdown = True
    private_actions = True

    def __init__(self, event: Any, group_id: str) -> None:
        self.event = event
        self.group_id = group_id
        self.game: Any = None
        self.names: dict[str, str] = {}
        self.unresolved_names: set[str] = set()
        self.materials = MarkdownMaterials()
        self.private_replies: dict[str, str] = {}

    async def private_message(self, member: str, content: str,
                              choices: list[tuple[str, str, bool]] | None = None) -> None:
        api = self.event.bot.api
        post = getattr(api, "post_c2c_message", None)
        payload: dict[str, Any] = {"content": content, "msg_type": 0}
        if choices:
            buttons = [{
                "id": f"{BUTTON_PREFIX}private-{i}",
                "render_data": {"label": label, "visited_label": label, "style": 1},
                "action": {"type": 2, "permission": {"type": 2}, "data": command,
                           "enter": enter, "unsupport_tips": "请使用支持按钮的 QQ 版本"},
            } for i, (label, command, enter) in enumerate(choices)]
            rows = [{"buttons": buttons[i:i + 2]} for i in range(0, len(buttons), 2)]
            payload = {"msg_type": 2, "markdown": {"content": content},
                       "keyboard": {"content": {"rows": rows}}}
        msg_id = self.private_replies.get(member)
        if msg_id:
            payload.update(msg_id=msg_id, msg_seq=random.randint(1, 10000))
        if callable(post):
            await post(openid=member, **payload)
        else:
            from botpy.http import Route

            route = Route("POST", "/v2/users/{openid}/messages", openid=member)
            await api._http.request(route, json=payload)

    def bind_event(self, event: Any) -> None:
        self.event = event

    def bind_game(self, game: Any) -> None:
        self.game = game

    def remember_name(self, user_id: str, name: str | None) -> None:
        if name and name.strip():
            self.names[user_id] = name.strip()
            self.unresolved_names.discard(user_id)

    async def send_entry(self, text: str) -> None:
        await self._send_markdown(entry_components(text, self.group_id))

    def _reply_reference(self, event: Any = None) -> dict[str, str]:
        event = event or self.event
        interaction = event.get_button_interaction()
        if interaction is not None:
            event_id = getattr(event.message_obj.raw_message, "event_id", None)
            if not event_id:
                raise ValueError("QQ 按钮事件缺少 event_id，无法回复")
            return {"event_id": event_id}
        msg_id = getattr(event.message_obj, "message_id", None)
        if not msg_id:
            raise ValueError("QQ 群消息缺少 msg_id，无法回复")
        return {"msg_id": msg_id}

    @staticmethod
    def _join_input_button() -> dict[str, Any]:
        return {
            "id": f"{BUTTON_PREFIX}join-input",
            "render_data": {"label": "加入游戏", "visited_label": "加入游戏", "style": 1},
            "action": {
                "type": 2,
                "permission": {"type": 2},
                "data": "/大富翁 加入",
                "enter": True,
                "unsupport_tips": "当前 QQ 版本不支持一键加入，请升级 QQ",
            },
        }

    async def _send_markdown(self, components: list[Any], *, join_input: bool = False,
                             amount_input: tuple[str, str] | None = None,
                             verify_images: bool = False, reply_event: Any = None,
                             auction_input: bool = False, show_utilities: bool = True) -> None:
        event = reply_event or self.event
        footer = utility_rows(self.group_id, self.game) if show_utilities else []
        chain = MessageChain(chain=components + footer, use_markdown_=True)
        content, *_ = await QQOfficialMessageEvent._parse_to_qqofficial(chain)
        if not content:
            raise ValueError("QQ 官方 Markdown 消息内容不能为空")
        keyboard = QQOfficialMessageEvent._parse_keyboard(chain)
        if join_input and self.game is not None and self.game.phase == "lobby":
            if keyboard is None:
                keyboard = {"content": {"rows": []}}
            rows = keyboard["content"]["rows"]
            if len(rows) >= 5:
                raise ValueError("报名按钮超过 QQ 键盘行数限制")
            rows.insert(0, {"buttons": [self._join_input_button()]})
        if amount_input:
            token, _user_id = amount_input
            if keyboard is None:
                keyboard = {"content": {"rows": []}}
            keyboard["content"]["rows"].insert(0, {"buttons": [{
                "id": f"{BUTTON_PREFIX}quote-input",
                "render_data": {"label": "填入报价", "visited_label": "填入报价", "style": 1},
                "action": {
                    "type": 2,
                    "permission": {"type": 2},
                    "data": f"/大富翁 报价 {token} ",
                    "enter": False,
                    "unsupport_tips": f"请发送 /大富翁 报价 {token} 金额",
                },
            }]})
        if auction_input and self.game and self.game.phase == "auction":
            if keyboard is None:
                keyboard = {"content": {"rows": []}}
            keyboard["content"]["rows"].insert(0, {"buttons": [{
                "id": f"{BUTTON_PREFIX}bid-input",
                "render_data": {"label": "输入出价", "visited_label": "输入出价", "style": 1},
                "action": {"type": 2, "permission": {"type": 2},
                           "data": f"/大富翁 出价 {self.game.auction_id} ", "enter": False,
                           "unsupport_tips": "请发送 /大富翁 出价 金额"},
            }]})
        if keyboard and len(keyboard["content"]["rows"]) > 5:
            raise ValueError("按钮超过 QQ 的五行限制")
        payload: dict[str, Any] = {
            "group_openid": self.group_id,
            "msg_type": 2,
            "markdown": {"content": content},
            "msg_seq": random.randint(1, 10000),
            **self._reply_reference(event),
        }
        if verify_images:
            payload["markdown"]["force_verify_image_resource"] = True
        if keyboard:
            payload["keyboard"] = keyboard
        await event.bot.api.post_group_message(**payload)

    async def member_name(self, user_id: str) -> str:
        if user_id in self.names:
            return self.names[user_id]
        http = getattr(getattr(self.event.bot, "api", None), "_http", None)
        if http is not None:
            try:
                from botpy.http import Route

                route = Route("GET", "/v2/groups/{group_openid}/members/{member_openid}",
                              group_openid=self.group_id, member_openid=user_id)
                response = await asyncio.wait_for(http.request(route), timeout=3)
                if isinstance(response, dict):
                    member = response.get("data", response)
                    if isinstance(member, dict):
                        for key in ("member_nickname", "nickname", "member_name", "display_name",
                                    "username", "name"):
                            name = member.get(key)
                            if isinstance(name, str) and name.strip():
                                self.remember_name(user_id, name)
                                return name.strip()
            except Exception as exc:
                LOG.debug("QQ group member profile unavailable: %s", exc)
        self.unresolved_names.add(user_id)
        return f"玩家{len(self.game.order) + 1 if self.game else 1}"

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
            return max(1.0, game.auction_deadline - time.monotonic())
        if game.debt is not None:
            remaining = max(1.0, game.debt.deadline - time.monotonic())
            return min(float(game.settings.choice_seconds), remaining) if game.phase == "trade" else remaining
        if game.phase == "manage_prompt":
            return float(game.settings.quick_manage_seconds)
        return float(game.settings.choice_seconds)

    @staticmethod
    def _rows(game: Any, choices: list[Choice]) -> list[Any]:
        choices = [choice for choice in choices
                   if choice.data.get("op") != "confirm_end" and not
                   (choice.data.get("op") == "query" and choice.data.get("cmd") in {"状态", "地图", "银行"})]
        if len(choices) > 6:
            raise ValueError("操作选项过多，请分页显示")
        buttons = []
        for index, choice in enumerate(choices):
            data = {"g": game.group_id, "n": game.game_id, "t": game.phase_token, **choice.data}
            buttons.append(Comp.Button(
                id=f"{BUTTON_PREFIX}{index}",
                label=choice.label[:10],
                action=Comp.Button.CallbackAction(data=data),
                style=Comp.Button.Style(choice.style),
            ))
        return [Comp.ActionRow(buttons=buttons[i:i + 2], action_timeout=QQOfficialIO._timeout(game))
                for i in range(0, len(buttons), 2)]

    async def group(self, message: str | list[dict[str, Any]], *, menu: str | None = None) -> None:
        components = self._components(message)
        rows = self._rows(self.game, menu_choices(self.game, menu)) if menu and self.game else []
        await self._send_markdown(components + rows, join_input=menu == "lobby",
                                  auction_input=menu == "auction")

    async def send_options(self, title: str, choices: list[Choice], *, show_utilities: bool = True) -> None:
        if not self.game:
            raise RuntimeError("QQ official game is not bound")
        components = [Comp.At(qq=str(self.event.get_sender_id())), Comp.Plain(" " + title)]
        rows = self._rows(self.game, choices)
        await self._send_markdown(components + rows, show_utilities=show_utilities)

    async def send_trade_input_prompt(self, token: str, user_id: str, detail: str) -> None:
        components = [Comp.Plain(detail + "\n"), Comp.At(qq=user_id),
                      Comp.Plain(" 点「填入报价」，在输入框末尾只补金额数字，然后发送。")]
        await self._send_markdown(components, amount_input=(token, user_id))

    async def _send_image_markdown(self, data: bytes, components: list[Any],
                                   *, auction_input: bool = False) -> None:
        # Capture the event/API once so upload, reply reference and cleanup agree.
        event = self.event
        api = event.bot.api
        image_id, reference, width, height = await self.materials.upload(api, data)
        try:
            image = Comp.Plain(f"![大富翁 #{width}px #{height}px]({reference})\n\n")
            await self._send_markdown([image, *components], verify_images=True, reply_event=event,
                                      auction_input=auction_input)
        finally:
            await self.materials.cleanup(api, image_id)

    async def send_state_update(self, board: bytes, message: list[dict[str, Any]],
                                *, menu: str | None = None) -> None:
        components = self._components(message)
        if menu and self.game:
            components.extend(self._rows(self.game, menu_choices(self.game, menu)))
        await self._send_image_markdown(board, components, auction_input=menu == "auction")

    async def image(self, data: bytes) -> None:
        await self._send_image_markdown(data, [])

    @staticmethod
    def render_board(game: Any) -> bytes:
        return render.render_board(game)

    @staticmethod
    def render_event(title: str, description: str) -> bytes:
        return render.render_event(title, description)
