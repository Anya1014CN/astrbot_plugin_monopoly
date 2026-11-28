"""AstrBot command entry points for the OneBot v11 Monopoly game."""

from __future__ import annotations

import logging

import astrbot.api.star as star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.config.astrbot_config import AstrBotConfig

from .engine import GameManager, Settings, allowed, trade_help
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
            "开局：/大富翁 创建；其他人 /大富翁 加入。至少 2 人后房主可 /大富翁 开始，满员也会自动开始。\n"
            "行动：轮到玩家后机器人自动掷骰。落在银行空地可 /大富翁 购买 或 /大富翁 放弃。"
            "竞拍示例：/大富翁 出价 100；退出竞拍：/大富翁 弃拍。\n"
            "经营示例：/大富翁 建房 01；也可把“建房”换成“卖房”“抵押”“赎回”。"
            "交易示例：/大富翁 交易 @对方 买 01 100（你付 ¥100 买对方 01 号地）；"
            "更多交易写法：/大富翁 帮助 交易。完成后 /大富翁 结束回合。\n"
            "监狱中可在自动掷骰前 /大富翁 保释。查询：/大富翁 状态、/大富翁 地图。"
            "结束本局：/大富翁 结束。"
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
        if not parts:
            return self._help()
        command, *args = parts
        if command == "帮助":
            return trade_help() if args and args[0] == "交易" else self._help()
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
