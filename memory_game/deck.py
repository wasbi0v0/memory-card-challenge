from dataclasses import dataclass
from math import ceil
from random import sample


@dataclass(frozen=True, slots=True)
class Card:
    label: str
    icon: str
    color: str = "#203752"


BASE_CARDS = (
    Card("雨傘", "umbrella"),
    Card("鑰匙", "key"),
    Card("耳機", "headphones"),
    Card("悠遊卡", "credit_card"),
    Card("口罩", "masks"),
    Card("水壺", "water_bottle"),
    Card("眼鏡", "eyeglasses"),
    Card("手機", "smartphone"),
    Card("手錶", "watch"),
    Card("筆記本", "menu_book"),
)
COLORS = (
    ("紅", "#a52e38"),
    ("藍", "#245894"),
    ("綠", "#24614a"),
    ("紫", "#67428b"),
    ("橙", "#97461c"),
    ("黑", "#293448"),
)


def draw_deck(card_count: int) -> tuple[Card, ...]:
    if card_count < 1:
        raise ValueError("牌數必須大於零。")
    if card_count <= len(BASE_CARDS):
        return tuple(sample(BASE_CARDS, card_count))

    cards_per_group = len(BASE_CARDS) * len(COLORS)
    pool = []
    for group in range(1, ceil(card_count / cards_per_group) + 1):
        suffix = f" {group}" if group > 1 else ""
        for name, color in COLORS:
            for base in BASE_CARDS:
                pool.append(Card(f"{name}{base.label}{suffix}", base.icon, color))
    return tuple(sample(pool, card_count))
