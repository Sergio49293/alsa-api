"""Check that package imports follow the intended dependency direction."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["alsa", "storage", "audit_log", "agent", "monitoring", "notifications", "cli"]
INTERNALS = set(PACKAGES) | {"errors"}
FORBIDDEN = {
    "alsa": {"agent", "monitoring", "notifications", "cli", "audit_log", "storage"},
    "storage": {"alsa", "agent", "monitoring", "notifications", "cli", "audit_log"},
    "audit_log": {"alsa", "agent", "monitoring", "notifications", "cli", "storage"},
    "notifications": {"alsa", "agent", "monitoring", "cli", "audit_log", "storage"},
    "agent": {"alsa", "monitoring", "notifications", "cli", "audit_log", "storage"},
    "monitoring": {"agent", "notifications", "cli", "audit_log", "storage"},
}
FORBIDDEN_EXTERNALS = {
    "alsa": {"openai", "dotenv", "argparse"},
    "monitoring": {"openai", "argparse"},
    "storage": {"openai", "playwright"},
}


def imported_roots(path):
    roots = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


class DependencyArchitecture(unittest.TestCase):
    def test_dependency_direction(self):
        failures = []
        for package in PACKAGES:
            for path in (ROOT / package).rglob("*.py"):
                imports = imported_roots(path)
                forbidden = (imports & FORBIDDEN.get(package, set()) |
                             imports & FORBIDDEN_EXTERNALS.get(package, set()))
                for name in forbidden:
                    if name != package:
                        failures.append(f"{path.relative_to(ROOT)} imports {name}")
        self.assertEqual(failures, [], "package dependency rules were violated")

    def test_only_cli_imports_cli(self):
        for package in PACKAGES:
            if package == "cli":
                continue
            for path in (ROOT / package).rglob("*.py"):
                self.assertNotIn("cli", imported_roots(path), str(path))

    def test_no_package_shadows_a_standard_library_module(self):
        import sys
        for name in INTERNALS:
            self.assertNotIn(name, sys.stdlib_module_names)
        self.assertFalse((ROOT / "logging" / "__init__.py").exists())


if __name__ == "__main__":
    unittest.main()


