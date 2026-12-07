"""AstrBot command and QQ official button entry points."""

from __future__ import annotations

import logging
import secrets

import astrbot.api.star as star
import astrbot.api.message_components as Comp
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.config.astrbot_config import AstrBotConfig

from .buttons import Choice, wizard_choices
from .engine import GameManager, Settings, addressed_message, allowed, trade_help
from .errors import describe_error
from .onebot import OneBotIO, command_parts, mentioned_user

LOG = logging.getLogger(__name__)


class MonopolyPlugin(star.Star):
    def __init__(self, context: star.Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = config
        self.manager = GameManager()
        self.official_names: dict[tuple[str, str], str] = {}
        self.private_choices: dict[str, tuple[float, str, str, dict]] = {}

    async def terminate(self) -> None:
        await self.manager.shutdown()

    def _authorized(self, event: AstrMessageEvent, prefix: str) -> bool:
        return allowed(str(event.get_sender_id()),
                       self.config.get(f"{prefix}_whitelist", []),
                       self.config.get(f"{prefix}_blacklist", []))

    @staticmethod
    def _official(event: AstrMessageEvent) -> bool:
        return event.get_platform_name() in {"qq_official", "qq_official_webhook"}

    @staticmethod
    def _sender_name(event: AstrMessageEvent) -> str | None:
        raw = getattr(event.message_obj, "raw_message", None)
        raw_data = getattr(raw, "raw_data", None)
        author_data = raw_data.get("author", {}) if isinstance(raw_data, dict) else {}
        author = getattr(raw, "author", None)
        getter = getattr(event, "get_sender_group_nickname", None)
        try:
            group_name = getter() if callable(getter) else None
        except Exception:
            group_name = None
        candidates = [
            group_name,
            getattr(author, "member_nickname", None),
            getattr(author, "nickname", None),
            author_data.get("member_nickname") if isinstance(author_data, dict) else None,
            author_data.get("nickname") if isinstance(author_data, dict) else None,
            event.get_sender_name(),
        ]
        for name in candidates:
            if (isinstance(name, str) and name.strip() and
                    name.strip() != f"玩家{str(event.get_sender_id())[-6:]}"):
                return name.strip()
        return None

    def _bind_official_event(self, event: AstrMessageEvent) -> None:
        if self._official(event) and event.get_group_id():
            group_id = str(event.get_group_id())
            user_id = str(event.get_sender_id())
            name = self._sender_name(event)
            if name:
                self.official_names[group_id, user_id] = name
            game = self.manager.games.get(group_id)
            if game and hasattr(game.io, "bind_event"):
                game.io.bind_event(event)
                if name:
                    game.io.remember_name(user_id, name)
                    if user_id in game.players and user_id not in game.manual_names:
                        game.players[user_id].name = name

    def _official_name(self, event: AstrMessageEvent) -> str | None:
        return (self._sender_name(event) or self.official_names.get(
            (str(event.get_group_id()), str(event.get_sender_id()))))

    @staticmethod
    def _help(official: bool = False) -> str:
        if official:
            return (
                "房主可在至少 2 人报名后点「开始」，满员自动开局。\n"
                "机器人自动掷双骰。同点结算后续掷，连续三次同点入狱。踩到他人的未抵押地产会自动付租。\n"
                "空地可购买或竞拍。点击「输入出价」后只需补金额。\n"
                "建房和交易在私聊完成。点选地块，报价或补差时只需补金额。\n"
                "现金不足时可卖房、抵押或交易筹款。群内可随时点「状态」「地图」「银行」。"
            )
        return (
            "开局：/大富翁 创建；QQ 官方群友点击报名消息中的「加入游戏」一键报名，OneBot 群友发送 /大富翁 加入。至少 2 人后房主可 /大富翁 开始，满员也会自动开始。\n"
            "行动：机器人自动掷双骰。同点结算后自动续掷，连续三次同点直接入狱。落在银行空地可 /大富翁 购买 或 /大富翁 放弃。"
            "竞拍示例：/大富翁 出价 100；退出竞拍：/大富翁 弃拍。\n"
            "经营示例：/大富翁 建房 01；也可把“建房”换成“卖房”“抵押”“赎回”。"
            "交易示例：/大富翁 交易 @对方 买 01 100（你付 ¥100 买对方 01 号地）；"
            "更多交易写法：/大富翁 帮助 交易。完成后 /大富翁 结束回合。\n"
            "普通落地后可 /大富翁 经营，未操作会按提示自动结束回合。\n"
            "欠款有固定自救时限，可卖房、抵押、交易；/大富翁 清算 可提前清算。\n"
            "监狱中可在自动掷骰前 /大富翁 保释 或 /大富翁 出狱卡。查询：/大富翁 状态、/大富翁 地图、/大富翁 银行。"
            "结束本局：/大富翁 结束。\n"
            "昵称未显示时，发送 /大富翁 昵称 你的名字。"
        )

    @staticmethod
    def _entry() -> str:
        return (
            "**大富翁**\n\n"
            "创建房间后，群友点击「加入游戏」一键报名。\n\n"
            "至少 2 人时房主可开局，满员自动开局。"
        )

    def _reply(self, event: AstrMessageEvent, message: str):
        if not event.get_group_id() or not event.get_sender_id():
            return event.plain_result(message)
        components = []
        for part in addressed_message(message, str(event.get_sender_id())):
            if part["type"] == "at":
                components.append(Comp.At(qq=part["data"]["qq"]))
            else:
                components.append(Comp.Plain(part["data"]["text"]))
        if self._official(event):
            from .qqofficial import utility_rows
            components.extend(utility_rows(str(event.get_group_id()),
                                           self.manager.games.get(str(event.get_group_id()))))
        result = event.chain_result(components)
        if self._official(event):
            result.use_markdown_ = True
        return result

    @filter.command("大富翁")
    async def monopoly(self, event: AstrMessageEvent):
        event.stop_event()
        try:
            self._bind_official_event(event)
            if self._official(event) and event.get_group_id():
                from .qqofficial import QQOfficialIO, official_command_parts
                parts, _ = official_command_parts(event)
                if not parts and str(event.get_group_id()) not in self.manager.games:
                    await QQOfficialIO(event, str(event.get_group_id())).send_entry(self._entry())
                    return
            result = await self._dispatch(event)
            failure = (await self.manager.take_send_failure(str(event.get_group_id()))
                       if event.get_group_id() else None)
            if failure:
                notice = f"群消息发送失败：{failure}。本群对局仍保留。"
                result = f"{result}\n{notice}" if result else notice
        except Exception as exc:
            LOG.exception("Monopoly command failed")
            group_id = event.get_group_id()
            if group_id and str(group_id) in self.manager.games:
                result = f"大富翁操作失败：{describe_error(exc)}。本群对局状态已保留。"
            else:
                result = f"大富翁操作失败：{describe_error(exc)}。本群尚未创建游戏。"
        if result:
            yield (event.plain_result(result) if not self._official(event) and result in {self._help(), trade_help()}
                   else self._reply(event, result))

    async def _dispatch(self, event: AstrMessageEvent) -> str:
        official = self._official(event)
        if official:
            from .qqofficial import official_command_parts
            parts, mentions = official_command_parts(event)
        else:
            parts = command_parts(event.message_obj.message, event.get_message_str())
            mentions = []
        if not parts:
            if official and not event.get_group_id():
                return await self._private_dispatch(event, [])
            if official and event.get_group_id() and str(event.get_group_id()) in self.manager.games:
                return await self.manager.status(str(event.get_group_id()), str(event.get_sender_id()))
            return self._help(official=official)
        command, *args = parts
        if command == "帮助":
            if official:
                return self._help(official=True)
            return trade_help() if args and args[0] == "交易" else self._help()
        if not event.get_group_id():
            if official:
                return await self._private_dispatch(event, parts)
            return "请在 QQ 群聊中使用大富翁指令。"
        if not official and (not hasattr(event, "bot") or not hasattr(event.bot, "call_action")):
            return "此插件仅支持 OneBot v11 或 QQ 官方机器人。"
        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        if command == "创建":
            return await self._create_game(event)
        if command == "加入":
            return await self.manager.join(group_id, user_id,
                                           display_name=self._official_name(event) if official else None)
        if command == "退出":
            return await self.manager.leave(group_id, user_id)
        if command == "开始":
            return await self.manager.start(group_id, user_id)
        if command == "状态":
            return await self.manager.status(group_id, user_id)
        if command == "银行":
            return await self.manager.bank_status(group_id)
        if command == "地图":
            return await self.manager.map(group_id, user_id)
        if command == "昵称":
            return await self.manager.rename(group_id, user_id, " ".join(args))
        if command in {"结束", "重置"}:
            if not self._authorized(event, "end"):
                return "你没有结束或重置游戏的权限。"
            return await self.manager.end(group_id, user_id)
        actions = {"掷骰", "保释", "购买", "放弃", "出价", "弃拍", "经营", "建房", "卖房",
                   "报价", "出狱卡", "偿还", "清算",
                   "抵押", "赎回", "交易", "接受", "拒绝", "结束回合"}
        if command not in actions:
            return f"未知指令：{command}。\n{self._help()}"
        if official:
            game = self.manager.games.get(group_id)
            eligible = [user for user in mentions if game and user in game.active() and user != user_id]
            target = eligible[0] if len(eligible) == 1 else None
        else:
            target = mentioned_user(event.message_obj.message, str(event.message_obj.self_id))
        return await self.manager.action(group_id, user_id, command, args, target)

    async def _private_dispatch(self, event: AstrMessageEvent, parts: list[str]) -> str:
        openid = event.get_sender_id()
        msg_id = getattr(event.message_obj, "message_id", None)
        if not openid or not msg_id:
            return "QQ 单聊消息缺少用户标识或消息编号。"
        game = next((g for g in self.manager.games.values()
                     if getattr(g.io, "private_actions", False) and str(openid) in g.active()), None)
        if game is None:
            return "找不到你的 QQ 官方群对局。请先在游戏群加入，并从群内按钮打开单聊。"
        member = str(openid)
        game.io.private_replies[member] = msg_id
        if not parts:
            return await self._open_private(event, game, "菜单")
        if parts[0] == "对局":
            if len(parts) < 3 or parts[1] != game.game_id:
                return "这条单聊操作已过期，请重新打开菜单。"
            parts = parts[2:]
        command, *args = parts
        if command == "菜单操作":
            entry = self.private_choices.get(args[0]) if len(args) == 1 else None
            if not entry or entry[0] <= self.manager.clock() or entry[1:3] != (game.game_id, member):
                return ""
            if entry[3]["op"] == "command":
                del self.private_choices[args[0]]
            return await self._send_private_choices(game, member, entry[3])
        target = None
        if command == "交易" and args and args[0].isdecimal() and 1 <= int(args[0]) <= len(game.order):
            target = game.order[int(args.pop(0)) - 1]
        result = await self.manager.action(game.group_id, member, command, args, target, private=True,
                                           expected_game=game.game_id)
        if command == "交易" and result.startswith("无法私聊"):
            try:
                await game.io.private_message(member, result, [
                    ("重试发送", f"/大富翁 对局 {game.game_id} 交易 {game.order.index(target) + 1} {' '.join(args)}", True),
                ])
                return ""
            except Exception:
                return result
        return result

    async def _open_private(self, event: AstrMessageEvent, game, mode: str) -> str:
        member = str(event.get_sender_id())
        if game.phase == "lobby" or member not in game.active():
            return "只有进行中对局的玩家可以使用私聊操作。"
        step = {"建房": "deeds", "交易": "target", "菜单": "root"}[mode]
        try:
            return await self._send_private_choices(game, member, {"op": "nav", "step": step, "cmd": mode})
        except Exception as exc:
            notice = (f"QQ 单聊发送失败。{describe_error(exc)}。"
                      "请打开机器人单聊并发一条消息，再回群点「重试私聊」。")
            if not event.get_group_id():
                return notice
            try:
                await game.io.send_options(notice, [
                    Choice("重试私聊", {"op": "private_open", "mode": mode}, "primary"),
                ], show_utilities=False)
                return ""
            except Exception:
                return notice + " 也可再次点击原按钮。"

    async def _send_private_choices(self, game, member: str, data: dict) -> str:
        receipt = ""
        if data["op"] == "command":
            command, args = data["cmd"], data.get("args", [])
            # Use the same submission path for button-only trades and priced offers.
            if command != "交易":
                result = await self.manager.action(game.group_id, member, command, args, private=True,
                                                   expected_game=game.game_id)
                if not result.startswith("建造完成。"):
                    return result
                receipt = result
                data = {"op": "nav", "step": "deeds", "cmd": "建房"}
            else:
                result = await self.manager.action(game.group_id, member, command, args, data["to"],
                                                   private=True, expected_game=game.game_id)
                if result.startswith("无法私聊"):
                    await game.io.private_message(member, result, [
                        ("重试发送", self._private_choice_command(game, member, data), True),
                    ])
                    return ""
                return result
        try:
            title, choices = wizard_choices(game, member, data, private=True)
        except ValueError as exc:
            title, choices = str(exc), []
        if not choices:
            choices = [Choice("返回菜单", {"op": "nav", "step": "root"})]
        buttons = []
        for choice in choices:
            action = choice.data
            if action["op"] == "trade_input":
                player_number = game.order.index(action["to"]) + 1
                mode, tile = action["mode"], action["tile"]
                if mode in {"buy", "sell"}:
                    terms = f"{'买' if mode == 'buy' else '卖'} {tile:02d}"
                else:
                    terms = f"换 {tile:02d} {action['take']:02d} {'补' if mode == 'swap_pay' else '收'}"
                command = f"/大富翁 对局 {game.game_id} 交易 {player_number} {terms} "
                buttons.append((choice.label, command, False))
            else:
                buttons.append((choice.label, self._private_choice_command(game, member, action), True))
        try:
            await game.io.private_message(member, f"{receipt}\n\n{title}" if receipt else title, buttons)
        except Exception:
            if receipt:
                return receipt
            raise
        return ""

    def _private_choice_command(self, game, member: str, data: dict) -> str:
        now = self.manager.clock()
        self.private_choices = {code: entry for code, entry in self.private_choices.items()
                                if entry[0] > now}
        code = secrets.token_hex(8)
        self.private_choices[code] = (now + 300, game.game_id, member, data)
        return f"/大富翁 对局 {game.game_id} 菜单操作 {code}"

    async def _create_game(self, event: AstrMessageEvent) -> str:
        if not self._authorized(event, "create"):
            return "你没有创建游戏的权限。"
        try:
            settings = Settings.from_mapping(self.config)
        except (ValueError, TypeError) as exc:
            return f"插件配置无效：{exc}"
        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        official = self._official(event)
        if official:
            from .qqofficial import QQOfficialIO
            io = QQOfficialIO(event, group_id)
            io.remember_name(user_id, self._official_name(event))
        else:
            io = OneBotIO(event.bot, str(event.message_obj.self_id), group_id)
        return await self.manager.create(group_id, user_id, io, settings,
                                         display_name=self._official_name(event) if official else None)

    @filter.button_action()
    async def monopoly_button(self, event: AstrMessageEvent):
        interaction = event.get_button_interaction()
        if interaction is None or not interaction.action_id.startswith("monopoly:"):
            return
        event.stop_event()
        try:
            self._bind_official_event(event)
            await self._dispatch_button(event, interaction.data)
            failure = (await self.manager.take_send_failure(str(event.get_group_id()))
                       if event.get_group_id() else None)
            result = f"群消息发送失败：{failure}。本群对局仍保留。" if failure else ""
        except Exception as exc:
            LOG.exception("Monopoly button failed")
            result = f"按钮操作失败：{describe_error(exc)}。对局状态已保留。"
        if result:
            yield self._reply(event, result)

    async def _dispatch_button(self, event: AstrMessageEvent, data: object) -> str:
        if not self._official(event) or not event.get_group_id() or not isinstance(data, dict):
            return "此按钮只适用于 QQ 官方机器人群聊。"
        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        if data.get("op") == "create":
            if data.get("g") != group_id:
                return "这枚按钮来自其他群，请在本群重新打开游戏菜单。"
            return await self._create_game(event)
        if data.get("g") != group_id:
            return "这枚按钮来自其他群。"
        game = self.manager.games.get(group_id)
        operation = data.get("op")
        if operation == "query" and game and data.get("n") == game.game_id:
            if data.get("cmd") == "地图":
                return await self.manager.map(group_id, user_id)
            if data.get("cmd") == "状态":
                return await self.manager.status(group_id, user_id)
            if data.get("cmd") == "银行":
                return await self.manager.bank_status(group_id, user_id, expected_game=game.game_id)
            return "无效的查询按钮。"
        if operation == "cancel":
            return "已取消本次操作。"
        if not game:
            return "本群没有进行中的大富翁游戏。"
        if data.get("n") is not None and data.get("n") != game.game_id:
            return "这枚按钮属于已结束的对局，请查看最新游戏消息。"
        if operation == "private_open" and data.get("n") == game.game_id:
            mode = data.get("mode")
            if mode not in {"建房", "交易", "菜单"}:
                return "私聊菜单无效。"
            return await self._open_private(event, game, mode)
        if operation in {"confirm_cancel_room", "cancel_room"}:
            if data.get("n") != game.game_id:
                return "房间按钮已过期，请查看最新报名消息。"
            if game.phase != "lobby":
                return "游戏已经开始，取消房间按钮已失效；如需结束，请使用当前游戏的结束按钮。"
            if not self._authorized(event, "end"):
                return "你没有取消房间的权限。"
            if operation == "cancel_room":
                return await self.manager.end(group_id, user_id, expected_game_id=game.game_id,
                                              lobby_only=True)
            await game.io.send_options("确定取消本群报名房间吗？", [
                Choice("确认取消", {"op": "cancel_room"}, "danger"),
                Choice("继续报名", {"op": "cancel"}),
            ], show_utilities=False)
            return ""
        if operation in {"confirm_end", "end"}:
            if game.phase == "lobby":
                return "游戏尚未开始，请使用报名消息中的「取消房间」。"
            if not self._authorized(event, "end"):
                return "你没有结束游戏的权限。"
            if operation == "end":
                if data.get("n") != game.game_id:
                    return "结束确认已过期，请重新确认。"
                return await self.manager.end(group_id, user_id, expected_game_id=game.game_id)
            await game.io.send_options("确定要结束本群大富翁吗？", [
                Choice("确认结束", {"op": "end"}, "danger"),
                Choice("继续游戏", {"op": "cancel"}),
            ], show_utilities=False)
            return ""
        if data.get("n") != game.game_id or data.get("t") != game.phase_token:
            return "游戏已经进入下一阶段，请使用最新消息中的按钮。"
        if operation == "join":
            return "请点击最新报名消息中的「加入游戏」按钮。"
        if operation == "leave":
            return await self.manager.leave(group_id, user_id, expected_game=game.game_id)
        if operation == "start":
            return await self.manager.start(group_id, user_id, expected_game=game.game_id)
        if operation == "command":
            command = data.get("cmd")
            args = data.get("args", [])
            target = data.get("to")
            if not isinstance(command, str) or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                return "按钮内容无效，请使用最新消息中的按钮。"
            if target is not None and not isinstance(target, str):
                return "按钮内容无效，请使用最新消息中的按钮。"
            return await self.manager.action(group_id, user_id, command, args, target,
                                             expected_phase=data["t"], expected_game=game.game_id)
        if operation == "trade_input":
            return "请在私聊中发起交易。"
        if operation == "nav":
            if data.get("step") not in {"root", "deeds"} or data.get("cmd") == "建房":
                return "请使用群内最新的私聊建房或交易按钮。"
            async with self.manager.lock:
                if self.manager.games.get(group_id) is not game or game.phase not in {"manage", "debt"}:
                    return "经营阶段已经结束，请使用最新消息中的按钮。"
                if (data.get("t") != game.phase_token or self.manager.clock() >= game.phase_deadline or
                        (game.debt is not None and self.manager.clock() >= game.debt.deadline)):
                    return "按钮已过期，请使用最新消息中的按钮。"
                if user_id != game.current_id or game.players[user_id].bankrupt:
                    return "只有当前玩家可以选择经营操作。"
                try:
                    title, choices = wizard_choices(game, user_id, data)
                except ValueError as exc:
                    return str(exc)
                if not choices:
                    return title
                self.manager._touch(game)
                self.manager._phase(game, "debt" if game.debt else "manage", game.settings.choice_seconds)
                await game.io.send_options(title, choices)
            return ""
        return "未知按钮，请使用最新消息中的按钮。"
