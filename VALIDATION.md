# Local validation — 2026-09-27

## Result

The plugin works locally through `rovo acp`, including Omnigent's complete terminal
startup path. `rovo legacy` is the plain-text terminal interface and is not the
transport this ACP plugin should spawn.

This record describes pre-release local validation. Version 0.2.0 is now being
prepared with migration notes in CHANGELOG.md. Publication status is tracked by
the GitHub release and its publishing workflow, not this historical test record.

## Tests performed

All local runs used macOS arm64 and Python 3.12.13.

| Check | Result |
| --- | --- |
| Original suite, before edits | 92 passed; core was replaced with stubs |
| Final suite with real Omnigent 0.9.0, editable install | 109 passed, 2 live evals skipped |
| Final built wheel with Omnigent 0.4.0 | 109 passed, 2 live evals skipped |
| Final built wheel with Omnigent 0.15.0 | 109 passed, 2 live evals skipped |
| Wheel install, plugin discovery, HTTP health on 0.4.0 and 0.15.0 | Passed |
| Real Rovo coding and multi-turn memory eval on 0.15.0 | Passed |
| Real harness runner HTTP/SSE eval on 0.15.0 | Passed |
| Full `omni run --harness rovo` with normal Rovo settings and a fresh daemon | Returned `OMNIGENT_ROVO_OK`, exit 0 |
| Ruff lint, formatting, and `git diff --check` | Passed |
| Wheel and source-distribution builds | Passed |
| Archive contents allowlist | Passed after excluding unrelated draft/screenshots |

The live coding eval first proves that a seeded arithmetic defect fails Python
assertions, asks Rovo to edit the temporary file, then independently checks the
result. A second turn must reproduce an unpredictable marker and reuse the same
ACP process/session. The HTTP eval starts the actual Omnigent harness runner and
checks its streamed answer. Both passed together in 114.56 seconds on 0.15.0 with
the normal Rovo configuration. A later diagnostic-only change improves startup
timeout messages; deterministic tests and wheel checks were repeated afterward.

CI now tests minimum/current Omnigent on Python 3.12 and 3.13 and verifies a wheel
installation outside the checkout. The remote matrix has not been executed yet;
Python 3.13 is not covered by these local results.

## Failures reproduced before fixes

- Checkout imports shadowed Omnigent core; the stub suite concealed this.
- The default launch command still selected `acli rovodev acp`.
- Failed writes and cancelled requests retained pending RPC futures.
- String JSON-RPC request IDs raised `ValueError`.
- Failed/cancelled initialization left its subprocess unclosed.
- Requests after stdout EOF could wait forever.
- Prompt timeouts did not notify the server to cancel.
- A real subprocess emitting a 100,000-character frame exceeded asyncio's 64 KiB
  default and broke the transport.
- Automatic Rovo updates could consume the startup deadline.
- The source archive included unrelated checkout screenshots and a draft document.

Regression tests were added and observed failing before the corresponding fixes.
Existing successful behavior also has explicit coverage for iterator cleanup and
warm process reuse. Tests now use the actual Omnigent core types and app adapter.

## Implemented changes

- Default to `rovo acp`; support an explicit `HARNESS_ROVO_PATH` and retain the
  older command through `HARNESS_ROVO_ACLI_PATH`.
- Stop shipping parent-package initializers that shadow/overwrite Omnigent core.
- Bound startup (120 seconds, configurable), clean up failed startup, release RPC
  futures, preserve string IDs, cancel timed-out prompts, and fail promptly after
  transport EOF.
- Accept frames up to 8 MiB. Replace the per-turn finisher task with a completion
  callback and always retrieve the prompt task's result/exception.
- Default headless Rovo wrapper upgrades to `off`; update setup/auth metadata and
  migration instructions.
- Restrict source distributions to intentional package files, tests, scripts, and
  release documentation; check archive contents in CI.
- Require CI to succeed before the existing publish workflow uploads a release.

## Environment observations and release decision

