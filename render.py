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
    "brown": "#794630", "cyan": "#75c8e8", "pink": "#db65bb", "orange": "#ed831c",
    "red": "#d93535", "yellow": "#f4d528", "green": "#168848", "navy": "#263aae",
}
TOKENS = ["#dc463b", "#1879c7", "#268044", "#914ab5", "#ca7109", "#344c5b"]
TILE_X0, TILE_Y0 = 90, 85
TILE_GAP = 4
TILE_WIDTH, TILE_HEIGHT = 220, 140
BOARD_IMAGE_SIZE = (
    2 * TILE_X0 + (BOARD_SIDE + 1) * TILE_WIDTH + BOARD_SIDE * TILE_GAP,
    2 * TILE_Y0 + (BOARD_SIDE + 1) * TILE_HEIGHT + BOARD_SIDE * TILE_GAP,
)
CENTER_RECT = (
    TILE_X0 + TILE_WIDTH + TILE_GAP,
    TILE_Y0 + TILE_HEIGHT + TILE_GAP,
    TILE_X0 + BOARD_SIDE * (TILE_WIDTH + TILE_GAP) - TILE_GAP,
    TILE_Y0 + BOARD_SIDE * (TILE_HEIGHT + TILE_GAP) - TILE_GAP,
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
    return (TILE_X0 + col * (TILE_WIDTH + TILE_GAP),
            TILE_Y0 + row * (TILE_HEIGHT + TILE_GAP),
            TILE_WIDTH, TILE_HEIGHT)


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
    spacing = 22 if dense else 25 if len(players) == 4 else 32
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
    if game.debt is not None:
        return "欠款自救", f"当前玩家：{current} · 欠款 ¥{game.debt.amount} · 可卖房、抵押、交易，超时自动清算"
    if game.phase == "manage_prompt":
        return "经营选择", f"当前玩家：{current} · {game.settings.quick_manage_seconds} 秒内选择经营，否则自动结束回合"
    return "资产管理", f"当前玩家：{current} · 可建房、卖房、抵押、赎回或结束回合"


def _asset_badges(draw: ImageDraw.ImageDraw, game: Game,
                  user_id: str, x: int, y: int, right: int, *, paint: bool = True, scale: float = 1.0) -> int:
    owned = [(index, deed) for index, deed in game.deeds.items() if deed.owner == user_id]
    if not owned:
        if paint:
            draw.text((x, y), "暂无地产", font=_font(18), fill=MUTED)
        return 24
    start_x, start_y = x, y
    label_font, detail_font = _font(round(16 * scale)), _font(round(14 * scale))
    step, box_height = round(50 * scale), round(43 * scale)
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
        width = max(draw.textbbox((0, 0), label, font=label_font)[2],
                    draw.textbbox((0, 0), detail, font=detail_font)[2]) + round(23 * scale)
        if x + width > right:
            x, y = start_x, y + step
        if paint:
            fill = "#ffe4df" if deed.mortgaged else "#eef3f5"
            draw.rounded_rectangle((x, y, x + width, y + box_height), radius=3,
                                   fill=fill, outline="#bccbd1", width=1)
            draw.rectangle((x + 2, y + 2, x + 7, y + box_height - 2), fill=COLORS.get(tile.color, "#506874"))
            draw.text((x + 13, y + 1), label, font=label_font, fill=INK)
            draw.text((x + 13, y + round(23 * scale)), detail, font=detail_font, fill=MUTED)
        x += width + round(7 * scale)
    return y - start_y + box_height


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
                        "goto_jail": "立即入狱", "tax": f"-¥{tile.tax}", "chance": "抽取事件",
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
    left, right = inner_left, inner_right
    badge_x, badge_right = left + 405, right - 34
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    top, bottom = inner_top, inner_bottom
    available = bottom - top - 212
    asset_scale = 1.0
    for candidate in (1.0, 0.95, 0.9, 0.85, 0.8):
        asset_scale = candidate
        row_heights = [max(136, 60 + _asset_badges(probe, game, user_id, badge_x, 0,
                           badge_right, paint=False, scale=candidate)) for user_id in game.order]
        if sum(row_heights) <= available:
            break
    extra, remainder = divmod(max(0, available - sum(row_heights)), len(row_heights))
    row_heights = [height + extra + (n < remainder) for n, height in enumerate(row_heights)]
    draw.rounded_rectangle((left, top, right, bottom), radius=9, fill="white")
    draw.rounded_rectangle((left, top, right, top + 126), radius=9, fill=INK)
    draw.rectangle((left, top + 114, right, top + 126), fill=INK)
    phase, detail = _phase_status(game)
    draw.text((left + 36, top + 17), f"大富翁 · 第 {game.round_no or 0} 轮",
              font=_font(43), fill="white")
    _paste_icon(image, "dice", right - 112, top + 17, 64)
    heading = f"{phase} · {detail}"
    draw.text((left + 38, top + 77), heading,
              font=_fit(draw, heading, right - left - 180, 22), fill="#e6f0f2")
    draw.text((left + 34, top + 141), "玩家位置 · 现金 · 总资产 · 地产明细",
              font=_font(23), fill=INK)
    draw.line((left + 34, top + 178, right - 34, top + 178), fill="#c2d1d6", width=2)

    rows_top = top + 190
    y = rows_top
    for n, user_id in enumerate(game.order):
        player = game.players[user_id]
        row_height = row_heights[n]
        current = user_id == game.current_id and game.phase not in {"lobby", "finished"}
        fill = "#e4f3dd" if current else "#ffffff" if n % 2 == 0 else "#e8eff1"
        draw.rounded_rectangle((left + 18, y, right - 18, y + row_height - 7),
                               radius=5, fill=fill)
        draw.rectangle((left + 18, y, left + 27, y + row_height - 7),
                       fill=player_colors[user_id])
        draw.ellipse((left + 43, y + 19, left + 87, y + 63), fill=player_colors[user_id])
        draw.text((left + 65, y + 41), str(player_numbers[user_id]),
                  font=_font(23), fill="white", anchor="mm")
        name = player.name[:12]
        draw.text((left + 104, y + 15), name, font=_fit(draw, name, 260, 24), fill=INK)
        status = ("已破产" if player.bankrupt else
                  f"监狱中 {player.jail_attempts}/3" if player.jailed else
                  "当前行动" if current else "等待中")
        location = f"{status} · 免出狱卡 {len(player.jail_cards)} · {player.position:02d} {BOARD[player.position].name}"
        draw.text((left + 44, y + 70), location,
                  font=_fit(draw, location, 340, 18), fill=MUTED)
        wealth = f"现金 ¥{player.cash} · 总资产 ¥{game.net_worth(user_id)}"
        draw.text((left + 44, y + 102), wealth,
                  font=_fit(draw, wealth, 340, 18), fill=INK)
        owned_count = sum(deed.owner == user_id for deed in game.deeds.values())
        draw.text((badge_x, y + 13), f"地产 {owned_count} 处",
                  font=_font(18), fill=MUTED)
        _asset_badges(draw, game, user_id, badge_x, y + 43, badge_right, scale=asset_scale)
        y += row_height
    return _png(image)


def render_event(title: str, description: str) -> bytes:
    image = Image.new("RGBA", (900, 460), PAPER)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, 876, 436), radius=10, fill="white", outline=INK, width=3)
    draw.rectangle((24, 24, 876, 45), fill=COLORS["yellow"])
    _paste_icon(image, "card", 74, 92, 96)
    draw.text((200, 93), title, font=_fit(draw, title, 600, 47), fill=INK)
    draw.line((76, 208, 824, 208), fill=COLORS["yellow"], width=4)
    draw.text((76, 244), description, font=_fit(draw, description, 748, 29), fill=INK)
    draw.text((76, 372), "大富翁 · 事件", font=_font(18), fill=MUTED)
    return _png(image)
