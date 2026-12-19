"""Offline setup diagnostics. Never launch Rovo or display environment values."""

import os
import shutil
from pathlib import Path

from omnigent.harness_plugins import harness_aliases, plugin_state

from .inner.rovo_harness import _build_rovo_executor


def main() -> int:
    errors = []
    installed = any(c.name == "omnigent-rovo" for c in plugin_state().contributions)
    if not installed or harness_aliases().get("rovo") != "rovo-cli":
        errors.append("Reinstall omnigent-rovo in the same Python environment as omnigent.")
    try:
        _build_rovo_executor()  # Validate settings without starting a session.
    except ValueError as exc:
        # Float conversion errors can contain the raw value. Report only the setting.
        setting = str(exc).split(" ", 1)[0]
        if not setting.startswith("HARNESS_ROVO_"):
            setting = "HARNESS_ROVO_STARTUP_TIMEOUT"
        errors.append(f"Check {setting} in the harness configuration.")

    cwd = Path(os.environ.get("HARNESS_ROVO_CWD") or os.getcwd()).absolute()
    rovo = os.environ.get("HARNESS_ROVO_PATH")
    acli = os.environ.get("HARNESS_ROVO_ACLI_PATH")
    config = os.environ.get("HARNESS_ROVO_CONFIG_FILE")
    if rovo and acli:
        errors.append("Set HARNESS_ROVO_PATH or HARNESS_ROVO_ACLI_PATH, never both.")
    if not cwd.is_dir() or not os.access(cwd, os.X_OK):
        errors.append("Set HARNESS_ROVO_CWD to an accessible directory.")
    else:
        # Relative executable paths and PATH entries are interpreted in the child cwd.
        binary = acli or rovo or "rovo"
        search = os.pathsep.join(str(cwd / p) for p in os.get_exec_path())
        if os.path.dirname(binary):
            binary = str(cwd / binary)
        if not shutil.which(binary, path=search):
            setting = "HARNESS_ROVO_ACLI_PATH" if acli else "HARNESS_ROVO_PATH"
            errors.append(f"Install the launcher or set {setting} to an executable.")
        if config and (not (cwd / config).is_file() or not os.access(cwd / config, os.R_OK)):
            errors.append("Set HARNESS_ROVO_CONFIG_FILE to a readable file.")

    if errors:
        for error in errors:
            print(f"FAIL  {error}")
        return 1
    command = "acli rovodev acp" if acli else "rovo acp"
    print(f"OK  Plugin, workspace, settings and {command} launcher found.")
    print("Offline checks only. Verify authentication and ACP support separately.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
