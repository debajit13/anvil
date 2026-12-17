from __future__ import annotations

from pathlib import Path

from tests import layering

SRC = Path(__file__).resolve().parents[1] / "src"


def write_tree(root: Path, files: dict[str, str]) -> Path:
    for relative, body in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
    return root


def test_the_real_tree_has_no_upward_import() -> None:
    assert layering.layer_violations(layering.graph(SRC)) == []


def test_the_real_tree_has_no_cycle() -> None:
    assert layering.cycles(layering.graph(SRC)) == []


def test_only_runtime_names_tmux() -> None:
    assert layering.runtime_literal_violations(SRC) == []


def test_every_layer_package_exists() -> None:
    packages = {p.name for p in (SRC / "anvil").iterdir() if (p / "__init__.py").exists()}
    assert set(layering.LAYERS) <= packages


def test_an_upward_import_is_reported(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/core/__init__.py": "",
        "anvil/core/clock.py": "from anvil.cli import main\n",
        "anvil/cli/__init__.py": "",
        "anvil/cli/main.py": "",
    })
    found = layering.layer_violations(layering.graph(tmp_path))
    assert [v.module for v in found] == ["anvil.core.clock"]
    assert "anvil.cli.main (L4)" in found[0].detail


def test_a_relative_upward_import_is_reported(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/runtime/__init__.py": "",
        "anvil/runtime/tmux.py": "from ..fleet import seats\n",
        "anvil/fleet/__init__.py": "",
        "anvil/fleet/seats.py": "",
    })
    found = layering.layer_violations(layering.graph(tmp_path))
    assert [v.detail for v in found] == ["(L1) imports anvil.fleet.seats (L2)"]


def test_a_same_layer_or_lower_import_passes(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/core/__init__.py": "",
        "anvil/core/clock.py": "",
        "anvil/fleet/__init__.py": "",
        "anvil/fleet/seats.py": "from anvil.core import clock\nimport anvil.briefs.rules\n",
        "anvil/briefs/__init__.py": "",
        "anvil/briefs/rules.py": "",
    })
    assert layering.layer_violations(layering.graph(tmp_path)) == []


def test_an_import_inside_a_function_still_counts(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/core/__init__.py": "",
        "anvil/core/db.py": "def f():\n    import anvil.web.server\n",
        "anvil/web/__init__.py": "",
        "anvil/web/server.py": "",
    })
    assert len(layering.layer_violations(layering.graph(tmp_path))) == 1


def test_a_module_outside_every_layer_is_reported(tmp_path: Path) -> None:
    write_tree(tmp_path, {"anvil/__init__.py": "", "anvil/stray/__init__.py": ""})
    found = layering.layer_violations(layering.graph(tmp_path))
    assert [(v.module, v.detail) for v in found] == [("anvil.stray", "is in no layer")]


def test_a_cycle_within_one_layer_is_reported(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/fleet/__init__.py": "",
        "anvil/fleet/spawn.py": "from anvil.fleet import reap\n",
        "anvil/fleet/reap.py": "from anvil.briefs import rules\n",
        "anvil/briefs/__init__.py": "",
        "anvil/briefs/rules.py": "from anvil.fleet import spawn\n",
    })
    assert layering.cycles(layering.graph(tmp_path)) == [
        ["anvil.briefs.rules", "anvil.fleet.reap", "anvil.fleet.spawn"]]


def test_a_chain_without_a_loop_is_no_cycle(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/core/__init__.py": "",
        "anvil/core/a.py": "from anvil.core import b\n",
        "anvil/core/b.py": "from anvil.core import c\n",
        "anvil/core/c.py": "",
    })
    assert layering.cycles(layering.graph(tmp_path)) == []


def test_tmux_named_outside_runtime_is_reported(tmp_path: Path) -> None:
    write_tree(tmp_path, {
        "anvil/__init__.py": "",
        "anvil/fleet/__init__.py": "",
        "anvil/fleet/spawn.py": "ARGV = ['tmux', 'new-session']\n",
        "anvil/runtime/__init__.py": "",
        "anvil/runtime/tmux.py": "ARGV = ['tmux']\n",
    })
    found = layering.runtime_literal_violations(tmp_path)
    assert [v.module for v in found] == ["anvil.fleet.spawn"]
