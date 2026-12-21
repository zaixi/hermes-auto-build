"""Offline build smoke checks; no provider calls or persistent services."""
from importlib import import_module, metadata
from io import BytesIO
from pathlib import Path
import argparse
import json
import shutil
import subprocess
import tempfile
from install_image_dependencies import feature_requirements


def verify_cli_tools() -> None:
    if shutil.which("agent-browser") or Path("/usr/local/lib/node_modules/agent-browser").exists():
        raise RuntimeError("Unexpected legacy CLI: agent-browser")
    if not shutil.which("lark-cli"):
        raise RuntimeError("Missing runtime CLI on PATH: lark-cli")
    # Keep upstream shim precedence in regular shells and the terminal tool's
    # login shell; both must still discover the report-processing packages.
    shell_check = (
        "set -e; if command -v agent-browser >/dev/null; then exit 1; fi; lark-cli --version; "
        "python -c 'import pandas, openpyxl'; "
        "if [ -x /opt/hermes/bin/hermes ]; then "
        'test "$(command -v hermes)" = /opt/hermes/bin/hermes; fi'
    )
    for mode in ("-c", "-lc"):
        subprocess.run(["/bin/sh", mode, shell_check],
                       check=True, timeout=30, cwd="/")
    subprocess.run(["/usr/local/bin/hermes-chromium", "--version"], check=True, timeout=30, cwd="/")
    print("Legacy CLI absent; lark-cli, Chromium and login-shell PATH OK", flush=True)


def verify_browser() -> None:
    # Run the real Hermes entry point under the runtime UID, with the Dockerfile's
    # disposable HOME/HERMES_HOME/XDG paths. No accounts or network are needed.
    browser = import_module("tools.browser_use_cli")
    code = 'new_tab("data:text/html,%3Ctitle%3Ehermes-image-smoke%3C/title%3E")\nprint(js("document.title"))'
    try:
        result = json.loads(browser.browser_exec(code, timeout_s=60))
        # Navigation can print progress before the final document.title result.
        lines = result["output"].rstrip().splitlines() if isinstance(result.get("output"), str) else []
        if (result.get("success") is not True or result.get("exit_code") != 0
                or not lines or lines[-1] != "hermes-image-smoke"):
            raise RuntimeError(f"browser_exec smoke failed: {result!r}")
    finally:
        browser.stop_harness_daemons()
    print("Hermes browser_exec local Chromium page title OK", flush=True)


def verify_pm_runtime_tools() -> None:
    from pm import installed_package

    package = installed_package("pnpm")
    if package is None or package.binary is None:
        raise RuntimeError("Missing lockfile-current PM pnpm entry")
    result = subprocess.run([str(package.binary), "--version"], check=True,
                            capture_output=True, text=True, timeout=30, cwd="/")
    if result.stdout.strip() != package.version:
        raise RuntimeError("PM pnpm executable version does not match recorded version")
    print(f"PM pnpm entry/version OK: {package.version}", flush=True)


def main() -> int:
    from packaging.requirements import Requirement

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("/opt/hermes"))
    parser.add_argument("--requirements", type=Path)
    parser.add_argument("--check-hermes", action="store_true")
    args = parser.parse_args()

    verify_cli_tools()
    verify_browser()

    custom = args.requirements or args.source / "requirements-custom.txt"
    specifications = [line.strip() for line in custom.read_text().splitlines()
                      if line.strip() and not line.lstrip().startswith("#")]
    for requirements in feature_requirements(args.source).values():
        specifications.extend(requirements)
    for specification in specifications:
        requirement = Requirement(specification)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        installed = metadata.version(requirement.name)
        if requirement.specifier and installed not in requirement.specifier:
            raise RuntimeError(f"Unsatisfied image dependency: {requirement} (installed {installed})")
        print(f"Dependency OK: {requirement.name}=={installed}", flush=True)

    for module in ("pandas", "openpyxl", "hermes_keenable_web", "hindsight_client",
                   "hindsight_embed", "lark_oapi", "edge_tts", "pilk", "qrcode", "websockets"):
        import_module(module)
        print(f"Import OK: {module}", flush=True)

    import pandas as pd
    frame = pd.DataFrame({"姓名": ["测试"], "金额": [123]})
    workbook = BytesIO()
    frame.to_excel(workbook, index=False, engine="openpyxl")
    workbook.seek(0)
    pd.testing.assert_frame_equal(frame, pd.read_excel(workbook, engine="openpyxl"))
    print("XLSX round-trip OK", flush=True)

    import pilk
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        pcm, silk, decoded = root / "input.pcm", root / "audio.silk", root / "output.pcm"
        pcm.write_bytes(b"\0\0" * 24000)
        pilk.encode(str(pcm), str(silk), pcm_rate=24000, tencent=True)
        pilk.decode(str(silk), str(decoded), pcm_rate=24000)
        if silk.stat().st_size == 0 or decoded.stat().st_size == 0:
            raise RuntimeError("Silk native codec produced empty output")
    print("Silk native encode/decode OK", flush=True)

    from PIL import ImageFont
    font = ImageFont.truetype("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 24)
    if font.getbbox("中文财务报表") is None:
        raise RuntimeError("Chinese font could not be loaded")
    print("Chinese font load OK", flush=True)
    if args.check_hermes:
        import subprocess
        import sys

        subprocess.run([sys.executable, "-c", "import hermes_cli.main, tools.registry"],
                       cwd="/", check=True)
        subprocess.run([str(args.source / ".venv/bin/hermes"), "--version"],
                       cwd="/", check=True)
        facts = args.source / "tools/facts.json"
        if facts.exists():
            facts.read_text()
        if (args.source / "pm/build_env.py").is_file():
            # This smoke runs under the runtime UID, not the root builder.
            verify_pm_runtime_tools()
            # --version is metadata-only and cannot detect startup PM drift.
            subprocess.run([
                sys.executable, "-c",
                "from pathlib import Path; "
                "from hermes_cli.venv_sync import check_runtime; "
                f"problem = check_runtime(Path({str(args.source)!r})); "
                "raise SystemExit(problem)",
            ], cwd="/", check=True)
        print("Hermes source binding, CLI, runtime drift and metadata access OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
