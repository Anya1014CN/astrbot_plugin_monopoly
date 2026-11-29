"""Validated board data and immutable tile definitions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

BOARD_SIDE = 10
JAIL_INDEX = BOARD_SIDE


@dataclass(frozen=True)
class Tile:
    index: int
    name: str
    kind: str
    color: str = ""
    price: int = 0
    house_cost: int = 0
    rent: tuple[int, ...] = ()

    @property
    def purchasable(self) -> bool:
        return self.kind in {"street", "rail", "utility"}


def load_board(path: Path | None = None) -> tuple[Tile, ...]:
    path = path or Path(__file__).with_name("board.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    tiles = tuple(Tile(index=i, **{**item, "rent": tuple(item.get("rent", ()))})
                  for i, item in enumerate(raw))
    if len(tiles) != BOARD_SIDE * 4:
        raise ValueError("棋盘必须恰好有 40 格")
    if [tiles[i].kind for i in (0, BOARD_SIDE, BOARD_SIDE * 2, BOARD_SIDE * 3)] != ["go", "jail", "free", "goto_jail"]:
        raise ValueError("四个角格配置无效")
    groups: dict[str, list[int]] = {}
    for tile in tiles:
        if tile.purchasable and tile.price <= 0:
            raise ValueError(f"地块 {tile.index} 缺少价格")
        if tile.kind == "street":
            if len(tile.rent) != 6 or tile.house_cost <= 0:
                raise ValueError(f"地产 {tile.index} 缺少六级租金或建造价格")
            groups.setdefault(tile.color, []).append(tile.index)
    if len(groups) != 6 or any([index // BOARD_SIDE for index in indices] != [0, 1, 2, 3]
                               for indices in groups.values()):
        raise ValueError("必须配置六组每边各一块的同色地产")
    return tiles


BOARD = load_board()
RAIL_INDICES = tuple(tile.index for tile in BOARD if tile.kind == "rail")

COLOR_NAMES = {
    "coral": "珊瑚红", "amber": "琥珀橙", "lime": "草绿",
    "teal": "蓝绿", "blue": "蓝色", "violet": "紫色",
}


def tile_label(tile: Tile) -> str:
    return f"{tile.name}（{COLOR_NAMES[tile.color]}）" if tile.kind == "street" else tile.name


def color_group(color: str) -> tuple[int, ...]:
    return tuple(tile.index for tile in BOARD if tile.kind == "street" and tile.color == color)
