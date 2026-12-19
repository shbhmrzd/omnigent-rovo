"""Offline checks must not run the configured executable or display user values."""

import os
import subprocess
import sys
from unittest.mock import patch

import pytest


def diagnose(tmp_path, **settings):
    marker = tmp_path / "invoked"
    launcher = tmp_path / "rovo"
    launcher.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\n')
    launcher.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_ROVO_")}
    env.update(
        {
            "HARNESS_ROVO_CWD": str(tmp_path),
            "HARNESS_ROVO_SITE_URL": "private-site-value",
            "PATH": str(tmp_path) + os.pathsep + env["PATH"],
            **settings,
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "omnigent.community.harness.rovo.doctor"],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert not marker.exists()
    assert "private-site-value" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    return result


@pytest.mark.parametrize("legacy", [False, True])
def test_doctor_does_not_run_a_prompt(tmp_path, legacy):
    config = tmp_path / "local.yml"
    config.write_text("private-site-value")
    settings = {"HARNESS_ROVO_ACLI_PATH": "./rovo"} if legacy else {}
    result = diagnose(tmp_path, HARNESS_ROVO_CONFIG_FILE="local.yml", **settings)
    assert result.returncode == 0, result.stdout
    assert ("acli" if legacy else "rovo acp") in result.stdout
    assert "authentication" in result.stdout


@pytest.mark.parametrize(
    ("settings", "detail"),
    [
        ({"HARNESS_ROVO_PATH": "./missing"}, "HARNESS_ROVO_PATH"),
        ({"HARNESS_ROVO_PATH": "rovo", "HARNESS_ROVO_ACLI_PATH": "acli"}, "both"),
        ({"HARNESS_ROVO_CWD": "/missing-rovo-workspace-for-test"}, "HARNESS_ROVO_CWD"),
        ({"HARNESS_ROVO_CONFIG_FILE": "missing.yml"}, "HARNESS_ROVO_CONFIG_FILE"),
        ({"HARNESS_ROVO_TURN_TIMEOUT": "private-site-value"}, "HARNESS_ROVO_TURN_TIMEOUT"),
        ({"HARNESS_ROVO_STARTUP_TIMEOUT": "private-site-value"}, "HARNESS_ROVO_STARTUP_TIMEOUT"),
    ],
)
def test_doctor_reports_configuration_failures(tmp_path, settings, detail):
    result = diagnose(tmp_path, **settings)
    assert result.returncode == 1 and detail in result.stdout


def test_missing_discovery_names_installation_fix(capsys):
    from omnigent.community.harness.rovo import doctor

    with patch.object(doctor, "harness_aliases", return_value={}):
        assert doctor.main() == 1
    assert "install" in capsys.readouterr().out
