from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

ROOT_PACKAGE = "anvil"
LAYERS: dict[str, int] = {
    "core": 0,
    "runtime": 1,
    "fleet": 2, "briefs": 2, "github": 2,
    "merge": 3, "prs": 3, "events": 3, "asks": 3, "handoff": 3, "review": 3,
    "daemon": 4, "web": 4, "cli": 4,
}
ROOT_MODULE_LAYERS = {"anvil": 0, "anvil.__main__": 4}
RUNTIME_ONLY_LITERALS = frozenset({"tmux"})


@dataclass(frozen=True)
class Violation:
    module: str
    detail: str


def discover(src: Path) -> dict[str, Path]:
    modules: dict[str, Path] = {}
    for file in sorted((src / ROOT_PACKAGE).rglob("*.py")):
        parts = list(file.relative_to(src).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        modules[".".join(parts)] = file
    return modules


def layer_of(module: str) -> int | None:
    if module in ROOT_MODULE_LAYERS:
        return ROOT_MODULE_LAYERS[module]
    parts = module.split(".")
    if len(parts) < 2 or parts[0] != ROOT_PACKAGE:
        return None
    return LAYERS.get(parts[1])


def imports_of(module: str, file: Path, known: Iterable[str]) -> set[str]:
    known_set = set(known)
    is_package = file.name == "__init__.py"
    found: set[str] = set()
    for node in ast.walk(ast.parse(file.read_text(), str(file))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_from(module, is_package, node)
            for alias in node.names:
                candidate = f"{base}.{alias.name}"
                found.add(candidate if candidate in known_set else base)
    return {name for name in found if name == ROOT_PACKAGE or name.startswith("anvil.")}


def _resolve_from(module: str, is_package: bool, node: ast.ImportFrom) -> str:
    if node.level == 0:
        return node.module or ""
    anchor = module.split(".") if is_package else module.split(".")[:-1]
    anchor = anchor[: len(anchor) - (node.level - 1)]
    return ".".join([*anchor, node.module] if node.module else anchor)


def graph(src: Path) -> dict[str, set[str]]:
    modules = discover(src)
    return {name: {target for target in imports_of(name, file, modules) if target != name}
            for name, file in modules.items()}


def layer_violations(edges: dict[str, set[str]]) -> list[Violation]:
    found: list[Violation] = []
    for module, targets in sorted(edges.items()):
        own = layer_of(module)
        if own is None:
            found.append(Violation(module, "is in no layer"))
            continue
        for target in sorted(targets):
            theirs = layer_of(target)
            if theirs is None:
                found.append(Violation(module, f"imports {target}, which is in no layer"))
            elif theirs > own:
                found.append(Violation(module, f"(L{own}) imports {target} (L{theirs})"))
    return found


def cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        on_stack.add(node)
        for target in edges.get(node, set()):
            if target not in edges:
                continue
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in on_stack:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                components.append(sorted(component))

    for node in sorted(edges):
        if node not in index:
            visit(node)
    return components


def runtime_literal_violations(src: Path) -> list[Violation]:
    found: list[Violation] = []
    for module, file in discover(src).items():
        if module.startswith("anvil.runtime"):
            continue
        for node in ast.walk(ast.parse(file.read_text(), str(file))):
            if isinstance(node, ast.Constant) and node.value in RUNTIME_ONLY_LITERALS:
                found.append(Violation(module, f"names {node.value!r}; only runtime/ may"))
    return found
