"""Code-rendered board and event cards. All raster resources are bundled."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFont

from .board import BOARD, BOARD_SIDE, Tile, tile_label

if TYPE_CHECKING:
    from .engine import Game

ASSETS = Path(__file__).with_name("assets")
FONT = ASSETS / "font.ttf"
INK = "#20313b"
MUTED = "#4f626d"
PAPER = "#eef3f4"
COLORS = {
    "coral": "#ec6559", "amber": "#e6a12b", "lime": "#80b93e",
    "teal": "#169d9c", "blue": "#427fd1", "violet": "#9b65be",
}
TOKENS = ["#dc463b", "#1879c7", "#268044", "#914ab5", "#ca7109", "#344c5b"]
TILE_X0, TILE_Y0 = 90, 85
TILE_GAP = 4
TILE_WIDTH, TILE_HEIGHT = 220, 140
CORNER_WIDTH, CORNER_HEIGHT = 350, 210
RIGHT_CORNER_X = TILE_X0 + CORNER_WIDTH + (BOARD_SIDE - 1) * (TILE_WIDTH + TILE_GAP) + TILE_GAP
BOTTOM_CORNER_Y = TILE_Y0 + CORNER_HEIGHT + (BOARD_SIDE - 1) * (TILE_HEIGHT + TILE_GAP) + TILE_GAP
BOARD_IMAGE_SIZE = (
    RIGHT_CORNER_X + CORNER_WIDTH + TILE_X0,
    BOTTOM_CORNER_Y + CORNER_HEIGHT + TILE_Y0,
)
CENTER_RECT = (
    TILE_X0 + CORNER_WIDTH + TILE_GAP,
    TILE_Y0 + CORNER_HEIGHT + TILE_GAP,
    RIGHT_CORNER_X - TILE_GAP,
    BOTTOM_CORNER_Y - TILE_GAP,
)
TILE_FILLS = {
    "go": "#ffe09a", "chance": "#fff0b9", "community": "#d8edf6",
    "tax": "#ffdbbf", "rail": "#dce9fb", "utility": "#d6f0ef",
    "jail": "#e9dafa", "free": "#d8edc5", "goto_jail": "#ffd2ce",
}


@lru_cache(maxsize=16)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size)


@lru_cache(maxsize=8)
def _icon(name: str, size: int) -> Image.Image | None:
    path = ASSETS / (name + ".png")
    if not path.is_file():
        return None
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        return image.copy()


def _paste_icon(image: Image.Image, name: str, x: int, y: int, size: int) -> None:
    icon = _icon(name, size)
    if icon:
        image.alpha_composite(icon, (x + (size - icon.width) // 2, y + (size - icon.height) // 2))


def _png(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.convert("RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()


def _coords(index: int) -> tuple[int, int]:
    if index <= BOARD_SIDE:
        return BOARD_SIDE - index, BOARD_SIDE
    if index <= BOARD_SIDE * 2:
        return 0, BOARD_SIDE * 2 - index
    if index <= BOARD_SIDE * 3:
        return index - BOARD_SIDE * 2, 0
    return BOARD_SIDE, index - BOARD_SIDE * 3


def _tile_rect(index: int) -> tuple[int, int, int, int]:
    col, row = _coords(index)
    x = (TILE_X0 if col == 0 else RIGHT_CORNER_X if col == BOARD_SIDE else
         TILE_X0 + CORNER_WIDTH + TILE_GAP + (col - 1) * (TILE_WIDTH + TILE_GAP))
    y = (TILE_Y0 if row == 0 else BOTTOM_CORNER_Y if row == BOARD_SIDE else
         TILE_Y0 + CORNER_HEIGHT + TILE_GAP + (row - 1) * (TILE_HEIGHT + TILE_GAP))
    if col in {0, BOARD_SIDE} and row in {0, BOARD_SIDE}:
        width, height = CORNER_WIDTH, CORNER_HEIGHT
    else:
        width, height = TILE_WIDTH, TILE_HEIGHT
    return x, y, width, height


def _tile_icon(tile: Tile) -> str | None:
    if tile.kind == "rail":
        return "train"
    if tile.kind in {"chance", "community"}:
        return "card"
    if tile.kind in {"go", "tax"}:
        return "money"
    if tile.kind == "jail":
        return "lock"
    if tile.kind == "free":
        return "parking"
    if tile.kind == "goto_jail":
        return "police"
    if tile.kind == "utility":
        return "water" if "水" in tile.name else "electric"
    if tile.kind == "street":
        return "house"
    return None


def _fit(draw: ImageDraw.ImageDraw, text: str, max_width: int, size: int) -> ImageFont.FreeTypeFont:
    while size > 12 and draw.textbbox((0, 0), text, font=_font(size))[2] > max_width:
        size -= 1
    return _font(size)


def _arrow(draw: ImageDraw.ImageDraw, side: str, center: float, edge: int,
           number: int, color: str, dense: bool, current: bool) -> None:
    half = 10 if dense else 16
    reach = 40 if dense else 50
    gap = 3
    if side == "top":
        points = [(center - half, edge - reach), (center + half, edge - reach),
                  (center + half, edge - 18), (center, edge - gap), (center - half, edge - 18)]
        label = (center, edge - reach + 15)
    elif side == "bottom":
        points = [(center - half, edge + reach), (center + half, edge + reach),
                  (center + half, edge + 18), (center, edge + gap), (center - half, edge + 18)]
        label = (center, edge + reach - 15)
    elif side == "left":
        points = [(edge - reach, center - half), (edge - reach, center + half),
                  (edge - 18, center + half), (edge - gap, center), (edge - 18, center - half)]
        label = (edge - reach + 15, center)
    else:
        points = [(edge + reach, center - half), (edge + reach, center + half),
                  (edge + 18, center + half), (edge + gap, center), (edge + 18, center - half)]
        label = (edge + reach - 15, center)
    if current:
        draw.line(points + [points[0]], fill="#ffd34d", width=9, joint="curve")
    draw.polygon(points, fill=color)
    draw.line(points + [points[0]], fill=INK, width=3)
    draw.text(label, str(number), font=_font(15 if dense else 20), fill="white", anchor="mm",
              stroke_width=1, stroke_fill=INK)


def _player_arrows(draw: ImageDraw.ImageDraw, game: Game, tile: Tile,
                   x: int, y: int, cell_w: int, cell_h: int,
                   numbers: dict[str, int]) -> None:
    players = [p for p in game.order if not game.players[p].bankrupt and game.players[p].position == tile.index]
    if not players:
        return
    col, row = _coords(tile.index)
    side = "top" if row == 0 else "bottom" if row == BOARD_SIDE else "left" if col == 0 else "right"
    dense = len(players) > 4
    spacing = 12 if dense else 16 if len(players) == 4 else 24 if len(players) == 3 else 32
    center = (x + cell_w / 2 if side in {"top", "bottom"} else y + cell_h / 2)
    start = center - (len(players) - 1) * spacing / 2
    edge = y if side == "top" else y + cell_h if side == "bottom" else x if side == "left" else x + cell_w
    for n, player_id in enumerate(players):
        _arrow(draw, side, start + n * spacing, edge, numbers[player_id],
               TOKENS[(numbers[player_id] - 1) % len(TOKENS)], dense,
               game.phase not in {"lobby", "finished"} and player_id == game.current_id)


def _phase_status(game: Game) -> tuple[str, str]:
    if game.phase == "finished":
        return "对局结束", "最终资产、地产和玩家位置已结算"
    if game.phase == "lobby":
        return "等待报名", f"已加入 {len(game.order)} / {game.settings.player_count} 人"
    current = game.players[game.current_id].name
    if game.phase == "roll":
        delay = (game.settings.jail_roll_delay_seconds if game.players[game.current_id].jailed
                 else game.settings.roll_delay_seconds)
        return "即将自动掷骰", (f"当前玩家：{current} · "
                          f"{delay} 秒后掷骰 · "
                          f"位于 {BOARD[game.players[game.current_id].position].name}")
    if game.phase == "buy" and game.pending_tile is not None:
        tile = BOARD[game.pending_tile]
        return "等待购地", f"{current} 可购买 {tile.index:02d} {tile_label(tile)} · ¥{game.price(tile.index)}"
    if game.phase == "auction" and game.pending_tile is not None:
        tile = BOARD[game.pending_tile]
        high = max(game.bids.values(), default=0)
        bidder = next((game.players[p].name for p, bid in game.bids.items() if bid == high), "暂无")
        return "地产竞拍", f"{tile.index:02d} {tile_label(tile)} · 最高出价 ¥{high}（{bidder}）"
    if game.phase == "trade" and game.trade:
        trade = game.trade
        received = "、".join(part for part in (
            tile_label(BOARD[trade.give_tile]) if trade.give_tile is not None else "",
            f"¥{trade.give_cash}" if trade.give_cash else "") if part) or "无"
        given = "、".join(part for part in (
            tile_label(BOARD[trade.take_tile]) if trade.take_tile is not None else "",
            f"¥{trade.take_cash}" if trade.take_cash else "") if part) or "无"
        return "交易待确认", f"等待 {game.players[trade.to_id].name}：获得 {received}；交出 {given}"
    return "资产管理", f"当前玩家：{current} · 可建房、卖房、抵押、赎回或结束回合"


def _asset_badges(draw: ImageDraw.ImageDraw, game: Game,
                  user_id: str, x: int, y: int, right: int, *, paint: bool = True) -> int:
    owned = [(index, deed) for index, deed in game.deeds.items() if deed.owner == user_id]
    if not owned:
        if paint:
            draw.text((x, y), "暂无地产", font=_font(18), fill=MUTED)
        return 24
    start_x, start_y = x, y
    for index, deed in owned:
        tile = BOARD[index]
        suffix = " · 酒店" if deed.buildings == 5 else f" · 房{deed.buildings}" if deed.buildings else ""
        suffix += " · 抵押" if deed.mortgaged else ""
        label = f"{index:02d} {tile.name}{suffix}"
        if deed.acquisition_price is not None:
            if deed.acquisition_method == "购入":
                detail = f"直接购入花 ¥{deed.acquisition_price}"
            elif deed.acquisition_method == "竞拍":
                detail = f"竞拍花 ¥{deed.acquisition_price}"
            elif deed.acquisition_method == "交易" and deed.acquired_from in game.order:
                seller_number = game.order.index(deed.acquired_from) + 1
                detail = f"从{seller_number}号玩家购入花 ¥{deed.acquisition_price}"
            else:
                detail = f"{deed.acquisition_method}花 ¥{deed.acquisition_price}"
        else:
            detail = deed.acquisition_method or "来源未记录"
        width = max(draw.textbbox((0, 0), label, font=_font(16))[2],
                    draw.textbbox((0, 0), detail, font=_font(14))[2]) + 23
        if x + width > right:
            x, y = start_x, y + 50
        if paint:
            fill = "#ffe4df" if deed.mortgaged else "#eef3f5"
            draw.rounded_rectangle((x, y, x + width, y + 43), radius=3,
                                   fill=fill, outline="#bccbd1", width=1)
            draw.rectangle((x + 2, y + 2, x + 7, y + 41), fill=COLORS.get(tile.color, "#506874"))
            draw.text((x + 13, y + 1), label, font=_font(16), fill=INK)
            draw.text((x + 13, y + 23), detail, font=_font(14), fill=MUTED)
        x += width + 7
    return y - start_y + 43


def render_board(game: Game) -> bytes:
    image = Image.new("RGBA", BOARD_IMAGE_SIZE, PAPER)
    draw = ImageDraw.Draw(image)
    player_colors = {player_id: TOKENS[i % len(TOKENS)] for i, player_id in enumerate(game.order)}
    player_numbers = {player_id: i + 1 for i, player_id in enumerate(game.order)}
    draw.rounded_rectangle((64, 58, BOARD_IMAGE_SIZE[0] - 68, BOARD_IMAGE_SIZE[1] - 65),
                           radius=16, fill="#d7e2e5")
    for tile in BOARD:
        x, y, tile_w, tile_h = _tile_rect(tile.index)
        deed = game.deeds.get(tile.index)
        border = player_colors[deed.owner] if deed and deed.owner else "#506874"
        draw.rounded_rectangle((x, y, x + tile_w, y + tile_h), radius=5,
                               fill=TILE_FILLS.get(tile.kind, "#ffffff"), outline=border,
                               width=4 if deed and deed.owner else 2)
        if tile.kind == "street":
            draw.rectangle((x + 5, y + 5, x + tile_w - 5, y + 18), fill=COLORS[tile.color])
        present = [p for p in game.order if not game.players[p].bankrupt and game.players[p].position == tile.index]
        label = f"{tile.index:02d} {tile.name}"
        draw.text((x + 8, y + (21 if tile.kind == "street" else 9)), label, fill=INK,
                  font=_fit(draw, label, tile_w - (44 if present else 16), 19))
        if tile.kind == "street":
            details = f"基础租 ¥{tile.rent[0]} · 建 ¥{tile.house_cost}"
            draw.text((x + 8, y + 57), details, fill=MUTED,
                      font=_fit(draw, details, tile_w - (55 if present else 16), 15))
        icon_name = _tile_icon(tile)
        if icon_name and not present and not (tile.purchasable and deed and deed.owner):
            size = 40 if not tile.purchasable else 28
            icon_x = x + (tile_w - size) // 2 if not tile.purchasable else x + tile_w - size - 9
            _paste_icon(image, icon_name, icon_x, y + (tile_h - size) // 2, size)
        if tile.purchasable:
            if deed and deed.owner:
                owner = deed.owner
                owner_y = y + tile_h - 45
                draw.rectangle((x + 8, owner_y, x + 21, owner_y + 13), fill=player_colors[owner])
                owner_name = game.players[owner].name
                max_name = 4 if present else min(12, (tile_w - 50) // 15)
                short_name = (owner_name if len(owner_name) <= max_name else
                              owner_name[:max_name - 1] + "…")
                owner_label = f"{player_numbers[owner]}号 {short_name}"
                draw.text((x + 27, owner_y - 4), owner_label,
                          font=_fit(draw, owner_label, tile_w - (68 if present else 34), 16), fill=INK)
            else:
                draw.text((x + 8, y + tile_h - 48), "归银行", font=_font(16), fill=MUTED)
            draw.text((x + 8, y + tile_h - 23), f"¥{game.price(tile.index)}", font=_font(17), fill=INK)
        else:
            captions = {"go": "+¥200", "jail": "探访 / 关押",
                        "free": (f"奖励 ¥{game.settings.free_parking_bonus}"
                                 if game.settings.free_parking_bonus else "免费休息"),
                        "goto_jail": "立即入狱", "tax": "-¥100", "chance": "抽取事件",
                        "community": "抽取事件"}
            caption = captions.get(tile.kind, "")
            if caption:
                draw.text((x + 8, y + tile_h - 22), caption,
                          font=_fit(draw, caption, tile_w - 16, 14), fill=INK)
        if deed and deed.buildings:
            build = "酒店" if deed.buildings == 5 else f"房{deed.buildings}"
            draw.rounded_rectangle((x + tile_w - 62, y + tile_h - 24,
                                    x + tile_w - 5, y + tile_h - 4), radius=3, fill=INK)
            draw.text((x + tile_w - 56, y + tile_h - 24), build, font=_font(14), fill="white")
        if deed and deed.mortgaged:
            draw.rounded_rectangle((x + tile_w - 62, y + tile_h - 24,
                                    x + tile_w - 5, y + tile_h - 4), radius=3, fill="#b52e29")
            draw.text((x + tile_w - 56, y + tile_h - 24), "抵押", font=_font(14), fill="white")
        if present:
            marker = player_colors[present[0]] if len(present) == 1 else INK
            marker_y = y + (tile_h - 30) // 2
            draw.ellipse((x + tile_w - 38, marker_y, x + tile_w - 8, marker_y + 30),
                         fill=marker, outline="white", width=2)
            draw.text((x + tile_w - 23, marker_y + 15), str(player_numbers[present[0]]) if len(present) == 1
                      else str(len(present)), font=_font(17), fill="white", anchor="mm")
            if game.phase != "lobby" and game.current_id in present:
                draw.rounded_rectangle((x + 3, y + 3, x + tile_w - 3, y + tile_h - 3),
                                       radius=5, outline="#e0a521", width=4)
    for tile in BOARD:
        x, y, tile_w, tile_h = _tile_rect(tile.index)
        _player_arrows(draw, game, tile, x, y, tile_w, tile_h, player_numbers)

    inner_left, inner_top, inner_right, inner_bottom = CENTER_RECT
    panel_width = 1300
    panel_height = 265 + len(game.order) * 95
    left = (inner_left + inner_right - panel_width) // 2
    top = (inner_top + inner_bottom - panel_height) // 2
    right, bottom = left + panel_width, top + panel_height
    draw.rounded_rectangle((left, top, right, bottom), radius=9, fill="white")
    draw.rounded_rectangle((left, top, right, top + 155), radius=9, fill=INK)
    draw.rectangle((left, top + 143, right, top + 155), fill=INK)
    draw.text((left + 36, top + 21), "大富翁", font=_font(53), fill="white")
    _paste_icon(image, "dice", right - 113, top + 24, 64)
    draw.text((left + 38, top + 102), f"第 {game.round_no or 0} 轮",
              font=_font(25), fill="#e6f0f2")
    draw.text((left + 38, top + 170), "玩家资产", font=_font(25), fill=INK)
    draw.line((left + 38, top + 211, right - 38, top + 211), fill="#c2d1d6", width=2)
    row_step = 95
    for n, player_id in enumerate(game.order):
        player = game.players[player_id]
        y = top + 225 + n * row_step
        if player_id == game.current_id and game.phase not in {"lobby", "finished"}:
            draw.rounded_rectangle((left + 22, y - 5, right - 22, y + row_step - 9),
                                   radius=5, fill="#e4f3dd")
        draw.ellipse((left + 38, y + 12, left + 80, y + 54), fill=player_colors[player_id])
        draw.text((left + 59, y + 33), str(player_numbers[player_id]),
                  font=_font(22), fill="white", anchor="mm")
        name = player.name[:12]
        draw.text((left + 94, y + 9), name, font=_fit(draw, name, 280, 27), fill=INK)
        state = "已破产" if player.bankrupt else ("监狱" if player.jailed else f"{player.position:02d} {BOARD[player.position].name}")
        draw.text((left + 94, y + 47), state, font=_fit(draw, state, 280, 20), fill=INK)
        draw.text((right - 285, y + 9), f"现金 ¥{player.cash}", font=_font(22), fill=INK)
        draw.text((right - 285, y + 44), f"净资产 ¥{game.net_worth(player_id)}", font=_font(18), fill=MUTED)
        if n < len(game.order) - 1:
            draw.line((left + 94, y + row_step - 5, right - 38, y + row_step - 5),
                      fill="#d3dee1", width=1)
    return _png(image)


def render_status(game: Game) -> bytes:
    asset_top = 190
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    row_heights = [max(148, 37 + _asset_badges(probe, game, user_id, 374, 0, 1150,
                                               paint=False) + 15) for user_id in game.order]
    image = Image.new("RGBA", (1240, asset_top + sum(row_heights) + 52), PAPER)
    draw = ImageDraw.Draw(image)
    player_colors = {player_id: TOKENS[i % len(TOKENS)] for i, player_id in enumerate(game.order)}
    player_numbers = {player_id: i + 1 for i, player_id in enumerate(game.order)}
    phase, detail = _phase_status(game)
    draw.rounded_rectangle((64, 32, 1176, 122), radius=8, fill=INK)
    draw.text((86, 48), phase, font=_font(27), fill="#ffd34d")
    draw.text((86, 86), detail, font=_fit(draw, detail, 1054, 19), fill="white")
    draw.text((68, 146), "玩家地产与状态", font=_font(27), fill=INK)
    draw.text((955, 154), "编号对应地图外圈标记", font=_font(16), fill=MUTED)
    y = asset_top
    for n, user_id in enumerate(game.order):
        player = game.players[user_id]
        row_height = row_heights[n]
        draw.rounded_rectangle((64, y, 1176, y + row_height - 8), radius=6,
                               fill="#ffffff" if n % 2 == 0 else "#e8eff1")
        draw.rectangle((64, y, 73, y + row_height - 8), fill=player_colors[user_id])
        draw.ellipse((88, y + 20, 126, y + 58), fill=player_colors[user_id])
        draw.text((107, y + 39), str(player_numbers[user_id]), font=_font(21),
                  fill="white", anchor="mm")
        draw.text((140, y + 18), player.name[:12], font=_fit(draw, player.name[:12], 205, 21), fill=INK)
        status = ("已破产" if player.bankrupt else
                  "对局结束" if game.phase == "finished" else
                  f"监狱中 {player.jail_attempts}/3" if player.jailed else
                  "当前行动" if user_id == game.current_id and game.phase not in {"lobby", "finished"} else "等待中")
        draw.text((90, y + 69), f"{status} · {player.position:02d} {BOARD[player.position].name}",
                  font=_fit(draw, f"{status} · {player.position:02d} {BOARD[player.position].name}", 260, 17), fill=MUTED)
        draw.text((90, y + 103), f"现金 ¥{player.cash}   净资产 ¥{game.net_worth(user_id)}",
                  font=_fit(draw, f"现金 ¥{player.cash}   净资产 ¥{game.net_worth(user_id)}", 264, 17), fill=INK)
        owned_count = sum(deed.owner == user_id for deed in game.deeds.values())
        draw.text((374, y + 10), f"地产 {owned_count} 处", font=_font(17), fill=MUTED)
        _asset_badges(draw, game, user_id, 374, y + 37, 1150)
        y += row_height
    return _png(image)


def render_event(title: str, description: str) -> bytes:
    image = Image.new("RGBA", (900, 460), PAPER)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, 876, 436), radius=10, fill="white", outline=INK, width=3)
    draw.rectangle((24, 24, 876, 45), fill=COLORS["amber"])
    _paste_icon(image, "card", 74, 92, 96)
    draw.text((200, 93), title, font=_fit(draw, title, 600, 47), fill=INK)
    draw.line((76, 208, 824, 208), fill=COLORS["amber"], width=4)
    draw.text((76, 244), description, font=_fit(draw, description, 748, 29), fill=INK)
    draw.text((76, 372), "大富翁 · 事件", font=_font(18), fill=MUTED)
    return _png(image)
