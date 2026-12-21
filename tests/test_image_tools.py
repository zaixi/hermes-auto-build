"""Offline regressions for browser markers and npm command visibility."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class ImageToolTests(unittest.TestCase):
    def adapter(self):
        source = ROOT / "scripts/image_browser.py"
        self.assertTrue(source.is_file(), "Missing shared browser-marker selection")
        spec = importlib.util.spec_from_file_location("image_browser", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def fixture(self, root):
        binary = root / "managed-chromium"
        binary.write_text("#!/bin/sh\nprintf 'Chromium fixture\\n'\n")
        binary.chmod(0o755)
        return binary

    def test_current_and_legacy_markers_are_supported_without_a_download(self):
        adapter = self.adapter()
        for name in ("chromium-executable-path", "agent-browser-executable-path"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                binary = self.fixture(root)
                (root / name).write_text(str(binary) + "\n")
                self.assertEqual(adapter.browser_path(root, system_browser=None), binary)

    def test_current_marker_wins_over_legacy(self):
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = self.fixture(root)
            (root / "chromium-executable-path").write_text(str(binary))
            (root / "agent-browser-executable-path").write_text("/obsolete/browser")
            self.assertEqual(adapter.browser_path(root, system_browser=None), binary)

    def test_invalid_marker_fails_closed_instead_of_downloading_another_browser(self):
        adapter = self.adapter()
        for name in ("chromium-executable-path", "agent-browser-executable-path"):
            for value in ("", "relative/chrome", "/does/not/exist"):
                with self.subTest(name=name, value=value), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / name).write_text(value)
                    with self.assertRaisesRegex(ValueError, "Invalid.*marker"):
                        adapter.browser_path(root, system_browser=None)

    def test_nonexecutable_marker_is_rejected(self):
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = self.fixture(root)
            binary.chmod(0o644)
            (root / "chromium-executable-path").write_text(str(binary))
            with self.assertRaises(ValueError):
                adapter.browser_path(root, system_browser=None)

    def test_no_marker_uses_system_browser_or_reports_missing(self):
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(adapter.browser_path(root, system_browser=None))
            binary = self.fixture(root)
            self.assertEqual(adapter.browser_path(root, system_browser=str(binary)), binary)

    def test_link_cli_reuses_browser_and_executes_it(self):
        self.adapter()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = self.fixture(root)
            (root / "chromium-executable-path").write_text(str(binary))
            link = root / "hermes-chromium"
            subprocess.run(["python3", str(ROOT / "scripts/image_browser.py"),
                            "--marker-dir", str(root), "--link", str(link)], check=True)
            self.assertEqual(link.resolve(), binary)
            result = subprocess.run([str(link), "--version"], check=True, capture_output=True, text=True)
            self.assertIn("Chromium fixture", result.stdout)

    def test_dockerfile_inherits_supported_upstream_path_without_legacy_hook(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertFalse(any(line.startswith("ENV PATH=") for line in dockerfile.splitlines()),
                         "Do not prepend the baked venv ahead of the upstream Hermes shim")
        self.assertNotIn("hermes-path.sh", dockerfile)
        self.assertNotIn("RUN if [ ! -r /etc/profile.d/hermes.sh ]; then", dockerfile)

    def test_real_tool_staging_regression_is_mandatory_under_runtime_uid(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn("COPY tests/test_pm_tool_staging_live.py /tmp/", dockerfile)
        self.assertIn("HERMES_TOOL_SOURCE=/opt/hermes", dockerfile)
        self.assertIn("HERMES_TOOL_PM_PYTHON=/opt/hermes/pm-runtime/bin/python", dockerfile)
        self.assertIn("HERMES_TOOL_SEED_STORE=/tmp/image-tool-seed", dockerfile)
        self.assertIn("stage_tools(['node'], source_store=Path('/opt/hermes/tools')", dockerfile)
        self.assertIn("chown -R hermes /tmp/image-tool-seed", dockerfile)
        self.assertNotIn("chmod -R 777", dockerfile)
        self.assertIn("HERMES_IMAGE_ADAPTER=/tmp/install_image_dependencies.py", dockerfile)
        self.assertIn("/tmp/test_pm_tool_staging_live.py", dockerfile)
        self.assertGreaterEqual(dockerfile.count("s6-setuidgid hermes"), 2)

    def runtime_smoke_run(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        for block in dockerfile.split("\nRUN "):
            if "verify_image_dependencies.py --check-hermes" in block:
                return dockerfile, block
        self.fail("runtime smoke RUN block not found")

    def test_build_smoke_cannot_pollute_the_runtime_uid_remap_directory(self):
        dockerfile, run = self.runtime_smoke_run()
        # The base owns XDG_RUNTIME_DIR; redeclaring it here would drift.
        self.assertNotRegex(dockerfile, r"(?m)^\s*ENV\b.*\bXDG_RUNTIME_DIR=")
        # Pin the expected base value instead of deleting an unchecked variable
        # as root: an empty, trailing-slash or moved value must fail the build,
        # with a diagnostic naming the actual value.
        self.assertIn("runtime_dir=/tmp/hermes-runtime", run)
        self.assertIn('test "${XDG_RUNTIME_DIR:-}" = "$runtime_dir" ||', run)
        self.assertIn("update the pin in this Dockerfile", run)
        # Exactly one export: a second one would put a smoke back on the base
        # directory without tripping any other assertion.
        self.assertEqual(run.count("export XDG_RUNTIME_DIR="), 1)
        self.assertIn("export XDG_RUNTIME_DIR=/tmp/image-smoke-home/runtime", run)
        export_at = run.index("export XDG_RUNTIME_DIR=")
        self.assertLess(export_at, run.index("--check-hermes"))
        pm, = [block for block in dockerfile.split("\nRUN ") if "/tmp/test_pm_tool_staging_live.py &&" in block]
        self.assertEqual(pm.count("export XDG_RUNTIME_DIR="), 1)
        self.assertLess(pm.index("export XDG_RUNTIME_DIR=/tmp/image-smoke-home/runtime"),
                        pm.index("/tmp/test_pm_tool_staging_live.py"))
        # Leave an empty root-owned seed for stage2 to adopt after remapping.
        self.assertIn('test ! -L "$runtime_dir"', pm)
        self.assertIn('rm -rf "$runtime_dir"', pm)
        self.assertIn('install -d -o root -g root -m 0700 "$runtime_dir"', pm)
        self.assertIn('test -z "$(ls -A "$runtime_dir")"', pm)
        self.assertIn('= "0:0 700"', pm)
        self.assertIn("0:0 700", dockerfile.rstrip().splitlines()[-1],
                      "ownership assertion must be the image's final step")
        # Verify before deleting, so "pin then reset" stays executable.
        self.assertLess(pm.index('test "${XDG_RUNTIME_DIR:-}" = "$runtime_dir"'),
                        pm.index('rm -rf "$runtime_dir"'))
        # No failure swallowing anywhere in the block (|| true, ; :, ...).
        # Note: ':' is non-word, so it needs no trailing \b (which never
        # matches after it); 'true' must not swallow 'truthy' style words.
        self.assertNotRegex(run + pm, r"(\|\||;)\s*(?:true\b|:)")

    def test_dockerfile_installs_npm_commands_into_stable_runtime_path(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn("npm install -g --prefix /usr/local", dockerfile)
        npm_line, = [line for line in dockerfile.splitlines() if line.startswith("RUN npm install ")]
        self.assertIn("--allow-scripts=@larksuite/cli @larksuite/cli", npm_line)
        self.assertNotIn("agent-browser", npm_line)
        self.assertNotIn("AGENT_BROWSER_EXECUTABLE_PATH", dockerfile)
        self.assertIn("image_browser.py", dockerfile)
        self.assertIn("readlink -f /usr/local/bin/hermes-chromium > /etc/hermes/chromium-executable-path", dockerfile)
        self.assertIn("RUN --network=none cd /opt/hermes", dockerfile)
        smoke_step, pm_step = dockerfile.split("RUN --network=none cd /opt/hermes", 1)[1].split("\nRUN ", 1)
        self.assertIn("/tmp/verify_image_dependencies.py --check-hermes", smoke_step)
        self.assertNotIn("/tmp/test_pm_tool_staging_live.py", smoke_step)
        self.assertTrue(pm_step.startswith("cd /opt/hermes"))
        self.assertIn("/tmp/test_pm_tool_staging_live.py &&", pm_step)
        self.assertIn("unset BU_CDP_URL BU_CDP_WS BROWSER_CDP_URL", dockerfile)
        self.assertIn("cloud_provider: local\\n' > /tmp/image-smoke-home/config.yaml", dockerfile)
        workflows = ROOT / ".github/workflows"
        image_builds = [workflows / name for name in ("build.yml", "build-candidate.yml")
                        if (workflows / name).is_file()]
        self.assertTrue(image_builds, "no Hermes image build workflow")
        for workflow in image_builds:
            with self.subTest(workflow=workflow.name):
                self.assertIn("test_image_tools.py", workflow.read_text())

    def test_smoke_checks_cli_and_browser_as_part_of_build_verification(self):
        smoke = (ROOT / "scripts/verify_image_dependencies.py").read_text()
        self.assertIn("def verify_cli_tools", smoke)
        self.assertIn('"agent-browser"', smoke)
        self.assertIn('"lark-cli"', smoke)
        self.assertIn("verify_browser()", smoke)
        self.assertIn('"-lc"', smoke)
        self.assertIn('"-c"', smoke)
        self.assertIn('command -v hermes', smoke)
        self.assertIn('import pandas, openpyxl', smoke)
        self.assertIn("verify_cli_tools()", smoke)

    def smoke_adapter(self):
        with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
            spec = importlib.util.spec_from_file_location(
                "image_smoke", ROOT / "scripts/verify_image_dependencies.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

    def test_browser_smoke_requires_success_and_exact_page_title(self):
        smoke = self.smoke_adapter()
        notice = "new_tab: 641A6B4753F3E35DD65AE5602B7F5C31 data:text/html,%3Ctitle%3Ehermes-image-smoke%3C/title%3E\n"
        for ok, success, exit_code, output in (
            (True, True, 0, "hermes-image-smoke\n"),
            (True, True, 0, notice + "hermes-image-smoke\n"),
            (False, False, 0, "hermes-image-smoke\n"),
            (False, True, 1, "hermes-image-smoke\n"),
            (False, True, 0, notice),
            (False, True, 0, notice + "wrong-hermes-image-smoke\n"),
            (False, True, 0, "hermes-image-smoke\nwrong-title\n"),
        ):
            payload = json.dumps(dict(success=success, exit_code=exit_code, output=output))
            with self.subTest(payload=payload), patch.object(smoke, "import_module") as importer:
                module = importer.return_value
                module.browser_exec.return_value = payload
                if ok:
                    smoke.verify_browser()
                else:
                    with self.assertRaisesRegex(RuntimeError, "browser_exec smoke"):
                        smoke.verify_browser()
                module.stop_harness_daemons.assert_called_once_with()
                code, = module.browser_exec.call_args.args
                self.assertIn("new_tab(", code)
                self.assertIn("document.title", code)
                self.assertFalse(module.browser_exec.call_args.kwargs.get("local", False))

    def test_smoke_rejects_legacy_cli_even_if_lark_is_installed(self):
        smoke = self.smoke_adapter()
        with patch.object(smoke.shutil, "which", side_effect=lambda name: f"/usr/local/bin/{name}"), \
                patch.object(smoke.subprocess, "run"):
            with self.assertRaisesRegex(RuntimeError, "Unexpected legacy CLI"):
                smoke.verify_cli_tools()

    def test_smoke_rejects_missing_cli_before_launching_browser(self):
        smoke = self.smoke_adapter()
        with patch.object(smoke.shutil, "which", return_value=None), \
                patch.object(smoke.Path, "exists", return_value=False), \
                patch.object(smoke.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "Missing runtime CLI"):
                smoke.verify_cli_tools()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
