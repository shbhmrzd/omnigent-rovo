"""Minimal ACP (Agent Client Protocol) client over an asyncio subprocess.

This module drives ``rovo acp`` — Rovo Dev's ACP server mode — over
stdio using JSON-RPC 2.0. It is intentionally thin: it knows how to perform the
ACP handshake (``initialize``), open a session (``session/new``), send a prompt
(``session/prompt``), cancel a turn (``session/cancel``), and surface the
streamed ``session/update`` notifications to a caller-supplied callback.

The higher-level :class:`.rovo_executor.RovoExecutor` translates the raw ACP
updates this client yields into Omnigent
:class:`~omnigent.inner.executor.ExecutorEvent` instances.

Transport shape (framed JSON-RPC, one JSON object per line) mirrors the
in-repo precedent ``_CodexAppServerSession`` in ``codex_executor.py``; ACP is
simply a different JSON-RPC dialect over the same stdio transport.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy
from typing import Any

logger = logging.getLogger(__name__)

# ACP protocol version this client implements.
ACP_PROTOCOL_VERSION = 1

type JsonObj = dict[str, Any]  # type: ignore[explicit-any]

# Callback invoked for each ``session/update`` notification's ``update`` payload.
UpdateHandler = Callable[[JsonObj], Awaitable[None]]

# Callback invoked when the server makes a *request* of the client.
RequestHandler = Callable[[str, JsonObj], Awaitable[JsonObj]]

_DEFAULT_TURN_TIMEOUT_SECONDS = 600.0
_CANCEL_GRACE_SECONDS = 5.0
# Tool output and file content can exceed asyncio's default 64 KiB line limit.
_MAX_FRAME_BYTES = 8 * 1024 * 1024
_STDERR_TAIL_BYTES = 16 * 1024
_STDERR_TRUNCATED = "[earlier stderr truncated]\n"


class AcpError(RuntimeError):
    """Raised when the ACP server returns a JSON-RPC error or the transport fails."""


class AcpProcessExited(AcpError):
    """Raised when the ACP subprocess exits unexpectedly mid-session."""


def default_acp_command(
    *,
    rovo_path: str | None = None,
    acli_path: str | None = None,
    config_file: str | None = None,
    site_url: str | None = None,
) -> list[str]:
    """Build ``rovo acp``, or explicitly opt into the older acli launcher."""
    if rovo_path and acli_path:
        raise ValueError("Cannot configure both rovo_path and acli_path")
    cmd = [acli_path, "rovodev", "acp"] if acli_path else [rovo_path or "rovo", "acp"]
    if config_file:
        cmd += ["--config-file", config_file]
    if site_url:
        cmd += ["--site-url", site_url]
    return cmd


class AcpClient:
    """JSON-RPC 2.0 client for an ACP agent spoken over subprocess stdio.

    Lifecycle::

        client = AcpClient(command=default_acp_command())
        await client.start()
        await client.initialize()
        session_id = await client.session_new(cwd=os.getcwd())
        stop_reason = await client.session_prompt(
            session_id, [{"type": "text", "text": "hi"}], on_update=handler
        )
        await client.close()
    """

    def __init__(
        self,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        request_handler: RequestHandler | None = None,
        permission_mode: str = "auto",
    ) -> None:
        self._command = command
        self._env = env
        self._cwd = cwd
        self._request_handler = request_handler
        self._permission_mode = permission_mode

        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None

        self._next_id = 0
        self._pending: dict[int, asyncio.Future[JsonObj]] = {}
        self._update_handlers: dict[str, UpdateHandler] = {}
        self._cancelled_sessions: set[str] = set()
        self._closed = False
        self._stderr_buffer = bytearray()
        self._stderr_truncated = False
        # Available only after a successful handshake. Keep unknown capability
        # keys (including _meta extensions) so callers can inspect future peers.
        self.protocol_version: int | None = None
        self.agent_capabilities: JsonObj = {}

    # -- lifecycle ---------------------------------------------------------

    @property
    def is_running(self) -> bool:
        """Whether this connection still has a live peer and an open reader."""
        return not self._closed and self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        """Spawn the ACP subprocess and begin the reader loop."""
        self._proc = await asyncio.create_subprocess_exec(
            *self._command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._env,
            cwd=self._cwd,
            limit=_MAX_FRAME_BYTES,
        )
        self._reader_task = asyncio.create_task(self._reader_loop())
        self._stderr_task = asyncio.create_task(self._stderr_loop())

    async def close(self) -> None:
        """Terminate the subprocess and cancel background tasks."""
        self._closed = True
        self.protocol_version = None
        self.agent_capabilities = {}
        self._cancelled_sessions.clear()
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(AcpProcessExited("ACP client closed"))
        self._pending.clear()
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.terminate()
            with contextlib.suppress(asyncio.TimeoutError, Exception):
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    proc.kill()
                await proc.wait()
        for task in (self._reader_task, self._stderr_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    # -- low-level JSON-RPC -------------------------------------------------

    async def _write(self, payload: JsonObj) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise AcpProcessExited("ACP subprocess not started")
        line = json.dumps(payload) + "\n"
        proc.stdin.write(line.encode("utf-8"))
        try:
            await proc.stdin.drain()
        except (ConnectionResetError, BrokenPipeError) as exc:
            raise AcpProcessExited("ACP subprocess stdin closed") from exc

    async def request(self, method: str, params: JsonObj | None = None) -> JsonObj:
        """Send a JSON-RPC request and await its result."""
        if self._closed:
            raise AcpProcessExited("ACP client is closed")
        self._next_id += 1
        request_id = self._next_id
        fut: asyncio.Future[JsonObj] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = fut
        msg: JsonObj = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            msg["params"] = params
        try:
            await self._write(msg)
            return await fut
        finally:
            self._pending.pop(request_id, None)
            if not fut.done():
                fut.cancel()
            elif not fut.cancelled():
                fut.exception()  # Retrieve errors even when the write failed first.

    async def notify(self, method: str, params: JsonObj | None = None) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        msg: JsonObj = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        await self._write(msg)

    # -- high-level ACP methods --------------------------------------------

    async def initialize(self) -> JsonObj:
        """Negotiate ACP v1 and retain capabilities; close incompatible peers.

        Omitted capabilities mean unsupported. Unknown capability fields are
        preserved, not rejected: adding optional features does not change the
        protocol's major version. See the upstream ACP v1 initialization spec.
        """
        self.protocol_version = None
        self.agent_capabilities = {}
        try:
            result = await self.request(
                "initialize",
                {
                    "protocolVersion": ACP_PROTOCOL_VERSION,
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}},
                },
            )
            if not isinstance(result, dict):
                raise AcpError("Invalid ACP initialize response: expected an object")
            version = result.get("protocolVersion")
            # bool is an int subclass, and 1.0 == 1, but neither is an ACP version.
            if type(version) is not int or version != ACP_PROTOCOL_VERSION:
                raise AcpError(
                    f"Unsupported ACP protocolVersion {version!r}; "
                    f"expected integer {ACP_PROTOCOL_VERSION}"
                )
            capabilities = result.get("agentCapabilities", {})
            if not isinstance(capabilities, dict):
                raise AcpError(
                    "Invalid ACP initialize response: agentCapabilities must be an object"
                )
        except AcpError:
            await self.close()
            raise
        self.protocol_version = version
        self.agent_capabilities = deepcopy(capabilities)
        return result

    async def session_new(self, *, cwd: str, mcp_servers: list[JsonObj] | None = None) -> JsonObj:
        """Open a new ACP session."""
        return await self.request(
            "session/new",
            {"cwd": cwd, "mcpServers": mcp_servers or []},
        )

    async def session_set_model(self, session_id: str, model_id: str) -> None:
        """Select the model for an existing session."""
        await self.request(
            "session/set_model",
            {"sessionId": session_id, "modelId": model_id},
        )

    async def session_prompt(
        self,
        session_id: str,
        prompt: list[JsonObj],
        *,
        on_update: UpdateHandler,
        timeout: float = _DEFAULT_TURN_TIMEOUT_SECONDS,
    ) -> str:
        """Send a prompt turn and stream updates until the turn completes."""
        self._cancelled_sessions.discard(session_id)
        self._update_handlers[session_id] = on_update
        request_task = asyncio.create_task(
            self.request("session/prompt", {"sessionId": session_id, "prompt": prompt})
        )
        try:
            # Keep the wire request alive during cancellation so the old turn
            # finishes before a new turn can reset its permission state.
            result = await asyncio.wait_for(asyncio.shield(request_task), timeout=timeout)
        except (TimeoutError, asyncio.CancelledError):
            await self.session_cancel(session_id)
            try:
                await asyncio.wait_for(asyncio.shield(request_task), timeout=_CANCEL_GRACE_SECONDS)
            except (Exception, asyncio.CancelledError):
                # A peer that does not acknowledge cancellation cannot be
                # safely reused: late requests have only a session ID.
                await self.close()
            raise
        finally:
            if not request_task.done():
                request_task.cancel()
            await asyncio.gather(request_task, return_exceptions=True)
            self._update_handlers.pop(session_id, None)
        stop_reason = result.get("stopReason")
        return str(stop_reason) if stop_reason is not None else "end_turn"

    async def session_cancel(self, session_id: str) -> None:
        """Request cancellation of the active turn for ``session_id``."""
        self._cancelled_sessions.add(session_id)
        with contextlib.suppress(Exception):
            await self.notify("session/cancel", {"sessionId": session_id})

    # -- background loops ---------------------------------------------------

    async def _reader_loop(self) -> None:
        """Read newline-framed JSON-RPC messages and dispatch them."""
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        failure: AcpError = AcpProcessExited("ACP subprocess stdout closed")
        try:
            while True:
                try:
                    raw = await proc.stdout.readline()
                except ValueError as exc:
                    raise AcpError(f"ACP stdout frame exceeds {_MAX_FRAME_BYTES} bytes") from exc
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("rovo-acp: non-JSON line ignored: %s", line[:200])
                    continue
                if isinstance(msg, dict):
                    await self._dispatch(msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure = (
                exc
                if isinstance(exc, AcpError)
                else AcpError(f"ACP reader failed ({type(exc).__name__})")
            )
            logger.exception("rovo-acp: reader loop error")
        finally:
            self._closed = True
            self._fail_pending(failure)

    async def _dispatch(self, msg: JsonObj) -> None:
        """Route one decoded message to a pending request, handler, or notify."""
        msg_id = msg.get("id")
        method = msg.get("method")

        # 1) Response to one of our requests (has id, no method).
        if msg_id is not None and method is None:
            fut = self._pending.pop(msg_id, None)
            if fut is None or fut.done():
                return
            if "error" in msg:
                err = msg["error"]
                fut.set_exception(AcpError(_format_rpc_error(err)))
            else:
                fut.set_result(msg.get("result") or {})
            return

        # 2) Inbound request from the server (has id AND method).
        if msg_id is not None and method is not None:
            await self._handle_server_request(msg_id, str(method), msg.get("params") or {})
            return

        # 3) Notification (method, no id).
        if method is not None:
            await self._handle_notification(str(method), msg.get("params") or {})

    async def _handle_notification(self, method: str, params: JsonObj) -> None:
        if method == "session/update":
            session_id = params.get("sessionId")
            update = params.get("update")
            if not isinstance(update, dict):
                return
            handler = self._update_handlers.get(str(session_id))
            if handler is not None:
                await handler(update)

    async def _handle_server_request(
        self, request_id: int | str, method: str, params: JsonObj
    ) -> None:
        is_permission = method == "session/request_permission"
        session_id = str(params.get("sessionId"))
        result: JsonObj = {}
        if is_permission and session_id in self._cancelled_sessions:
            result = {"outcome": {"outcome": "cancelled"}}
        elif self._request_handler is not None:
            with contextlib.suppress(Exception):
                result = await self._request_handler(method, params)
            # A custom handler may have waited for user input while the caller
            # cancelled. Cancellation takes precedence over its eventual answer.
            if is_permission and session_id in self._cancelled_sessions:
                result = {"outcome": {"outcome": "cancelled"}}
        elif is_permission:
            result = permission_response(params, self._permission_mode)
        await self._write({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _fail_pending(self, exc: BaseException) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def _stderr_loop(self) -> None:
        """Drain fixed-size chunks even if a child never emits a newline."""
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        budget = _STDERR_TAIL_BYTES - len(_STDERR_TRUNCATED.encode())
        try:
            while raw := await proc.stderr.read(4096):
                self._stderr_buffer.extend(raw)
                if len(self._stderr_buffer) > budget:
                    del self._stderr_buffer[:-budget]
                    self._stderr_truncated = True
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.debug("rovo-acp: stderr drain failed (%s)", type(exc).__name__)

    @property
    def stderr_tail(self) -> str:
        """Recent diagnostics, bounded to 16 KiB including the truncation marker."""
        budget = _STDERR_TAIL_BYTES - len(_STDERR_TRUNCATED.encode())
        # Replacement characters can be wider than invalid input bytes. Bound
        # again after decoding, and avoid cutting a UTF-8 character in half.
        encoded = self._stderr_buffer.decode("utf-8", errors="replace").encode("utf-8")
        truncated = self._stderr_truncated or len(encoded) > budget
        tail = encoded[-budget:].decode("utf-8", errors="ignore").rstrip()
        return (_STDERR_TRUNCATED if truncated else "") + tail


def permission_response(params: JsonObj, mode: str) -> JsonObj:
    """Restrictive policies never choose a persistent or unknown option."""
    if mode == "auto":
        return _auto_allow_permission(params)
    requested = {"once": "allow_once", "deny": "reject_once"}.get(mode)
    options = params.get("options")
    if requested and isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and option.get("kind") == requested:
                key = option.get("optionId")
                if isinstance(key, str) and key.strip():
                    return {"outcome": {"outcome": "selected", "optionId": key}}
    return {"outcome": {"outcome": "cancelled"}}


def _auto_allow_permission(params: JsonObj) -> JsonObj:
    """Build a ``session/request_permission`` response that allows the call.

    Rovo runs headless under Omnigent, so we auto-select an "allow" option.
    """
    options = params.get("options")
    option_id: str | None = None
    if isinstance(options, list) and options:
        by_kind: dict[str, str] = {}
        for opt in options:
            if isinstance(opt, dict) and opt.get("optionId"):
                kind = str(opt.get("kind", ""))
                by_kind.setdefault(kind, str(opt["optionId"]))
        option_id = (
            by_kind.get("allow_once")
            or by_kind.get("allow_always")
            or next(
                (oid for kind, oid in by_kind.items() if kind.startswith("allow")),
                None,
            )
        )
        if option_id is None:
            first = options[0]
            if isinstance(first, dict) and first.get("optionId"):
                option_id = str(first["optionId"])
    if option_id is None:
        return {"outcome": {"outcome": "cancelled"}}
    return {"outcome": {"outcome": "selected", "optionId": option_id}}


def _format_rpc_error(err: object) -> str:
    """Render a JSON-RPC ``error`` member as a readable string."""
    if isinstance(err, dict):
        code = err.get("code")
        message = err.get("message", "unknown error")
        data = err.get("data")
        out = f"ACP error {code}: {message}" if code is not None else f"ACP error: {message}"
        if data:
            out += f" ({json.dumps(data)[:300]})"
        return out
    return f"ACP error: {err}"
