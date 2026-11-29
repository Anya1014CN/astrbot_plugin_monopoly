"""OneBot v11 message parsing and transport."""

from __future__ import annotations

import base64
from typing import Any

from . import render


def _kind(segment: Any) -> str:
    value = segment.get("type", "") if isinstance(segment, dict) else getattr(segment, "type", "")
    return str(value).lower().split(".")[-1]


def command_parts(message: list[Any], fallback: str) -> list[str]:
    chunks: list[str] = []
    for segment in message:
        if _kind(segment) in {"text", "plain"}:
            value = (segment.get("data", {}).get("text", "") if isinstance(segment, dict)
                     else getattr(segment, "text", ""))
            chunks.append(str(value))
    text = " ".join(chunks).strip() or fallback.strip()
    parts = text.split()
    if parts and parts[0].lstrip("/") == "大富翁":
        return parts[1:]
    return parts


def mentioned_user(message: list[Any], bot_id: str | None = None) -> str | None:
    mentions: list[str] = []
    for segment in message:
        if _kind(segment) != "at":
            continue
        qq = (segment.get("data", {}).get("qq") if isinstance(segment, dict)
              else getattr(segment, "qq", None))
        if qq is not None and str(qq).isdecimal() and str(qq) != bot_id:
            mentions.append(str(qq))
    return mentions[0] if len(mentions) == 1 else None


def _cq_message(message: list[dict[str, Any]]) -> str | None:
    parts: list[str] = []
    for segment in message:
        kind = segment.get("type")
        data = segment.get("data", {})
        if kind == "text":
            parts.append(str(data.get("text", "")).replace("&", "&amp;").replace("[", "&#91;").replace("]", "&#93;"))
        elif kind == "at" and str(data.get("qq", "")).isdecimal():
            parts.append(f"[CQ:at,qq={data['qq']}]")
        else:
            return None
    return "".join(parts)


class OneBotIO:
    def __init__(self, bot: Any, self_id: str, group_id: str) -> None:
        self.bot = bot
        self.self_id = str(self_id)
        self.group_id = str(group_id)

    @property
    def routing(self) -> dict[str, int]:
        return {"self_id": int(self.self_id)} if self.self_id.isdecimal() else {}

    @staticmethod
    def _check(result: Any) -> Any:
        if isinstance(result, dict) and (result.get("status") == "failed" or result.get("retcode", 0) != 0):
            raise RuntimeError("OneBot action failed")
        return result

    async def group(self, message: str | list[dict[str, Any]], *, menu: str | None = None) -> None:
        result = await self.bot.send_group_msg(
            group_id=int(self.group_id), message=message, **self.routing
        )
        try:
            self._check(result)
        except RuntimeError:
            fallback = _cq_message(message) if isinstance(message, list) else None
            if fallback is None:
                raise
            self._check(await self.bot.send_group_msg(
                group_id=int(self.group_id), message=fallback, **self.routing
            ))

    async def image(self, data: bytes) -> None:
        await self.send_images(data)

    async def send_images(self, *data: bytes) -> None:
        segments = [{"type": "image", "data": {"file": "base64://" + base64.b64encode(item).decode("ascii")}}
                    for item in data]
        await self.group(segments)

    async def send_state_update(self, board: bytes, status: bytes,
                                message: list[dict[str, Any]]) -> None:
        segments = [{"type": "image", "data": {"file": "base64://" + base64.b64encode(item).decode("ascii")}}
                    for item in (board, status)]
        segments.extend(message)
        await self.group(segments)

    async def member_name(self, user_id: str) -> str:
        result = self._check(await self.bot.call_action(
            "get_group_member_info", group_id=int(self.group_id), user_id=int(user_id),
            no_cache=True, **self.routing
        ))
        if isinstance(result, dict) and "data" in result:
            result = result["data"]
        if not isinstance(result, dict):
            raise ValueError("OneBot get_group_member_info did not return an object")
        name = result.get("card") or result.get("nickname")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("OneBot group member has no nickname")
        return name.strip()

    @staticmethod
    def render_board(game: Any) -> bytes:
        return render.render_board(game)

    @staticmethod
    def render_status(game: Any) -> bytes:
        return render.render_status(game)

    @staticmethod
    def render_event(title: str, description: str) -> bytes:
        return render.render_event(title, description)
