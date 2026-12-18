"""Check a release tag against the package version in the current checkout."""

import sys
import tomllib
from pathlib import Path

if __name__ == "__main__":
    (actual,) = sys.argv[1:]
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    expected = f"v{project['version']}"
    if actual != expected:
        sys.exit(f"Release tag {actual!r} does not match expected tag {expected!r}")
