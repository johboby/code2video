from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    name: str
    bg: tuple
    panel: tuple
    panel2: tuple
    fg: tuple
    dim: tuple
    accent: tuple
    accent2: tuple
    keyword: tuple
    string: tuple
    number: tuple
    comment: tuple
    func: tuple
    builtin: tuple
    operator: tuple
    border: tuple
    good: tuple


THEMES = {
    "midnight": Theme(
        name="midnight",
        bg=(14, 17, 28),
        panel=(23, 27, 42),
        panel2=(31, 36, 55),
        fg=(230, 234, 248),
        dim=(124, 133, 160),
        accent=(122, 162, 255),
        accent2=(255, 184, 108),
        keyword=(189, 147, 249),
        string=(161, 220, 120),
        number=(255, 184, 108),
        comment=(96, 104, 132),
        func=(130, 200, 250),
        builtin=(255, 121, 198),
        operator=(198, 206, 230),
        border=(52, 60, 88),
        good=(120, 220, 170),
    ),
    "paper": Theme(
        name="paper",
        bg=(243, 245, 250),
        panel=(255, 255, 255),
        panel2=(235, 239, 247),
        fg=(38, 44, 62),
        dim=(132, 140, 158),
        accent=(48, 96, 210),
        accent2=(208, 108, 30),
        keyword=(130, 60, 190),
        string=(30, 130, 70),
        number=(196, 96, 24),
        comment=(146, 152, 168),
        func=(20, 110, 180),
        builtin=(190, 60, 130),
        operator=(70, 78, 96),
        border=(214, 220, 232),
        good=(24, 140, 96),
    ),
}


def get_theme(name: str) -> Theme:
    if name not in THEMES:
        raise ValueError(f"unknown theme {name!r}, choose from {list(THEMES)}")
    return THEMES[name]
