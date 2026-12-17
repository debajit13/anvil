from __future__ import annotations

import re
from dataclasses import dataclass

HEADING = re.compile(r"^\s{0,3}(?P<marks>#{1,6})\s+(?P<title>.+?)\s*#*\s*$")
ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(?P<text>\S.*?)\s*$")
FRONT_KEY = re.compile(r"^(?P<key>[A-Za-z_][\w-]*)\s*:\s*(?P<value>.*?)\s*$")
FENCE = "---"

CODE_PROFILES = frozenset({"bug", "feature", "ui", "techdebt"})
READING_PROFILES = frozenset({"investigation", "research", "review"})


@dataclass(frozen=True)
class Section:
    title: str
    level: int
    body: str

    @property
    def key(self) -> str:
        return " ".join(self.title.lower().rstrip(":").split())

    @property
    def items(self) -> list[str]:
        return [m["text"] for line in self.body.splitlines() if (m := ITEM.match(line))]

    @property
    def has_content(self) -> bool:
        return bool(self.body.strip())


@dataclass(frozen=True)
class BriefDocument:
    text: str
    body: str
    front: dict[str, str]
    title: str
    sections: tuple[Section, ...]

    @property
    def profile(self) -> str | None:
        value = self.front.get("profile", "").strip().lower()
        return value or None

    @property
    def is_code(self) -> bool:
        return self.profile in CODE_PROFILES

    @property
    def is_reading(self) -> bool:
        return self.profile in READING_PROFILES

    def section(self, *names: str) -> Section | None:
        wanted = tuple(name.lower() for name in names)
        return next((s for s in self.sections if s.key.startswith(wanted)), None)


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != FENCE:
        return {}, text
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == FENCE:
            front = {m["key"].lower(): m["value"] for raw in lines[1:index]
                     if (m := FRONT_KEY.match(raw))}
            return front, "\n".join(lines[index + 1:])
    return {}, text


def parse(text: str) -> BriefDocument:
    front, body = split_front_matter(text)
    title = ""
    sections: list[Section] = []
    current: tuple[str, int] | None = None
    lines: list[str] = []

    def close() -> None:
        if current is not None:
            sections.append(Section(current[0], current[1], "\n".join(lines).strip("\n")))

    for line in body.splitlines():
        heading = HEADING.match(line)
        if heading is None:
            lines.append(line)
            continue
        level = len(heading["marks"])
        if level == 1 and not title:
            title = heading["title"]
            continue
        close()
        current, lines = (heading["title"], level), []
    close()
    return BriefDocument(text=text, body=body, front=front, title=title,
                         sections=tuple(sections))
