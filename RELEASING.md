# Releasing omnigent-rovo

A published GitHub release triggers `.github/workflows/publish.yml`. The workflow
runs CI first, then builds and uploads to PyPI using Trusted Publishing (OIDC).
The normal release path does not need a PyPI API token, `.pypirc`, or Twine upload.

## Validate the change and versioned artifacts

1. Start from a clean checkout of the intended release commit. Install development
   dependencies and build tooling with `uv pip install -e ".[dev]" build`.
2. Run `python -m pytest -q`, `ruff check .`, and `ruff format --check .`.
   Confirm the deterministic suite passes with minimum Omnigent (0.4.0) and the
   current release. PR/release CI covers Python 3.12 and 3.13.
3. Authenticate the selected Rovo launcher. Run the live evaluations on current
   Omnigent:
   ```bash
   ROVO_UPGRADE_MODE=off RUN_ROVO_LIVE_EVALS=1 python -m pytest tests/test_live_rovo.py -v
   ```
   These tests consume model usage. They must demonstrate the actual file edit,
   independent correctness assertions, session reuse, and HTTP streaming.
4. Update `pyproject.toml` and `CHANGELOG.md` together. Build the versioned wheel
   and source distribution into a fresh output directory:
   ```bash
   python -m build --outdir /tmp/omnigent-release-dist
   python scripts/check_dist.py /tmp/omnigent-release-dist
   ```
   Use a new/empty directory for each release; do not mix older wheels into it.
5. Install that wheel into separate temporary environments for minimum/current
   Omnigent. From outside the source checkout, run:
   ```bash
   python /absolute/path/to/omnigent-rovo/scripts/check_install.py
   ```
   Copy the complete `tests/` directory to a temporary directory outside the
   checkout and run it with the wheel environment's Python:
   ```bash
   python -m pytest -q -o asyncio_mode=auto \
     -o asyncio_default_fixture_loop_scope=function /absolute/path/to/copied/tests
   ```
   Ensure `PYTHONPATH` does not point at the source checkout. Repeat the live
   evaluations against the versioned wheel using current Omnigent.
6. Confirm the full terminal path with `omni run --harness rovo --server local
   -p "Reply with OK. Do not use tools."`. Use an isolated temporary Omnigent
   data/config directory for this check and stop its runtime afterward. ACP-only
   success does not establish that the terminal integration works.
7. Record versions and results, including any failed attempts, in the PR. Merge
   the reviewed change and wait for main-branch CI to pass before publishing.

## Publish through GitHub

Create the version tag and GitHub release from the validated main commit. The tag
must match the package version (for example, `v0.2.1` for package version `0.2.1`).
Prepare the release notes before publishing: publishing the release starts the
upload automatically. A draft release does not trigger it.

Watch the **Publish to PyPI** run under the repository's Actions tab, or use:

```bash
gh run list --repo shbhmrzd/omnigent-rovo --workflow publish.yml --limit 5
gh run watch RUN_ID --repo shbhmrzd/omnigent-rovo --exit-status
```

The workflow rebuilds artifacts from the tagged source. It does not upload a
maintainer's local wheel. Keep the validated source commit and local artifact
hashes in the release record, and distinguish those from the CI-built artifacts.
Do not claim byte-for-byte identity without comparing hashes.

## Verify publication

Check the release and PyPI metadata for the intended version. This example is
read-only and can be rehearsed against the existing 0.2.1 release:

```bash
gh release view v0.2.1 --repo shbhmrzd/omnigent-rovo \
  --json tagName,targetCommitish,publishedAt,url
python - <<'PYPI'
import json
import urllib.request
with urllib.request.urlopen("https://pypi.org/pypi/omnigent-rovo/0.2.1/json", timeout=20) as response:
    release = json.load(response)
assert release["info"]["version"] == "0.2.1"
for artifact in release["urls"]:
    assert not artifact["yanked"]
    print(artifact["filename"], artifact["digests"]["sha256"])
PYPI
```

Replace the version for the actual release. Compare PyPI SHA-256 values with the
corresponding CI-produced files, or GitHub release assets if attached. A local
hash can be calculated with `shasum -a 256 /path/to/artifact`. If hashes differ,
investigate build provenance and packaging differences before claiming the files
are identical. Finally install the exact published version in a fresh environment
and repeat plugin discovery/health checks. Remove any temporary publication-pending
notice from release notes only after verifying PyPI.

## Trusted Publisher configuration

The existing PyPI project uses these GitHub publisher fields:

| Field | Value |
| --- | --- |
| Owner | `shbhmrzd` |
| Repository | `omnigent-rovo` |
| Workflow filename | `publish.yml` |
| GitHub environment | `pypi` |

Manage this under the **existing project's Publishing settings** on PyPI. A pending
publisher is for creating a project that does not yet exist. The publishing job
must use `environment: pypi` and `id-token: write`; the repository/environment
must be configured consistently with the publisher.

See [PyPI Trusted Publishers](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).

## Recover a failed upload

- If validation fails, fix the failing check before attempting publication.
- If the OIDC exchange reports `invalid-publisher`, compare the run's repository,
  workflow filename, and environment with the existing PyPI publisher. After
  correcting configuration, rerun failed jobs on the same run:
  ```bash
  gh run rerun RUN_ID --repo shbhmrzd/omnigent-rovo --failed
  gh run watch RUN_ID --repo shbhmrzd/omnigent-rovo --exit-status
  ```
- First check whether the intended files already exist on PyPI. Published files
  cannot be replaced. Investigate partial/duplicate uploads before retrying;
  do not delete and recreate releases or bump versions solely to retry an OIDC
  exchange. A changed package artifact requires a genuinely new version.

## Troubleshooting local validation

| Symptom | Check |
| --- | --- |
| Rovo executable missing | Verify `rovo` is on PATH, or set `HARNESS_ROVO_PATH` to the actual executable. Run `rovo acp --help`. |
| Authentication failure | Run `rovo auth status`, then `rovo auth login` if needed. |
| Older acli installation | Set only `HARNESS_ROVO_ACLI_PATH=acli`; authenticate with `acli rovodev auth login`. Do not also set `HARNESS_ROVO_PATH`. |
| Startup deadline exceeded | Inspect the diagnostic tail and Rovo MCP configuration; adjust `HARNESS_ROVO_STARTUP_TIMEOUT` when justified. |
| Plugin not discovered | Install core and plugin in the same Python environment; run `scripts/check_install.py` against a wheel outside the checkout. |
| HTTP tests cannot bind Unix sockets | Run in an environment that permits local sockets. Do not disable the tests or count a sandbox denial as a passing integration check. |
| Live response contains extra prose | Use the existing marker-based assertions and independent file checks; investigate failures instead of weakening assertions to obtain a pass. |
