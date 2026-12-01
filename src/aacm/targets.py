"""Target clients and their race/gender variants."""

from __future__ import annotations

from dataclasses import dataclass

RACES = {"nu": "nuian", "el": "elf", "ha": "hariharan", "fe": "ferre", "dw": "dwarf", "wa": "warborn"}
GENDERS = {"f": "female", "m": "male"}


@dataclass(frozen=True)
class Variant:
    race: str  # prefix, e.g. "nu"
    gender: str  # "f" or "m"

    @property
    def prefix(self) -> str:
        return f"{self.race}_{self.gender}"

    @property
    def folder(self) -> str:
        """Pak folder of this race/gender, e.g. game/objects/characters/nuian/female."""
        return f"game/objects/characters/{RACES[self.race]}/{GENDERS[self.gender]}"


@dataclass(frozen=True)
class Target:
    name: str
    races: tuple[str, ...]
    shaders: tuple[str, ...]  # .ext files a costume can use

    @property
    def variants(self) -> list[Variant]:
        return [Variant(r, g) for r in self.races for g in ("f", "m")]


TARGETS = {
    "1.2": Target("1.2", ("nu", "el", "ha", "fe"), ("illum", "cloth", "humanskin", "metal", "glass")),
    "aac35": Target(
        "aac35",
        ("nu", "el", "ha", "fe", "dw", "wa"),
        ("illum", "cloth", "humanskin", "metal", "glass", "layeredmaterial"),
    ),
}

DEFAULT_DONOR = "sk_library001"


def get_target(name: str) -> Target:
    try:
        return TARGETS[name]
    except KeyError:
        raise ValueError(f"unknown target {name!r}; choose from {', '.join(TARGETS)}") from None
