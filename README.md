# omnigent-rovo

Community harness plugin that brings [Atlassian Rovo Dev](https://support.atlassian.com/rovo/docs/use-rovo-dev-cli/) to [Omnigent](https://github.com/omnigent-ai/omnigent) as a first-class harness.

The plugin drives Rovo through its **ACP (Agent Client Protocol)** server over
stdio using `rovo acp`. The terminal command `rovo legacy` is a separate
plain-text interface; it is not the ACP transport and is not used by this plugin.

Older installations can explicitly select `acli rovodev acp` by setting
`HARNESS_ROVO_ACLI_PATH=acli`.

## Which version do I need?

The [0.2.1 release](https://github.com/shbhmrzd/omnigent-rovo/releases/tag/v0.2.1)
uses `rovo acp` and checks the protocol version at startup. The examples on
this branch also cover [unreleased changes](CHANGELOG.md#unreleased).

| Capability | 0.2.1 | Development branch |
|---|---|---|
| Startup deadline | Configurable | Also applies to model selection |
| Prompt deadline | 600 seconds in the harness | Configurable with `HARNESS_ROVO_TURN_TIMEOUT` |
| Model selection | Explicit override | Also reports choices when the peer and core support them |
| Context tokens | Unavailable | Reported when the peer sends a valid update |
| Offline doctor, permission policy and idle expiry | Unavailable | Included |

Check the code you installed with `python -m pip show omnigent-rovo`.
An editable checkout can report the last release number until the next version
bump. For that case, also check the checkout's branch and commit.
See the [migration guide](#migrating-from-010) for older acli installations.

## Quick start

Use Python 3.12 or later in an activated virtual environment. Install a Rovo CLI
build with ACP support, then check the launcher and sign in with an account that
has Rovo access:

```bash
rovo acp --help
rovo auth login
rovo auth status
```

```bash
# Install both packages
uv pip install omnigent omnigent-rovo

# Or with pip
pip install omnigent omnigent-rovo
```

From your project directory, send a first prompt through the local Omnigent server:

```bash
omni run --harness rovo --server local -p "Reply with OMNIGENT_ROVO_OK. Do not use tools."
```

Look for `OMNIGENT_ROVO_OK` in the reply. That response exercises plugin
discovery, the local runner, and a prompt to the authenticated Rovo ACP process.
If startup fails, see [Troubleshooting](#troubleshooting).

Omnigent automatically discovers the plugin and makes `rovo` available as a harness:

```yaml
# agent.yaml
harness: rovo
```

## Verifying the installation

On the development branch, run this offline check in the same environment as Omnigent:

```bash
python -m omnigent.community.harness.rovo.doctor
```

It checks plugin discovery, the selected executable, workspace, explicit config file
and timeout settings. Exit status 1 means a check failed. It sends no prompts and
does not verify sign-in, CLI capabilities or the contents of the config file.

For a manual discovery check on any version, run the following snippet.

```bash
python -c "
from omnigent.harness_plugins import plugin_state, harness_aliases, harness_labels
state = plugin_state()
print('Contributions:', [c.name for c in state.contributions])
print('rovo alias:', harness_aliases().get('rovo'))
print('Label:', harness_labels().get('rovo-cli'))
"
```

Expected output:

```
Contributions: ['omnigent', 'omnigent-rovo']
rovo alias: rovo-cli
Label: Rovo Dev
```

If `omnigent-rovo` does not appear in the list, make sure both packages are installed in the same Python environment.

## Prerequisites

1. Install a Rovo CLI build that supports `rovo acp` and ensure `rovo` is on `PATH`.
2. Run `rovo auth login` using an account with Rovo access.
3. Verify `rovo auth status` and `rovo acp --help`.

For an older `acli` installation, set `HARNESS_ROVO_ACLI_PATH=acli` and use
`acli rovodev auth login` / `acli rovodev auth status` instead. Omnigent's setup
metadata describes the default `rovo` launcher; configure and authenticate the
older launcher manually.

### Migrating from 0.1.0

The default launch command changes from `acli rovodev acp` to `rovo acp`.
Rovo uses its own authentication and default configuration (`~/.rovo/config.yml`).
Existing users who need the old launch command must set `HARNESS_ROVO_ACLI_PATH`.
Do not set both launcher paths.

Headless sessions default `ROVO_UPGRADE_MODE` to `off` so an automatic CLI update
cannot stall the ACP handshake. Upgrade Rovo explicitly outside Omnigent.
ACP startup defaults to a 120-second deadline; prompt turns default to 600 seconds.
Startup errors include at most 16 KiB of recent subprocess stderr, with a truncation
marker when older output was discarded. ACP stdout frames are limited to 8 MiB;
oversized frames report that limit explicitly.

## Idle sessions

By default a healthy Rovo process stays warm until its conversation closes.
To release idle processes, set `HARNESS_ROVO_IDLE_TIMEOUT` to a finite positive
number of seconds, for example `900` for 15 minutes. Each conversation has its
own timer. The timer runs between turns and never interrupts an active prompt.

After expiry, the next prompt starts a new session with the current system
instructions. Conversation memory is lost. Leave the setting unset when
continuity across long pauses matters.

## Session recovery

After an ACP failure, the next turn starts a new session and receives the current
system instructions again. Previous conversation memory is not restored, and
prior prompts or tool operations are not automatically replayed. Healthy sessions
remain warm across turns.

## Tool permission requests

Set `HARNESS_ROVO_PERMISSION_MODE` before starting the harness. The default
`auto` keeps the existing headless behaviour, preferring a one-time approval
and potentially granting persistent approval when offered. Use `once` to
accept only an explicit one-time approval, or `deny` to select a one-time
rejection. Both restrictive modes cancel the request when the required option
is missing. A cancelled prompt cannot approve a late permission request.

This setting applies only when Rovo asks the harness for permission over ACP.
Tools Rovo can already run without asking remain available.

## Context usage

When the ACP peer sends a [usage update](https://agentclientprotocol.com/protocol/v1/prompt-turn#session-usage-updates),
the completed turn reports the latest context token count in `usage.context_tokens`.
This measures how much context the conversation currently occupies. A turn with
no valid update leaves usage unset. The harness keeps cumulative session cost
separate from per-turn billing.

## Input support

This harness accepts text prompts and text content blocks. Image, file, and audio
attachments are rejected with an explicit error; their encoded data is not sent
as prompt text. Paste relevant textual content instead.

## Configuration

See the [configuration cookbook](#configuration-cookbook) for complete commands.

The harness reads configuration from environment variables (set automatically by the Omnigent runner, or manually for standalone use):

| Variable | Description | Default |
|---|---|---|
| `HARNESS_ROVO_MODEL` | Model display name, e.g. `"Claude Sonnet 4.6"` | Rovo's default |
| `HARNESS_ROVO_CWD` | Working directory for the Rovo Dev subprocess | Current directory |
| `HARNESS_ROVO_PATH` | Path to the `rovo` binary | `rovo` from `PATH` |
| `HARNESS_ROVO_ACLI_PATH` | Opt into `acli rovodev acp`; mutually exclusive with `HARNESS_ROVO_PATH` | Unset |
| `HARNESS_ROVO_CONFIG_FILE` | Rovo Dev `--config-file` path | `~/.rovo/config.yml` (or `~/.rovodev/config.yml` with acli) |
| `HARNESS_ROVO_STARTUP_TIMEOUT` | Deadline in seconds for ACP startup and each model-selection request (increase for slow integrations) | `120` |
| `HARNESS_ROVO_TURN_TIMEOUT` | Seconds allowed for one ACP prompt after startup. Use a finite positive number. | `600` |
| `HARNESS_ROVO_SITE_URL` | Rovo Dev `--site-url` value | None |
| `HARNESS_ROVO_PERMISSION_MODE` | [Tool permission requests](#tool-permission-requests) on the development branch | `auto` |
| `HARNESS_ROVO_IDLE_TIMEOUT` | [Idle session expiry](#idle-sessions) in seconds on the development branch | Disabled |

> See [Manage Rovo Dev CLI settings](https://support.atlassian.com/rovo/docs/manage-rovo-dev-cli-settings/) for details on the configuration file format.

## Configuration cookbook

Use these Bash examples in a fresh local Omnigent session. The settings apply to
the command you launch. A running server may still have its original environment.
Replace example paths and model names with ones available on your machine.
Each command sends a real prompt and can consume Rovo usage.

### Work in a specific project and choose a model

Use an existing directory and a model ID advertised by your Rovo installation.
On compatible Omnigent versions, the development build also reports advertised
models to the picker. An explicit per-turn selection takes priority.

```bash
HARNESS_ROVO_CWD="$PWD/project files" \
HARNESS_ROVO_MODEL="Claude Sonnet 4.6" \
omni run --harness rovo --server local -p "Reply READY. Do not use tools."
```

### Select an executable and configuration file

Use an absolute config path so changing workspaces does not change the file.
Set only one launcher variable at a time.

```bash
env -u HARNESS_ROVO_ACLI_PATH \
  HARNESS_ROVO_PATH="$HOME/.local/bin/rovo" \
  HARNESS_ROVO_CONFIG_FILE="$HOME/.rovo/config.yml" \
  omni run --harness rovo --server local -p "Reply READY. Do not use tools."
```

### Use an older acli installation

Authenticate with `acli rovodev auth login` first. This selects the ACP server
in acli and clears the other launcher override for this command.

```bash
env -u HARNESS_ROVO_PATH HARNESS_ROVO_ACLI_PATH=acli \
  omni run --harness rovo --server local -p "Reply READY. Do not use tools."
```

### Give startup and prompts different budgets

On the development branch, allow three minutes for startup and each model
selection, and fifteen minutes for a prompt. Version 0.2.1 only reads the
startup setting. Increasing the prompt budget cannot fix a slow handshake.

```bash
HARNESS_ROVO_STARTUP_TIMEOUT=180 HARNESS_ROVO_TURN_TIMEOUT=900 \
omni run --harness rovo --server local -p "Reply READY. Do not use tools."
```

## How it works

This plugin registers itself via Python's [entry points](https://packaging.python.org/en/latest/specifications/entry-points/) mechanism:

```toml
# pyproject.toml
[project.entry-points."omnigent.community.harness"]
rovo = "omnigent.community.harness.rovo.plugin:get_contribution"
```

At startup, Omnigent's plugin registry discovers all packages in the `omnigent.community.harness` entry point group and merges their contributions into the harness registry. This means:

- `rovo` and `rovo-cli` become valid harness names
- The Rovo executor and ACP client are loaded on demand
- Model overrides via `/model` work seamlessly

## Troubleshooting

Start with the symptom you see. Check the launcher from the same environment
that starts the harness. On the development branch, run
`python -m omnigent.community.harness.rovo.doctor` for offline checks.

| Symptom | What to check |
|---|---|
| Omnigent cannot find the harness | Follow [Verifying the installation](#verifying-the-installation). Confirm the Python environment for `omni` contains both packages. |
| Executable missing or conflicting paths | Run `rovo acp --help`. Select only one of `HARNESS_ROVO_PATH` and `HARNESS_ROVO_ACLI_PATH`. The executable must be available to the runner. |
| Sign-in fails | Run `rovo auth status`, then `rovo auth login` if needed. For the older launcher use `acli rovodev auth status` and `acli rovodev auth login`. |
| Startup times out | Check whether configured integrations are slow to start. Try a larger `HARNESS_ROVO_STARTUP_TIMEOUT` in seconds. This applies before a prompt starts. |
| Model selection fails | Remove the override and try Rovo's default. Check the configured model ID against the choices Rovo offers for your account. The development build also applies the startup deadline to model selection. |
| A prompt times out | Inspect files and tool results before retrying. Earlier operations may have completed. On the development branch, adjust `HARNESS_ROVO_TURN_TIMEOUT` for long prompts. |
| A follow-up lost context | A replaced session starts with no conversation memory. Repeat the necessary context and check [session recovery](#session-recovery) before resending work. |
| No context count appears | Version 0.2.1 does not expose this count. On the development branch, a count appears only when the peer supplies a valid update during that turn. Missing data does not mean zero. |

If you report a problem, include the installed versions, the failing step and
the relevant error after removing private paths, account details and credentials.
For build or release failures, see the [maintainer runbook](RELEASING.md#troubleshooting-local-validation).

## Development

```bash
# Clone the repo
git clone https://github.com/shbhmrzd/omnigent-rovo.git
cd omnigent-rovo

# Create a virtual environment
uv venv
source .venv/bin/activate

# Install in editable mode (with omnigent as a dependency)
uv pip install -e ".[dev]"

# Run the test suite
python -m pytest

# Run with verbose output
python -m pytest -v
```

### Test structure

| Path | Covers |
|---|---|
| `tests/test_plugin.py` | Plugin registration (`get_contribution`) |
| `tests/test_acp_client.py` | ACP client — command building, JSON-RPC dispatch, permission auto-allow |
| `tests/test_rovo_executor.py` | Executor — message parsing, update translation, session lifecycle, `run_turn` |
| `tests/test_rovo_harness.py` | Harness entry point — env var config, `create_app()` |
| `tests/test_negotiation.py` | Real ACP handshakes — version validation, capabilities, failure cleanup |
| `tests/test_harness_http.py` | Offline runner HTTP/SSE — streaming, cancellation, failure recovery, conversation isolation |
| `tests/test_transport.py` | Real subprocess pipes — warm sessions and large frames |
| `tests/test_live_rovo.py` | Opt-in authenticated Rovo — file edits, memory, HTTP streaming |

The suite imports the real Omnigent core and builds the real FastAPI application.
It includes subprocess transport tests for streaming, session reuse, and messages
over 64 KiB, plus failure, timeout, cancellation, and installation regressions.
The offline HTTP tests start Omnigent's production harness runner on a Unix
socket and replace only the Rovo executable with a deterministic ACP peer. They
require no credentials or model usage. CI runs them on minimum/current Omnigent
and repeats the full deterministic suite against the installed wheel from outside
the checkout. A weekly check and the manual **CI → Run workflow** action test
current Omnigent on Python 3.13 between releases. Run summaries record resolved
versions; PR and release validation retain the full minimum/current matrix.

The ACP client supports protocol version 1 and validates the initialization
response before opening a session. Incompatible versions or malformed capability
objects close the subprocess and surface an error. Negotiated capabilities are
retained for the connection lifetime, including unknown fields and `_meta`
extensions; omitted capabilities mean unsupported. This follows the public
[ACP v1 initialization contract](https://agentclientprotocol.com/protocol/v1/initialization).
Retaining a capability does not enable additional operations such as session resume.

Run the live release evaluations after authenticating Rovo:

```bash
ROVO_UPGRADE_MODE=off RUN_ROVO_LIVE_EVALS=1 python -m pytest tests/test_live_rovo.py -v
```

These opt-in tests consume model usage. They use temporary workspaces to verify
an actual file edit with independent Python assertions, multi-turn memory, and
the real Omnigent harness runner's HTTP streaming response. They do not judge
success from the model's own claim that it completed the task. The HTTP evaluation
uses Omnigent's session-events API.

## License

MIT
