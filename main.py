"""AstrBot command entry points for the OneBot v11 Monopoly game."""

from __future__ import annotations

import logging

import astrbot.api.star as star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.config.astrbot_config import AstrBotConfig

from .engine import GameManager, Settings, allowed
from .onebot import OneBotIO, command_parts, mentioned_user

LOG = logging.getLogger(__name__)


class MonopolyPlugin(star.Star):
    def __init__(self, context: star.Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = config
        self.manager = GameManager()

    async def terminate(self) -> None:
        await self.manager.shutdown()

    def _authorized(self, event: AstrMessageEvent, prefix: str) -> bool:
        return allowed(str(event.get_sender_id()),
                       self.config.get(f"{prefix}_whitelist", []),
                       self.config.get(f"{prefix}_blacklist", []))

    @staticmethod
    def _help() -> str:
        return (
            "大富翁：/大富翁 创建、加入、退出、开始、状态、地图、帮助、结束、重置。满员自动开局；至少 2 人后房主可手动开始。\n"
            "回合：机器人 @ 玩家后默认 2 秒自动掷骰并移动；落在空地时 /大富翁 购买 或 放弃；竞拍时 /大富翁 出价 <金额> 或 弃拍。\n"
            "管理：/大富翁 建房|卖房|抵押|赎回 <地块编号>；/大富翁 交易 @玩家 <给出地块或-> <给出现金> "
            "<索取地块或-> <索取现金>；对方 /大富翁 接受 或 拒绝；/大富翁 结束回合。\n"
            "监狱中可在自动掷骰前 /大富翁 保释；不保释则自动尝试掷双骰脱身。"
        )

    @filter.command("大富翁")
    async def monopoly(self, event: AstrMessageEvent):
        event.stop_event()
        try:
            result = await self._dispatch(event)
            if event.get_group_id() and await self.manager.take_send_failure(str(event.get_group_id())):
                notice = "群消息发送失败，但本群对局仍保留。可用 /大富翁 状态 查看进度。"
                result = f"{result}\n{notice}" if result else notice
        except Exception:
            LOG.exception("Monopoly command failed")
            result = "大富翁操作失败；本群对局状态已保留，请用 /大富翁 状态 查看。"
        if result:
            yield event.plain_result(result)

    async def _dispatch(self, event: AstrMessageEvent) -> str:
        parts = command_parts(event.message_obj.message, event.get_message_str())
        if not parts or parts[0] == "帮助":
            return self._help()
        command, *args = parts
        if not event.get_group_id():
            return "请在 QQ 群聊中使用大富翁指令。"
        if not hasattr(event, "bot") or not hasattr(event.bot, "call_action"):
            return "此插件仅支持 OneBot v11。"
        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        if command == "创建":
            if not self._authorized(event, "create"):
                return "你没有创建游戏的权限。"
            try:
                settings = Settings.from_mapping(self.config)
            except (ValueError, TypeError) as exc:
                return f"插件配置无效：{exc}"
            io = OneBotIO(event.bot, str(event.message_obj.self_id), group_id)
            return await self.manager.create(group_id, user_id, io, settings)
        if command == "加入":
            return await self.manager.join(group_id, user_id)
        if command == "退出":
            return await self.manager.leave(group_id, user_id)
        if command == "开始":
            return await self.manager.start(group_id, user_id)
        if command == "状态":
            return await self.manager.status(group_id)
        if command == "地图":
            return await self.manager.map(group_id)
        if command in {"结束", "重置"}:
            if not self._authorized(event, "end"):
                return "你没有结束或重置游戏的权限。"
            return await self.manager.end(group_id)
        actions = {"掷骰", "保释", "购买", "放弃", "出价", "弃拍", "建房", "卖房",
                   "抵押", "赎回", "交易", "接受", "拒绝", "结束回合"}
        if command not in actions:
            return f"未知指令：{command}。\n{self._help()}"
        target = mentioned_user(event.message_obj.message, str(event.message_obj.self_id))
        return await self.manager.action(group_id, user_id, command, args, target)
