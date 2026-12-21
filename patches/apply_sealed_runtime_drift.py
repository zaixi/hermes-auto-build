#!/usr/bin/env python3
"""Build-only compatibility fix for sealed PM base-vs-runtime diagnostics.

Do not change venv_is_current or sync/admission: only passive drift diagnostics
compare an unextended sealed payload with the plugin-free selection it shipped.
This is a downstream fix, not an upstream release backport.
"""
from pathlib import Path
import argparse

OLD = '''        try:
            if not venv_is_current():
                problems["venv"] = "out of sync with uv.lock"
        except (OSError, RuntimeError, ValueError) as exc:
            problems["venv"] = str(exc)
'''

NEW = '''        try:
            # Sealed base selections are built with plugin_dirs=[]; profile plugins
            # are not build inputs. Only a published runtime selection owns their
            # union. Keep currency probes and admission/sync strict and unchanged.
            from hermes_cli.venv_sync import _is_sealed

            runtime_selection = Facts(paths.runtime_facts_path(), strict=True).get("venv")
            base_only = runtime_selection is None and _is_sealed(paths.repo_root())
            inputs = {"plugins": Members([])} if base_only else {}
            if not venv_is_current(**inputs):
                problems["venv"] = "out of sync with uv.lock"
        except (OSError, RuntimeError, ValueError) as exc:
            problems["venv"] = str(exc)
'''

# v1.0.8 can reuse a verdict calculated for the launch's plugin union. This is
# still useful for an extended runtime or checkout, but not for a shipped base.
OLD_WITH_VERDICT = OLD.replace(
    "if not venv_is_current():",
    "if not (venv_is_current() if venv_current is None else venv_current):",
)
NEW_WITH_VERDICT = NEW.replace(
    '            runtime_selection = Facts(paths.runtime_facts_path(), strict=True).get("venv")\n'
    '            base_only = runtime_selection is None and _is_sealed(paths.repo_root())\n'
    '            inputs = {"plugins": Members([])} if base_only else {}\n'
    '            if not venv_is_current(**inputs):',
    '            base_only = (_is_sealed(paths.repo_root()) and\n'
    '                         Facts(paths.runtime_facts_path(), strict=True).get("venv") is None)\n'
    '            if base_only:\n'
    '                current = venv_is_current(plugins=Members([]))\n'
    '            else:\n'
    '                current = venv_is_current() if venv_current is None else venv_current\n'
    '            if not current:',
)
AUDITED_DRIFT_BLOCKS = ((OLD, NEW), (OLD_WITH_VERDICT, NEW_WITH_VERDICT))


def patch_source(source: str) -> str:
    """Recognize only the audited drift block; upstream changes require review."""
    start = source.find("\ndef drift(")
    end = source.find("\ndef check(", start + 1)
    if start < 0 or end < 0 or "from pm.plugin_inputs import" not in source:
        raise ValueError("Unknown PM drift implementation; review upstream before building")
    block = source[start:end]
    known = sum(source.count(marker) for pair in AUDITED_DRIFT_BLOCKS for marker in pair)
    if known != 1:
        raise ValueError("Unknown PM drift implementation; review upstream before building")
    for before, after in AUDITED_DRIFT_BLOCKS:
        if after in block:
            return source
        if before in block:
            result = source[:start] + block.replace(before, after, 1) + source[end:]
            compile(result, "pm/install.py", "exec")
            return result
    raise ValueError("Unknown PM drift implementation; review upstream before building")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="build-stage Hermes source root")
    args = parser.parse_args()
    target = args.source / "pm/install.py"
    if not target.exists():
        if (args.source / "pm/build_env.py").exists():
            raise ValueError("PM build API exists but install engine is missing")
        print("Legacy non-PM image: no sealed PM drift patch needed")
        return 0
    source = target.read_text(encoding="utf-8")
    updated = patch_source(source)
    if updated != source:
        target.write_text(updated, encoding="utf-8")
    print("Sealed PM base/runtime drift diagnostic fix ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
