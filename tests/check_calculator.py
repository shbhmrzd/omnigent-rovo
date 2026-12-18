"""Run the live eval's arithmetic assertions in the prompted workspace."""

from runpy import run_path

add = run_path("calculator.py")["add"]

assert add(2, 3) == 5
assert add(-2, 5) == 3
assert add(0, 0) == 0
