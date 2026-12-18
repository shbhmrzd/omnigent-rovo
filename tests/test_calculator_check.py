"""A same-size live edit can share an mtime with stale Python bytecode."""

import os
import py_compile
import subprocess
import sys
from pathlib import Path


def test_checker_uses_current_source(tmp_path):
    source = tmp_path / "calculator.py"
    checker = Path(__file__).with_name("check_calculator.py")
    for operator in ("-", "+", "*"):
        source.write_text(f"def add(a, b):\n    return a {operator} b\n")
        os.utime(source, (1700000000, 1700000000))
        if operator == "-":
            py_compile.compile(source, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        result = subprocess.run([sys.executable, checker], cwd=tmp_path, capture_output=True)
        assert (result.returncode == 0) == (operator == "+"), result.stderr
