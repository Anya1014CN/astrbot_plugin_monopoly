"""Platform-neutral choices for the QQ official inline keyboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .board import BOARD, color_group, tile_label
from .engine import Game, building_restriction


@dataclass(frozen=True)
class Choice:
    label: str
    data: dict[str, Any] = field(default_factory=dict)
    style: str = "default"


def _command(label: str, command: str, *args: str, style: str = "default") -> Choice:
    return Choice(label, {"op": "command", "cmd": command, "args": list(args)}, style)


def _query(label: str, command: str) -> Choice:
    return Choice(label, {"op": "query", "cmd": command})


def menu_choices(game: Game, menu: str) -> list[Choice]:
    if game.phase == "finished":
        return []
    if menu == "lobby":
        if game.phase != "lobby":
            return []
        choices = [Choice("退出报名", {"op": "leave"})]
        if len(game.players) >= 2:
            choices.append(Choice("开始", {"op": "start"}, "primary"))
        choices.append(Choice("取消房间", {"op": "confirm_cancel_room"}, "danger"))
        return choices
    if menu == "roll":
        choices = []
        if game.players[game.current_id].jailed:
            choices.append(_command("保释 ¥50", "保释", style="primary"))
            if game.players[game.current_id].jail_cards:
                choices.append(_command("使用免出狱卡", "出狱卡", style="success"))
        choices.extend((_query("地图", "地图"), _query("状态", "状态"),
                        Choice("结束游戏", {"op": "confirm_end"}, "danger")))
        return choices
    if menu == "buy":
        return [
            _command("购买地产", "购买", style="success"),
            _command("放弃竞拍", "放弃"),
            _query("地图", "地图"),
        ]
    if menu == "auction":
        return [_command("弃拍", "弃拍")]
    if menu == "rent":
        return [_command("收租", "收租", style="success"),
                _command("掷骰", "下位掷骰", style="primary")]
    if menu == "inherit":
        return [_command("立即赎回", "继承赎回", style="success"),
                _command("先付利息", "继承付息")]
    if menu == "manage_prompt":
        return [
            _command("进入经营", "经营", style="primary"),
            _command("继续掷骰" if game.extra_roll else "结束回合", "结束回合", style="success"),
            _query("地图", "地图"),
        ]
    if menu == "debt":
        return [Choice("卖房筹款", {"op": "nav", "step": "deeds", "cmd": "卖房"}),
                Choice("抵押筹款", {"op": "nav", "step": "deeds", "cmd": "抵押"}),
                Choice("私聊交易" if getattr(game.io, "private_actions", False) else "交易筹款",
                       {"op": "private_open", "mode": "交易"} if getattr(game.io, "private_actions", False)
                       else {"op": "nav", "step": "target"}, "primary"),
                _command("偿还欠款", "偿还", style="success"),
                _command("自动清算", "清算", style="danger")]
    if menu == "manage":
        return [
            Choice("私聊建房" if getattr(game.io, "private_actions", False) else "建房",
                   {"op": "private_open", "mode": "建房"} if getattr(game.io, "private_actions", False)
                   else {"op": "nav", "step": "deeds", "cmd": "建房"}),
            Choice("卖房", {"op": "nav", "step": "deeds", "cmd": "卖房"}),
            Choice("抵押", {"op": "nav", "step": "deeds", "cmd": "抵押"}),
            Choice("赎回", {"op": "nav", "step": "deeds", "cmd": "赎回"}),
            Choice("私聊交易" if getattr(game.io, "private_actions", False) else "交易",
                   {"op": "private_open", "mode": "交易"} if getattr(game.io, "private_actions", False)
                   else {"op": "nav", "step": "target"}, "primary"),
            _command("继续掷骰" if game.extra_roll else "结束回合", "结束回合", style="success"),
            _query("地图", "地图"),
            _query("状态", "状态"),
            Choice("结束游戏", {"op": "confirm_end"}, "danger"),
        ]
    if menu == "trade_confirm":
        return [
            _command("接受交易", "接受", style="success"),
            _command("拒绝交易", "拒绝", style="danger"),
            _query("状态", "状态"),
        ]
    return []


def _tradable(game: Game, owner: str) -> list[int]:
    indices = []
    for index, deed in game.deeds.items():
        if deed.owner != owner or deed.mortgaged or deed.buildings:
            continue
        tile = BOARD[index]
        if tile.kind == "street" and any(game.deeds[i].buildings for i in color_group(tile.color)):
            continue
        indices.append(index)
    return indices


def _deed_label(index: int) -> str:
    return f"{index:02d} {BOARD[index].name}"[:10]


def _page(choices: list[Choice], data: dict[str, Any], back: Choice) -> list[Choice]:
    page = data.get("page", 0)
    if not isinstance(page, int) or page < 0:
        raise ValueError("无效的按钮页码")
    start = page * 3
    if start >= len(choices) and page:
        raise ValueError("按钮页面已过期，请重新选择")
    visible = choices[start:start + 3]
    base = {key: value for key, value in data.items()
            if key in {"op", "step", "cmd", "to", "mode", "tile", "take"}}
    if page:
        visible.append(Choice("上一页", {**base, "page": page - 1}))
    if start + 3 < len(choices):
        visible.append(Choice("下一页", {**base, "page": page + 1}))
    visible.append(back)
    return visible


def wizard_choices(game: Game, user_id: str, data: dict[str, Any], *,
                   private: bool = False) -> tuple[str, list[Choice]]:
    step = data.get("step")
    if step == "root":
        if private:
            return "请选择私聊操作。", [
                Choice("建房", {"op": "nav", "step": "deeds", "cmd": "建房"}),
                Choice("交易", {"op": "nav", "step": "target"}),
            ]
        return "选择经营操作", menu_choices(game, "debt" if game.debt else "manage")
    if step == "deeds":
        command = data.get("cmd")
        if command not in {"建房", "卖房", "抵押", "赎回"}:
            raise ValueError("无效的经营操作")
        if game.debt and (not private or game.current_id == user_id) and command not in {"卖房", "抵押"}:
            raise ValueError("欠款自救中只能卖房、抵押或交易筹款。")
        owned = [(index, deed) for index, deed in game.deeds.items() if deed.owner == user_id]
        if command == "建房":
            indices = [i for i, _ in owned if building_restriction(game, user_id, i) is None]
        elif command == "卖房":
            indices = [i for i, deed in owned if deed.buildings]
        elif command == "抵押":
            indices = [i for i, deed in owned if not deed.mortgaged]
        else:
            indices = [i for i, deed in owned if deed.mortgaged]
        choices = [_command(_deed_label(i), command, str(i)) for i in indices]
        if command == "建房":
            if not choices:
                return ("当前没有可建房的地产。需要拥有未抵押的同色整组、均衡建造、"
                        "未到酒店上限，并有足够现金。"), []
            title = "请选择要建房的地产。"
        else:
            title = f"请选择要{command}的地产。"
        return title, _page(choices, data, Choice("返回经营", {"op": "nav", "step": "root"}))
    if step == "target":
        others = [p for p in game.active() if p != user_id]
        return ("请选择交易玩家。",
                [Choice(game.players[p].name[:10], {"op": "nav", "step": "mode", "to": p})
                 for p in others] + [Choice("返回菜单" if private else "返回经营",
                                             {"op": "nav", "step": "root"})])
    target = data.get("to")
    if target not in game.active() or target == user_id:
        raise ValueError("交易对象已经离场，请重新选择")
    if step == "mode":
        modes = ((("卖地", "sell"), ("换地", "swap")) if game.debt and not private else
                 (("买地", "buy"), ("卖地", "sell"), ("换地", "swap"),
                  ("索取", "request"), ("赠送", "gift")))
        return (f"请选择与 {game.players[target].name} 的交易方式。",
                [Choice(label, {"op": "nav", "step": "asset", "to": target, "mode": mode})
                 for label, mode in modes])
    mode = data.get("mode")
    if mode not in {"buy", "sell", "swap", "request", "gift"}:
        raise ValueError("无效的交易方式")
    if step == "asset":
        owner = target if mode in {"buy", "request"} else user_id
        indices = _tradable(game, owner)
        owner_name = game.players[owner].name
        next_step = "price" if mode in {"buy", "sell"} else "swap_target" if mode == "swap" else "gift_offer"
        choices = []
        for index in indices:
            payload = {"op": "nav", "step": next_step, "to": target, "mode": mode, "tile": index}
            if next_step == "gift_offer":
                payload = {"op": "command", "cmd": "交易", "to": target,
                           "args": ["索取地块" if mode == "request" else "赠送地块", str(index)]}
            choices.append(Choice(_deed_label(index), payload))
        return (("请在下方选择你可交易的地产。" if owner == user_id else
                 f"请在下方选择 {owner_name} 可交易的地产。")
                if choices else f"{owner_name} 暂无可交易地产。",
                _page(choices, data, Choice("返回", {"op": "nav", "step": "mode", "to": target})))
    tile = data.get("tile")
    if not isinstance(tile, int) or tile not in game.deeds:
        raise ValueError("地块已失效，请重新选择")
    if step == "swap_target" and mode == "swap":
        indices = _tradable(game, target)
        return (f"用 {tile_label(BOARD[tile])} 换哪块地产？",
                _page([Choice(_deed_label(i), {"op": "nav", "step": "swap_price", "to": target,
                                         "mode": "swap", "tile": tile, "take": i})
                 for i in indices], data,
                 Choice("返回", {"op": "nav", "step": "asset", "to": target, "mode": "swap"})))
    if step == "price" and mode in {"buy", "sell"}:
        return (f"{tile_label(BOARD[tile])}：请输入交易金额。",
                [Choice("输入金额", {"op": "trade_input", "to": target,
                                      "mode": mode, "tile": tile}, "primary"),
                 Choice("返回", {"op": "nav", "step": "asset", "to": target, "mode": mode})])
    if step == "swap_price" and mode == "swap":
        take = data.get("take")
        if not isinstance(take, int) or take not in game.deeds:
            raise ValueError("地块已失效，请重新选择")
        choices = [Choice("直接交换", {"op": "command", "cmd": "交易", "to": target,
                                   "args": ["换", str(tile), str(take)]})]
        choices.extend((
            Choice("输入我补金额", {"op": "trade_input", "to": target, "mode": "swap_pay",
                              "tile": tile, "take": take}, "primary"),
            Choice("输入对方补金额", {"op": "trade_input", "to": target, "mode": "swap_receive",
                                "tile": tile, "take": take}),
        ))
        title = (f"{tile_label(BOARD[tile])} 换 {tile_label(BOARD[take])}："
                 "请选择是否补差价，金额由你输入。")
        return title, choices
    raise ValueError("按钮步骤已失效，请重新打开经营菜单")
