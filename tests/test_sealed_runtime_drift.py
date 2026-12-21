"""Exercise upstream PM code in memory; never modify the installed source tree."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("HERMES_SOURCE_ROOT", "/opt/hermes"))
PATCH = ROOT / "patches/apply_sealed_runtime_drift.py"
sys.path.insert(0, str(SOURCE))


class SealedRuntimeDriftTests(unittest.TestCase):
    def setUp(self):
        from pm.lock import Facts
        from pm.packages import Venv
        import pm.environments
        import pm.workspace
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.facts = self.root / "facts.json"
        self.runtime = self.root / "runtime-facts.json"
        (self.root / ".venv").mkdir()
        (self.root / ".venv/pyvenv.cfg").write_text("home = /python\n")
        (self.root / "uv.lock").write_text("version = 1\n")
        (self.root / "pyproject.toml").write_text('[project.optional-dependencies]\nall=[]\n')
        (self.root / "install-stamp.json").write_text(json.dumps({
            "distribution": "docker", "updateMechanism": "external"}))
        self.plugin = self.root / "plugins/example"
        self.plugin.mkdir(parents=True)
        (self.plugin / "pyproject.toml").write_text(
            '[project]\nname="example-plugin"\nversion="1.0"\ndependencies=["httpx"]\n')
        source = (SOURCE / "pm/install.py").read_text()
        if PATCH.is_file() and not os.environ.get("HERMES_TEST_USE_SOURCE_AS_IS"):
            spec = importlib.util.spec_from_file_location("sealed_drift_patch", PATCH)
            assert spec is not None and spec.loader is not None
            adapter = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(adapter)
            source = adapter.patch_source(source)
        self.engine = types.ModuleType("pm._sealed_drift_test")
        registered = patch.dict(sys.modules, {self.engine.__name__: self.engine})
        registered.start()
        self.addCleanup(registered.stop)
        exec(compile(source, str(SOURCE / "pm/install.py"), "exec"), self.engine.__dict__)
        self.package = Venv(self.root)
        self.extras = ["all"]
        self.stamp = self.package.expected_stamp(self.extras, plugin_dirs=[])
        Facts(self.facts).record_state("venv", self.stamp, self.extras)
        for target, value in (
            ("pm.paths.repo_root", lambda: self.root),
            ("pm.paths.facts_path", lambda: self.facts),
            ("pm.paths.runtime_facts_path", lambda: self.runtime),
            ("pm.environments.runtime_facts_path", lambda root: self.runtime),
            ("pm.environments.selected_venv", lambda root: self.root / ".venv"),
            ("pm.workspace.enabled_member_dirs", lambda: [self.plugin]),
        ):
            mock = patch(target, value)
            mock.start()
            self.addCleanup(mock.stop)
        for name, value in (
            ("_lockfile", lambda: types.SimpleNamespace(names=lambda: [])),
            ("_facts", lambda: Facts(self.facts, strict=True)),
            ("get_package", lambda name: self.package),
            ("_store_path_dirs", lambda: []),
        ):
            mock = patch.object(self.engine, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def verdict(self):
        import pm
        from hermes_cli.venv_sync import check_runtime
        with patch.object(pm, "activate", self.engine.activate):
            return check_runtime(self.root)

    def test_sealed_base_does_not_compare_profile_members_to_baked_stamp(self):
        from hermes_cli.venv_sync import sync
        self.assertEqual(sync(self.root, check=True), {"state": "sealed", "ok": True})
        self.assertIsNone(self.verdict())
        (self.plugin / "pyproject.toml").write_text('[project]\nname="changed"\nversion="2"\n')
        self.assertIsNone(self.verdict())

    def test_sealed_base_drift_does_not_use_a_plugin_union_verdict(self):
        from inspect import signature

        # On releases that can supply a launch verdict, it describes the plugin
        # union, not the shipped venv. A real change to the image lock still
        # invalidates the shipped selection, even with a positive launch verdict.
        supports_verdict = "venv_current" in signature(self.engine.drift).parameters
        args = {"venv_current": False} if supports_verdict else {}
        self.assertNotIn("venv", self.engine.drift(**args))
        (self.root / "uv.lock").write_text("version = 2\n")
        args = {"venv_current": True} if supports_verdict else {}
        self.assertIn("venv", self.engine.drift(**args))

    def test_checkout_can_reuse_launch_currency_without_rereading_facts(self):
        from inspect import signature

        (self.root / ".git").mkdir()
        self.runtime.write_text("not json")
        self.assertIn("venv", self.engine.drift())
        if "venv_current" in signature(self.engine.drift).parameters:
            self.assertNotIn("venv", self.engine.drift(venv_current=True))

    def test_explicit_currency_probe_still_requires_plugin_union(self):
        self.assertFalse(self.engine.venv_is_current())

    def test_baked_lock_drift_still_warns(self):
        (self.root / "uv.lock").write_text("version = 2\n")
        self.assertIn("venv: out of sync", self.verdict())

    def test_missing_environment_still_warns(self):
        (self.root / ".venv/pyvenv.cfg").unlink()
        self.assertIn("venv: out of sync", self.verdict())

    def test_baked_selection_drift_still_warns(self):
        data = json.loads(self.facts.read_text())
        data["packages"]["venv"]["extras"] = []
        self.facts.write_text(json.dumps(data))
        self.assertIn("venv: out of sync", self.verdict())

    def test_invalid_sealed_stamp_is_not_hidden(self):
        (self.root / "install-stamp.json").write_text('{"updateMechanism":"invalid"}')
        self.assertIsNotNone(self.verdict())

    def test_probe_does_not_write_dependency_inputs(self):
        def snapshot():
            return {str(p.relative_to(self.root)): p.read_bytes()
                    for p in self.root.rglob("*") if p.is_file()}
        before = snapshot()
        self.verdict()
        self.assertEqual(before, snapshot())

    def test_checkout_keeps_plugin_union_check(self):
        (self.root / ".git").mkdir()
        self.assertIn("venv", self.engine.drift())

    def record_runtime_selection(self):
        from pm.lock import Facts
        stamp = self.package.expected_stamp(self.extras, plugin_dirs=[self.plugin])
        Facts(self.runtime).record_state("venv", stamp, self.extras,
                                        environment=self.root / ".venv")

    def test_runtime_selection_detects_changes_to_plugin_dependencies(self):
        self.record_runtime_selection()
        self.assertIsNone(self.verdict())
        self.assertTrue(self.engine.venv_is_current())
        # v1.0.0 shares metadata-only members by dependency inputs. An
        # arbitrary code file in such a member does not reach the lock.
        (self.plugin / "pyproject.toml").write_text(
            '[project]\nname="example-plugin"\nversion="1.0"\ndependencies=["httpx>=0.28"]\n')
        self.assertFalse(self.engine.venv_is_current())
        self.assertIn("venv: out of sync", self.verdict() or "")

    def test_runtime_selection_detects_source_edits_to_packaged_plugins(self):
        with (self.plugin / "pyproject.toml").open("a") as project:
            project.write('\n[build-system]\nrequires=["setuptools"]\nbuild-backend="setuptools.build_meta"\n')
        code = self.plugin / "code.py"
        code.write_text("VALUE = 1\n")
        self.record_runtime_selection()
        self.assertIsNone(self.verdict())
        code.write_text("VALUE = 2\n")
        self.assertIn("venv: out of sync", self.verdict() or "")

    def test_invalid_runtime_selection_is_not_hidden(self):
        self.runtime.write_text("not json")
        self.assertIsNotNone(self.verdict())

    def test_tool_drift_is_not_hidden(self):
        from pm.install import _lockfile
        from pm.lock import Lockfile
        from pm.package import Package
        from pm.registry import get_package

        # Use upstream's declarations and pin schema, not a hand-maintained
        # Package interface. Only paths/install state belong to this fixture.
        upstream_lock = Lockfile(SOURCE / "pm/lock.json")
        lock_path = self.root / "tool-lock.json"
        # Node is a required runtime tool on both PM releases. pnpm is
        # absent on older PM and build-only in v1.0.0's sealed installs.
        lock_path.write_text(json.dumps({"schema": 1, "packages": {"node": {
            "version": upstream_lock.version("node"),
            "artifacts": upstream_lock.pinned_artifacts("node"),
        }}}))
        store = self.root / "tool-store"
        writable_store = self.root / "writable-tools"
        store.mkdir()
        writable_store.mkdir()
        with patch("pm.paths.lockfile_path", return_value=lock_path), \
             patch("pm.paths.store_root", return_value=store), \
             patch("pm.paths.writable_store_root", return_value=writable_store), \
             patch.object(self.engine, "_lockfile", _lockfile), \
             patch.object(self.engine, "get_package", get_package):
            self.assertIsInstance(self.engine.get_package("node"), Package)
            lockfile = self.engine._lockfile()
            self.assertIsInstance(lockfile, Lockfile)
            self.assertEqual(lockfile.names(), ["node"])
            self.assertIsNotNone(lockfile.version("node"))
            self.assertTrue(lockfile.artifacts("node", self.engine.current_target()))
            before = {str(p.relative_to(self.root)): p.read_bytes()
                      for p in self.root.rglob("*") if p.is_file()}
            self.assertIn("node: not installed or outdated", self.verdict() or "")
            self.assertEqual(before, {str(p.relative_to(self.root)): p.read_bytes()
                                      for p in self.root.rglob("*") if p.is_file()})


class PatchSafetyTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("sealed_drift_patch", PATCH)
        assert spec is not None and spec.loader is not None
        self.adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.adapter)

    def test_known_source_is_idempotent_and_only_changes_drift(self):
        source = (SOURCE / "pm/install.py").read_text()
        updated = self.adapter.patch_source(source)
        self.assertEqual(updated, self.adapter.patch_source(updated))
        self.assertEqual(source[:source.index("def drift(")], updated[:updated.index("def drift(")])
        self.assertEqual(source[source.index("\ndef check("):], updated[updated.index("\ndef check("):])

    def test_unknown_upstream_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Unknown PM drift"):
            self.adapter.patch_source("def drift(): pass\n")

    def test_cli_patches_only_temporary_target(self):
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "pm").mkdir()
            target = root / "pm/install.py"
            target.write_text((SOURCE / "pm/install.py").read_text())
            for _ in range(2):
                result = subprocess.run([sys.executable, str(PATCH), str(root)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(target.read_text(), self.adapter.patch_source(target.read_text()))


def probe_main() -> int:
    """0=contract satisfied, 1=assertion failure, 2=incomplete/broken probe.

    Probe ONLY runtime behavior, without calling or testing the text adapter.
    This lets a different upstream implementation satisfy the same contract.
    """
    with patch.dict(os.environ, {"HERMES_TEST_USE_SOURCE_AS_IS": "1"}):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(SealedRuntimeDriftTests)
        expected = suite.countTestCases()
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    if (not expected or result.testsRun != expected or result.errors or
            result.skipped or result.expectedFailures or result.unexpectedSuccesses):
        return 2
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        raise SystemExit(probe_main())
    unittest.main(verbosity=2)