The installed Rovo wrapper auto-updated from 202609.23.1 to 202609.24.2 during the
first complete terminal test. Subsequent headless launches default updates off.
The new build and configured MCP integrations sometimes exceeded the initial
60-second startup deadline. A configurable 120-second deadline passed the normal
configuration's live evals and the final full terminal check.

A separate temporary configuration without external MCP servers was used to
isolate startup delays. It also passed the terminal test. The user's normal Rovo
configuration was not edited. Initial sandbox-only attempts also encountered a
SOCKS dependency error in the bundled Rovo executable; authenticated live tests
were run outside that sandbox.

Recommend a 0.2.0 release after review and remote CI because the default launcher
and authentication/configuration path change. Users retaining acli should set
`HARNESS_ROVO_ACLI_PATH=acli`. See RELEASING.md for the release gate. These are
integration/correctness evaluations, not broad model-quality or performance
benchmarks; no throughput or latency improvement is claimed.

## Versioned 0.2.0 artifact check

The exact 0.2.0 wheel passed installed-plugin discovery/health and the live HTTP
streaming evaluation on Omnigent 0.15.0. The first coding evaluation hit its
120-second test deadline before editing the fixture. One unchanged retry passed
in 43.34 seconds, including independent correctness assertions and session memory.
No implementation or test timeout was changed to obtain that result. Live Rovo
service latency can vary; deterministic coverage and remote CI remain separate
release gates.

## Compatibility recheck — 2026-11-23

The published `omnigent-rovo==0.2.0` wheel still works with Omnigent 0.23.0
and Rovo CLI 202611.19.1. Its Python source matches the checkout. These checks
used macOS arm64 and Python 3.12.13 in a separate temporary environment.

| Check | Result |
| --- | --- |
| Deterministic suite with the existing Omnigent 0.9.0 environment | 109 passed, 2 live evals skipped |
| Deterministic suite with Omnigent 0.23.0 | 109 passed, 2 live evals skipped |
| Published wheel installation, plugin discovery, and HTTP health | Passed |
| Live coding, independent correctness assertions, session memory/process reuse | Passed |
| Live Omnigent harness HTTP/SSE response and completion | Passed |
| Full `omni run --harness rovo --server local -p ...` | Returned the requested random marker, exit 0 |
| Ruff lint, formatting, and whitespace checks | Passed |

The initial live run failed both exact-response assertions: Rovo returned the
correct marker followed by a question such as "What would you like to do next?"
The coding fixture was correctly edited and the HTTP stream completed without
an error. Rovo's current system instructions request a follow-up question, so
these failures reflected response style rather than a broken transport.

The live checks now require the exact marker on its own line while allowing
surrounding text. The HTTP marker is also randomized per run. Independent file
assertions, process/session reuse, completion, and error checks are unchanged.
Both revised live evaluations passed together in 76.77 seconds. The terminal
check used isolated Omnigent data/config directories and its test daemon/server
were stopped afterward. Rovo's normal configuration was used without edits.

No runtime change or package version bump is needed based on these checks.
Only the live evaluation assertions and this record changed. The machine's
normal `omni` installation was separately found to contain Omnigent 0.15.0 and
plugin 0.1.0, still selecting `acli rovodev acp`; it was not upgraded as part of
this check. Upgrade that local installation to use the already published 0.2.0
launcher migration. The repo's release branch is already pushed and its code
matches remote main; publication and CI for v0.2.0 succeeded.

### Local installation upgrade

After the compatibility check, the normal `uv tool` installation was upgraded
to Omnigent 0.23.0 and plugin 0.2.0 on Python 3.13.18. Plugin discovery, HTTP
health, and the default `rovo acp` command were verified from outside the
checkout. The upgraded `~/.local/bin/omni` also completed a live terminal prompt
and returned its random response marker with exit 0. This verification used
isolated data/config directories; its test daemon and server were stopped.

## ACP negotiation and HTTP coverage — 2026-12-04

