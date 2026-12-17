from __future__ import annotations

import json
from typing import cast

Obj = dict[str, object]


def as_obj(value: object) -> Obj:
    return cast(Obj, value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def obj(data: Obj, key: str) -> Obj:
    return as_obj(data.get(key))


def items(data: Obj, key: str) -> list[object]:
    return as_list(data.get(key))


def text(data: Obj, key: str, default: str = "") -> str:
    value = data.get(key)
    return value if isinstance(value, str) else default


def number(data: Obj, key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def integer(data: Obj, key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def loads_obj(raw: str) -> Obj | None:
    try:
        value: object = json.loads(raw)
    except ValueError:
        return None
    return cast(Obj, value) if isinstance(value, dict) else None
