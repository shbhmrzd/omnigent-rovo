# Changelog

## Unreleased

- Model selection now uses the startup deadline. Failed selections close the ACP
  connection, and replacement sessions refresh the available models and current
  model. [#12](https://github.com/shbhmrzd/omnigent-rovo/pull/12), [#13](https://github.com/shbhmrzd/omnigent-rovo/pull/13)
- Startup errors retain up to 16 KiB of recent stderr. Oversized ACP output
  frames report the 8 MiB limit. [#14](https://github.com/shbhmrzd/omnigent-rovo/pull/14)
- Interrupting a turn cancels late permission requests. A pending turn must
  finish or its connection must close before the session can be reused. [#17](https://github.com/shbhmrzd/omnigent-rovo/pull/17)
- Tool results retain content from partial updates and report completion once,
  including when the initial tool call already has a terminal status. [#18](https://github.com/shbhmrzd/omnigent-rovo/pull/18)
- A replacement session receives the current system instructions on its first
  turn. Earlier conversation history and tool operations are not replayed. [#19](https://github.com/shbhmrzd/omnigent-rovo/pull/19)
- Unsupported attachments now produce an explicit error before a prompt reaches
  Rovo. Text prompts and text blocks remain supported. [#20](https://github.com/shbhmrzd/omnigent-rovo/pull/20)

### For maintainers

- Scheduled and manual compatibility checks exercise current Omnigent, and CI
  runs the offline suite against installed wheels. [#15](https://github.com/shbhmrzd/omnigent-rovo/pull/15)
- The release runbook describes the CI gate, PyPI Trusted Publishing, artifact
  verification, and recovery from a failed upload. [#16](https://github.com/shbhmrzd/omnigent-rovo/pull/16)

## 0.2.1 — 2026-12-04

- Validate the negotiated ACP version before creating a session; reject malformed
  initialization responses and close failed connections.
- Retain agent capabilities for the connection lifetime, preserving unknown
  fields and treating omitted capabilities as unsupported.
- Exercise the real Omnigent HTTP/SSE runner offline, covering streaming, large
  frames, warm sessions, cancellation, startup failure, crash recovery, isolation,
  and subprocess cleanup. Repeat handshake and HTTP tests against installed wheels
  in the Python 3.12/3.13 and minimum/current Omnigent CI matrix.
- Require an unpredictable live response marker on its own line while allowing
  Rovo's system-prompt follow-up text; retain independent file-edit assertions.

## 0.2.0 — 2026-09-27

### Rovo ACP launcher migration

Omnigent now starts Rovo with `rovo acp` by default. This replaces
`acli rovodev acp`; `rovo legacy` is a separate terminal interface and is not
used by this plugin. The `rovo` / `rovo-cli` harness names remain the same.

**Upgrade:** install a Rovo CLI build with ACP support, run `rovo auth login`,
and upgrade the plugin:

```bash
pip install --upgrade omnigent-rovo
```

Rovo uses its own credentials and defaults to `~/.rovo/config.yml`. To retain
an older acli installation, set:

```bash
export HARNESS_ROVO_ACLI_PATH=acli
```

Use `HARNESS_ROVO_PATH` for a custom Rovo binary. Do not set both launcher paths.

### Reliability and resource cleanup

- Fix checkout imports and wheel packaging that could shadow or overwrite
  Omnigent's core packages.
- Clean up failed/cancelled startup and pending RPC requests, notify Rovo when
  prompts time out, and fail promptly when the transport closes.
- Preserve string JSON-RPC request IDs and support messages up to 8 MiB instead
  of failing at asyncio's default 64 KiB line limit.
- Reuse the ACP process across turns and remove the extra per-turn completion
  task.
- Bound startup to 120 seconds; configure slower integrations with
  `HARNESS_ROVO_STARTUP_TIMEOUT`.
- Default `ROVO_UPGRADE_MODE` to `off` for headless sessions so automatic CLI
  upgrades do not block startup. Upgrade Rovo separately.

### Validation and release checks

- Replace core stubs with actual Omnigent types and its FastAPI adapter.
- Add regression and real subprocess tests, plus opt-in live coding,
  session-memory, and HTTP streaming evaluations.
- Validate source archive contents and installed wheels; exclude unrelated
  checkout files from source distributions.
- Gate PyPI publication on CI, including Python 3.12/3.13 and minimum/current
  Omnigent compatibility.

Local validation passed 109 deterministic tests with Omnigent 0.4.0, 0.9.0,
and 0.15.0. Live coding/session-memory and HTTP evaluations passed on 0.15.0;
the full terminal startup also returned the expected response.