This unreleased change validates the ACP v1 handshake before `session/new` and
retains agent capabilities until the connection closes. It preserves unknown
capability fields; it does not enable session resume or claim full schema
validation. The public ACP v1 initialization contract is linked in README.md.

The new handshake regressions were observed failing against the old client:
unsupported protocol versions were accepted and no negotiated capability state
was retained. The fixed client rejects missing, unsupported, or incorrectly typed
versions and non-object capabilities, closes the subprocess, and never sends
`session/new` after an incompatible handshake. Tests also cover absent capabilities,
unknown extensions, independent capability snapshots, and clearing state on close.

Actual local runs used macOS arm64. The minimum-version environment used Python
3.12.13 with Omnigent 0.4.0; the current-version environment used Python 3.13.18
with Omnigent 0.24.0. The live runs used Rovo CLI 202612.1.1.

| Check | Result |
| --- | --- |
| Full deterministic suite, minimum Omnigent | 133 passed, 2 opt-in live tests skipped |
| Full deterministic suite, current Omnigent | 133 passed, 2 opt-in live tests skipped |
| Built wheel, minimum Omnigent, outside checkout | 24 handshake/HTTP tests passed; discovery and health passed |
| Built wheel, current Omnigent, outside checkout | 24 handshake/HTTP tests passed; discovery and health passed |
| Installed wheel, real coding/edit correctness and session memory | Passed |
| Installed wheel, real harness HTTP/SSE streaming | Passed |
| Installed wheel, full `omni run --harness rovo --server local -p ...` | Random response marker verified, exit 0 |
| Isolated terminal runtime cleanup | `omni stop` exited 0 |
| Wheel and source archive build/content checks | Passed |
| Ruff 0.17.6 lint/format and whitespace checks | Passed |

The seven offline HTTP cases run Omnigent's actual runner, adapter, executor, and
Unix-socket transport with a deterministic ACP executable. They verify warm-session
memory, 100,000-character frames, a delta arriving before completion, interruption
reaching ACP, cancellation rather than successful completion, protocol/startup
failure, crash/RPC-error recovery on the next turn without replay, concurrent
conversation isolation, and child-process cleanup. CI repeats the 17 handshake
and seven HTTP cases against the installed wheel outside the checkout on all four
Python 3.12/3.13 and minimum/current Omnigent combinations.

The initial restricted HTTP attempt could not bind local Unix sockets. Real socket
checks were rerun with local server access. Initial live execution also lacked the
installed Rovo directory on PATH and failed before launching Rovo. With PATH fixed,
both unchanged live tests passed in 63.11 seconds. The terminal check used temporary
work/data/config directories and stopped its isolated runtime afterward. The user's
normal Rovo configuration was used without edits. The installed wheel's runtime
source was checked to match the checkout.

These results establish integration behavior, not a model-quality or performance
benchmark. No package version was bumped and no release was published. Remote CI
results are recorded on the pull request separately from these local runs.

### Versioned 0.2.1 release artifact — 2026-12-04

After PR #5 merged and its main-branch CI passed, the package version was bumped
to 0.2.1 and the changelog was dated. Runtime code is unchanged from the validated
implementation above. The new wheel and source archive passed content checks.

The complete deterministic suite was copied outside the checkout and run against
the installed 0.2.1 wheel: 133 passed and 2 opt-in live tests skipped on each of
Omnigent 0.4.0 / Python 3.12.13 and Omnigent 0.24.0 / Python 3.13.18. Plugin
discovery and HTTP health passed on both. Both authenticated Rovo evaluations
passed again on the versioned wheel in 64.02 seconds. The full terminal check
returned its random marker with exit 0, and its isolated daemon/server stopped
successfully. Ruff lint/format and whitespace checks passed.

The locally tested wheel's SHA-256 is
`dbed1b4742e32219e6867e1e29b91d159b4afc1f786f9852b2ed9244371aa5a7`.
Publication is performed by the GitHub release workflow after its own CI gate.
