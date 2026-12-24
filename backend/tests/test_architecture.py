"""Enforces the module boundaries: the kernel knows no feature module, and feature modules may only
import the modules listed in ALLOWED (which is also documented in each module's README)."""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# module -> modules it is allowed to import. Everything else is a boundary violation.
ALLOWED = {
    "llm": set(),
    "mail": set(),
    "connectors": set(),
    "approvals": {"mail", "connectors"},
    "chat": {"llm", "mail", "approvals", "connectors"},
    "channels": {"chat", "approvals", "mail"},
}


def imported_modules(path: Path, package: tuple[str, ...]) -> set[str]:
    """Names of app.modules.<x> / app.kernel that a file imports (relative imports resolved)."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = list(package[: len(package) - node.level + 1])
                target = base + (node.module.split(".") if node.module else [])
            else:
                target = (node.module or "").split(".")
            if target[:2] == ["app", "modules"] and len(target) > 2:
                found.add(target[2])
            elif target[:2] == ["app", "kernel"]:
                found.add("kernel")
            # `from .. import x` style imports of sibling modules
            if target[:2] == ["app", "modules"] and len(target) == 2:
                found.update(a.name for a in node.names)
    return found


def package_of(path: Path) -> tuple[str, ...]:
    return tuple(path.relative_to(APP.parent).with_suffix("").parts[:-1])


def source_files(module: str):
    return [p for p in (APP / "modules" / module).rglob("*.py") if "tests" not in p.parts]


def test_kernel_does_not_import_feature_modules():
    for path in (APP / "kernel").rglob("*.py"):
        if "tests" in path.parts:
            continue
        used = imported_modules(path, package_of(path)) - {"kernel"}
        assert not used, f"{path.relative_to(APP)} imports feature modules: {sorted(used)}"


def test_modules_only_import_allowed_modules():
    for module, allowed in ALLOWED.items():
        for path in source_files(module):
            used = imported_modules(path, package_of(path)) - {"kernel", module}
            assert used <= allowed, f"{path.relative_to(APP)} imports {sorted(used - allowed)}; allowed: {sorted(allowed)}"


def test_module_graph_has_no_cycles():
    def visit(node, stack):
        assert node not in stack, f"dependency cycle: {' -> '.join(stack + [node])}"
        for dep in ALLOWED[node]:
            visit(dep, stack + [node])
    for m in ALLOWED:
        visit(m, [])


def test_every_module_directory_is_declared_and_has_docs():
    on_disk = {p.name for p in (APP / "modules").iterdir() if p.is_dir() and not p.name.startswith("__")}
    assert on_disk == set(ALLOWED), f"modules on disk {sorted(on_disk)} != declared {sorted(ALLOWED)}"
    for m in on_disk:
        for required in ("README.md", "requirements.txt", "module.py", "models.py"):
            assert (APP / "modules" / m / required).exists(), f"{m} is missing {required}"
        assert list((APP / "modules" / m / "tests").glob("test_*.py")), f"{m} has no tests"
