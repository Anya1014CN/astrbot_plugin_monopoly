"""Code-rendered board and event cards. All raster resources are bundled."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFont

from .board import BOARD, Tile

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
    if index <= 8:
        return 8 - index, 8
    if index <= 16:
        return 0, 16 - index
    if index <= 24:
        return index - 16, 0
    return 8, index - 24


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
           number: int, color: str, dense: bool) -> None:
    half = 9 if dense else 15
    reach = 28 if dense else 36
    gap = 5
    if side == "top":
        points = [(center - half, edge - reach), (center + half, edge - reach), (center, edge - gap)]
        label = (center, edge - reach + (0 if dense else 2))
    elif side == "bottom":
        points = [(center - half, edge + reach), (center + half, edge + reach), (center, edge + gap)]
        label = (center, edge + (9 if dense else 12))
    elif side == "left":
        points = [(edge - reach, center - half), (edge - reach, center + half), (edge - gap, center)]
        label = (edge - reach + (8 if dense else 13), center - (8 if dense else 10))
    else:
        points = [(edge + reach, center - half), (edge + reach, center + half), (edge + gap, center)]
        label = (edge + (10 if dense else 12), center - (8 if dense else 10))
    draw.polygon(points, fill=color)
    draw.line(points + [points[0]], fill=INK, width=2)
    if side in {"top", "bottom"}:
        draw.text(label, str(number), font=_font(12 if dense else 16), fill="white", anchor="mt",
                  stroke_width=1, stroke_fill=color)
    else:
        draw.text(label, str(number), font=_font(12 if dense else 16), fill="white",
                  stroke_width=1, stroke_fill=color)


def _player_arrows(draw: ImageDraw.ImageDraw, game: Game, tile: Tile,
                   x: int, y: int, cell: int, numbers: dict[str, int]) -> None:
    players = [p for p in game.order if not game.players[p].bankrupt and game.players[p].position == tile.index]
    if not players:
        return
    col, row = _coords(tile.index)
    side = "top" if row == 0 else "bottom" if row == 8 else "left" if col == 0 else "right"
    dense = len(players) > 4
    spacing = 18 if dense else 25 if len(players) == 4 else 30
    center = (x if side in {"top", "bottom"} else y) + cell / 2
    start = center - (len(players) - 1) * spacing / 2
    edge = y if side == "top" else y + cell if side == "bottom" else x if side == "left" else x + cell
    for n, player_id in enumerate(players):
        _arrow(draw, side, start + n * spacing, edge, numbers[player_id],
               TOKENS[(numbers[player_id] - 1) % len(TOKENS)], dense)


def render_board(game: Game) -> bytes:
    image = Image.new("RGBA", (1240, 1250), PAPER)
    draw = ImageDraw.Draw(image)
    x0, y0, step, cell = 116, 112, 112, 108
    player_colors = {player_id: TOKENS[i % len(TOKENS)] for i, player_id in enumerate(game.order)}
    player_numbers = {player_id: i + 1 for i, player_id in enumerate(game.order)}
    draw.rounded_rectangle((64, 58, 1176, 1166), radius=16, fill="#d7e2e5")
    for tile in BOARD:
        col, row = _coords(tile.index)
        x, y = x0 + col * step, y0 + row * step
        deed = game.deeds.get(tile.index)
        border = player_colors[deed.owner] if deed and deed.owner else "#506874"
        draw.rounded_rectangle((x, y, x + cell, y + cell), radius=5,
                               fill=TILE_FILLS.get(tile.kind, "#ffffff"), outline=border,
                               width=5 if deed and deed.owner else 2)
        if tile.kind == "street":
            draw.rectangle((x + 5, y + 5, x + cell - 5, y + 19), fill=COLORS[tile.color])
        label_y = y + 25 if tile.kind == "street" else y + 10
        draw.text((x + 7, label_y), f"{tile.index:02d} {tile.name}", fill=INK,
                  font=_fit(draw, f"{tile.index:02d} {tile.name}", cell - 14, 16))
        icon_name = _tile_icon(tile)
        if icon_name:
            size = 38 if tile.kind != "street" else 29
            _paste_icon(image, icon_name, x + (cell - size) // 2, y + 42, size)
        if deed and deed.buildings:
            build = "酒店" if deed.buildings == 5 else f"房{deed.buildings}"
            draw.rounded_rectangle((x + 55, y + 78, x + 103, y + 103), radius=3, fill=INK)
            draw.text((x + 60, y + 79), build, font=_font(13), fill="white")
        if deed and deed.mortgaged:
            draw.rounded_rectangle((x + 55, y + 78, x + 103, y + 103), radius=3, fill="#b52e29")
            draw.text((x + 60, y + 79), "抵押", font=_font(13), fill="white")
        if tile.purchasable:
            draw.text((x + 8, y + 84), f"¥{tile.price}", font=_font(15), fill=INK)
        else:
            captions = {"go": "+¥200", "jail": "探访 / 关押", "free": "安全停靠",
                        "goto_jail": "立即入狱", "tax": "-¥100", "chance": "抽取事件",
                        "community": "抽取事件"}
            caption = captions.get(tile.kind, "")
            if caption:
                draw.text((x + 7, y + 84), caption,
                          font=_fit(draw, caption, cell - 14, 14), fill=INK)
        _player_arrows(draw, game, tile, x, y, cell, player_numbers)

    left, top = x0 + step, y0 + step
    right, bottom = x0 + step * 8 - 4, y0 + step * 8 - 4
    draw.rounded_rectangle((left, top, right, bottom), radius=9, fill="white")
    draw.rounded_rectangle((left, top, right, top + 188), radius=9, fill=INK)
    draw.rectangle((left, top + 176, right, top + 188), fill=INK)
    draw.text((left + 36, top + 30), "大富翁", font=_font(58), fill="white")
    _paste_icon(image, "dice", right - 120, top + 38, 70)
    draw.text((left + 38, top + 119), f"第 {game.round_no or 0} / {game.settings.max_rounds} 轮",
              font=_font(25), fill="#e6f0f2")
    draw.text((left + 38, top + 206), "玩家资产", font=_font(25), fill=INK)
    draw.line((left + 38, top + 248, right - 38, top + 248), fill="#c2d1d6", width=2)
    for n, player_id in enumerate(game.order):
        player = game.players[player_id]
        y = top + 265 + n * 77
        if player_id == game.current_id and game.phase != "lobby":
            draw.rounded_rectangle((left + 22, y - 7, right - 22, y + 68), radius=5, fill="#e4f3dd")
        draw.ellipse((left + 38, y + 6, left + 71, y + 39), fill=player_colors[player_id])
        draw.text((left + 49, y + 6), str(player_numbers[player_id]), font=_font(19), fill="white")
        name = player.name[:12]
        draw.text((left + 82, y), name, font=_fit(draw, name, 225, 23), fill=INK)
        state = "已破产" if player.bankrupt else ("监狱" if player.jailed else f"{player.position} 号格")
        draw.text((left + 82, y + 30), state, font=_font(16), fill=MUTED)
        draw.text((right - 255, y), f"现金 ¥{player.cash}", font=_font(19), fill=INK)
        draw.text((right - 255, y + 30), f"净资产 ¥{game.net_worth(player_id)}", font=_font(16), fill=MUTED)
        if n < len(game.order) - 1:
            draw.line((left + 82, y + 67, right - 38, y + 67), fill="#d3dee1", width=1)
    draw.text((68, 1204), "大富翁 · 群聊棋盘", font=_font(21), fill=INK)
    draw.text((924, 1204), "32 格 · 实时结算", font=_font(17), fill=MUTED)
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
