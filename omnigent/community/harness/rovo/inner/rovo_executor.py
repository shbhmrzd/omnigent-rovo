"""RovoExecutor: run agents through Rovo Dev's ACP server (``rovo acp``).

This is the per-harness "translator" in Omnigent's harness architecture. The
shared :class:`~omnigent.runtime.harnesses._executor_adapter.ExecutorAdapter`
drives any :class:`~omnigent.inner.executor.Executor`; this subclass implements
``run_turn`` by spawning a Rovo Dev ACP session (via
:class:`.rovo_acp.AcpClient`) and translating the streamed ACP
``session/update`` notifications into Omnigent
:class:`~omnigent.inner.executor.ExecutorEvent` instances.

Event mapping (confirmed against ``rovo acp`` over stdio):

==============================  ===============================================
ACP ``update.sessionUpdate``    Omnigent event
==============================  ===============================================
``agent_message_chunk``         :class:`TextChunk`
``agent_thought_chunk``         :class:`ReasoningChunk`
``tool_call``                   :class:`ToolCallRequest`
``tool_call_update`` (done)     :class:`ToolCallComplete`
(prompt result) ``stopReason``  :class:`TurnComplete`
==============================  ===============================================

Rovo Dev runs its own agent loop and executes its own tools, so
:meth:`handles_tools_internally` returns ``True`` — the Session must not
re-execute tools; the tool events emitted here are informational.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
from collections.abc import AsyncIterator, Callable

from omnigent.inner import executor as core
from omnigent.inner.executor import (
    EnqueuedContent,
    Executor,
    ExecutorConfig,
    ExecutorError,
    ExecutorEvent,
    Message,
    ReasoningChunk,
    TextChunk,
    ToolCallComplete,
    ToolCallRequest,
    ToolCallStatus,
    ToolSpec,
    TurnCancelled,
    TurnComplete,
)

from .rovo_acp import AcpClient, AcpError, JsonObj, default_acp_command

logger = logging.getLogger(__name__)

# Rovo Dev exposes models by human-readable display name (e.g.
# "Claude Sonnet 4.6"). When no model is pinned we let Rovo pick its own
# default by not passing a model at session/new.
_DEFAULT_TURN_TIMEOUT_SECONDS = 600.0


def _session_key(messages: list[Message]) -> str:
    """Derive a stable session key from the conversation's first message.

    Mirrors the codex executor's approach: the first message carries a stable
    ``session_id`` for the conversation when the runner provides one; otherwise
    we fall back to a constant so a single-session client still reuses one ACP
    subprocess across turns.
    """
    for msg in messages:
        sid = msg.get("session_id")
        if sid:
            return str(sid)
    return "default"


def _latest_user_text(messages: list[Message]) -> str:
    """Extract the latest user message as plain text for an ACP prompt."""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            content = msg.get("content")
            if content is None:
                return ""
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = []
                for block in content:
                    if isinstance(block, str):
                        parts.append(block)
                    elif (
                        isinstance(block, dict)
                        and block.get("type") in {"text", "input_text", "output_text"}
                        and isinstance(block.get("text"), str)
                    ):
                        parts.append(block["text"])
                    else:
                        raise ValueError(
                            "Rovo currently accepts text only. Remove image, file, or audio "
                            "attachments and send their relevant contents as text."
                        )
                return "\n".join(parts)
            raise ValueError("Rovo requires plain text or a list of text content blocks.")
    return ""


def _to_acp_prompt(text: str) -> list[JsonObj]:
    """Wrap plain text into ACP prompt content blocks."""
    return [{"type": "text", "text": text}]


def _content_text(content: object) -> str:
    """Pull the ``text`` out of an ACP content block (or stringify it)."""
    if isinstance(content, dict):
        if content.get("type") == "text":
            return str(content.get("text", ""))
        return str(content.get("text", "")) or ""
    if isinstance(content, str):
        return content
    return ""


class _RovoSession:
    """Holds the live ACP client + session id for one Omnigent conversation."""

    def __init__(self) -> None:
        self.client: AcpClient | None = None
        self.session_id: str | None = None
        self.available_models: list[str] = []
        self.model_options: list[dict[str, object]] = []
        self.current_model_id: str | None = None
        self.cwd: str | None = None
        self.stderr_tail = ""
        self.instructions_sent = False
        self._lock = asyncio.Lock()
        self.idle_timer: asyncio.TimerHandle | None = None
        self.active_turns = 0

    def cancel_expiry(self) -> None:
        if self.idle_timer is not None:
            self.idle_timer.cancel()
            self.idle_timer = None

    async def ensure(
        self,
        *,
        command: Callable[[], list[str]],
        env: dict[str, str] | None,
        cwd: str,
        permission_mode: str = "auto",
        startup_timeout: float = 120.0,
    ) -> None:
        """Start the ACP client and open a session if not already done."""
        async with self._lock:
            if self.client is not None:
                if self.session_id is not None and self.client.is_running:
                    return
                await self.client.close()
                self.client = None
                self.session_id = None
            child_env = dict(os.environ if env is None else env)
            # An automatic upgrade can stall the headless ACP handshake.
            child_env.setdefault("ROVO_UPGRADE_MODE", "off")
            client = AcpClient(
                command=command(), env=child_env, cwd=cwd, permission_mode=permission_mode
            )
            try:
                async with asyncio.timeout(startup_timeout):
                    await client.start()
                    await client.initialize()
                    result = await client.session_new(cwd=cwd)
                session_id = result.get("sessionId")
                if not session_id:
                    raise AcpError("session/new did not return a sessionId")
            except BaseException as exc:
                await client.close()
                self.stderr_tail = client.stderr_tail
                if isinstance(exc, TimeoutError):
                    raise TimeoutError(
                        f"Rovo ACP startup exceeded {startup_timeout:g}s. Check Rovo's MCP "
                        "server configuration or increase HARNESS_ROVO_STARTUP_TIMEOUT."
                    ) from exc
                raise
            self.client = client
            self.session_id = str(session_id)
            self.cwd = cwd
            self.instructions_sent = False
            self.stderr_tail = ""
            self.available_models = []
            self.model_options = []
            self.current_model_id = None
            models_obj = result.get("models")
            if isinstance(models_obj, dict):
                current = models_obj.get("currentModelId")
                self.current_model_id = current if isinstance(current, str) else None
                available = models_obj.get("availableModels")
                if isinstance(available, list):
                    labels: dict[str, str] = {}
                    for item in available:
                        if not isinstance(item, dict):
                            continue
                        key, name = item.get("modelId"), item.get("name")
                        if isinstance(key, str) and key.strip():
                            labels.setdefault(
                                key, name if isinstance(name, str) and name.strip() else key
                            )
                    self.available_models = list(labels)
                    self.model_options = [
                        {"id": key, "displayName": name, "isDefault": key == current}
                        for key, name in labels.items()
                    ]

    async def set_model(self, model_id: str, *, timeout: float = 120.0) -> None:
        """Select ``model_id`` for this session (no-op if already current)."""
        async with self._lock:
            if self.client is None or self.session_id is None:
                return
            if model_id == self.current_model_id:
                return
            try:
                async with asyncio.timeout(timeout):
                    await self.client.session_set_model(self.session_id, model_id)
            except BaseException as exc:
                # Already holding the session lock: do not call self.close().
                await self.client.close()
                self.stderr_tail = self.client.stderr_tail
                self.client = None
                self.session_id = None
                if isinstance(exc, TimeoutError):
                    raise TimeoutError(
                        f"Rovo ACP model selection exceeded {timeout:g}s. "
                        "Check the requested model or increase HARNESS_ROVO_STARTUP_TIMEOUT."
                    ) from exc
                raise
            self.current_model_id = model_id

    async def close(self) -> None:
        async with self._lock:
            if self.client is not None:
                await self.client.close()
            self.client = None
            self.session_id = None
            self.instructions_sent = False
            self.model_options = []
            self.available_models = []
            self.current_model_id = None
            self.cwd = None


class RovoExecutor(Executor):
    """Drive Rovo Dev via its ACP server (``rovo acp``).

    One ACP subprocess/session is kept warm per Omnigent conversation and
    reused across turns. Rovo runs its own agent loop and tools, so this
    executor reports :meth:`handles_tools_internally` ``True``.
    """

    def __init__(
        self,
        *,
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str = "auto",
        rovo_path: str | None = None,
        acli_path: str | None = None,
        config_file: str | None = None,
        site_url: str | None = None,
        env: dict[str, str] | None = None,
        turn_timeout: float = _DEFAULT_TURN_TIMEOUT_SECONDS,
        idle_timeout: float | None = None,
        startup_timeout: float = 120.0,
    ) -> None:
        self._cwd = cwd
        if permission_mode not in ("auto", "once", "deny"):
            raise ValueError("HARNESS_ROVO_PERMISSION_MODE must be auto, once or deny")
        self._permission_mode = permission_mode
        self._model_override = model
        self._rovo_path = rovo_path
        self._acli_path = acli_path
        self._config_file = config_file
        self._site_url = site_url
        self._env = env
        if not math.isfinite(turn_timeout) or turn_timeout <= 0:
            raise ValueError("turn_timeout must be a finite positive number of seconds")
        self._turn_timeout = turn_timeout
        if not math.isfinite(startup_timeout) or startup_timeout <= 0:
            raise ValueError("startup_timeout must be finite and positive")
        self._startup_timeout = startup_timeout
        if idle_timeout is not None and (not math.isfinite(idle_timeout) or idle_timeout <= 0):
            raise ValueError("idle_timeout must be finite and positive")
        self._idle_timeout = idle_timeout
        self._closing: set[asyncio.Task[None]] = set()
        self._sessions: dict[str, _RovoSession] = {}

    # -- capability flags ---------------------------------------------------

    def supports_streaming(self) -> bool:
        return True

    def supports_tool_calling(self) -> bool:
        return True

    def handles_tools_internally(self) -> bool:
        return True

    def supports_live_message_queue(self) -> bool:
        return False

    # -- lifecycle ----------------------------------------------------------

    async def interrupt_session(self, session_key: str) -> bool:
        state = self._sessions.get(session_key)
        if state is None or state.client is None or state.session_id is None:
            return False
        await state.client.session_cancel(state.session_id)
        return True

    async def enqueue_session_message(
        self,
        session_key: str,  # noqa: ARG002
        content: EnqueuedContent,  # noqa: ARG002
    ) -> bool:
        return False

    async def close_session(self, session_key: str) -> None:
        state = self._sessions.pop(session_key, None)
        if state is not None:
            state.cancel_expiry()
            await state.close()

    def _expire(self, key: str, state: _RovoSession) -> None:
        if self._sessions.get(key) is not state or state.active_turns:
            return
        # Detach before awaiting shutdown. A new prompt can now start a fresh peer.
        del self._sessions[key]
        state.idle_timer = None
        task = asyncio.create_task(state.close())
        self._closing.add(task)
        task.add_done_callback(self._closed_idle)

    def _closed_idle(self, task: asyncio.Task[None]) -> None:
        self._closing.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.warning("rovo: idle session shutdown failed", exc_info=task.exception())

    async def close(self) -> None:
        for key in list(self._sessions):
            await self.close_session(key)
        if self._closing:
            await asyncio.gather(*self._closing, return_exceptions=True)

    # -- core turn ----------------------------------------------------------

    def _command(self) -> list[str]:
        return default_acp_command(
            rovo_path=self._rovo_path,
            acli_path=self._acli_path,
            config_file=self._config_file,
            site_url=self._site_url,
        )

    async def run_turn(
        self,
        messages: list[Message],
        tools: list[ToolSpec],  # noqa: ARG002
        system_prompt: str,
        config: ExecutorConfig | None = None,
    ) -> AsyncIterator[ExecutorEvent]:
        try:
            prompt_text = _latest_user_text(messages)
        except ValueError as exc:
            yield ExecutorError(message=str(exc), retryable=False)
            return
        cfg = config or ExecutorConfig()
        session_key = _session_key(messages)
        state = self._sessions.get(session_key)
        if state is None:
            state = self._sessions[session_key] = _RovoSession()
        state.cancel_expiry()
        state.active_turns += 1
        try:
            async with contextlib.aclosing(
                self._run_prompt(state, prompt_text, cfg, system_prompt)
            ) as stream:
                async for event in stream:
                    yield event
        finally:
            state.active_turns -= 1
            if (
                self._idle_timeout is not None
                and not state.active_turns
                and self._sessions.get(session_key) is state
            ):
                state.idle_timer = asyncio.get_running_loop().call_later(
                    self._idle_timeout, self._expire, session_key, state
                )

    async def _run_prompt(
        self, state: _RovoSession, prompt_text: str, cfg: ExecutorConfig, system_prompt: str
    ) -> AsyncIterator[ExecutorEvent]:
        effective_cwd = os.path.abspath(self._cwd) if self._cwd else os.getcwd()
        model = cfg.model or self._model_override

        try:
            await state.ensure(
                command=self._command,
                env=self._env,
                cwd=effective_cwd,
                permission_mode=self._permission_mode,
                startup_timeout=self._startup_timeout,
            )
            if model:
                await state.set_model(model, timeout=self._startup_timeout)
        except Exception as exc:  # noqa: BLE001
            yield ExecutorError(
                message=_boot_error_message(exc, state),
                retryable=False,
            )
            return

        assert state.client is not None and state.session_id is not None

        # Older Omnigent releases have no model picker event. Report once per connection.
        report = getattr(core, "ModelOptionsReported", None)
        if state.model_options and report is not None:
            options, state.model_options = state.model_options, []
            yield report(models=options)

        if system_prompt and not state.instructions_sent:
            prompt_text = f"{system_prompt}\n\n{prompt_text}"
            state.instructions_sent = True

        queue: asyncio.Queue[ExecutorEvent | None] = asyncio.Queue()
        tool_calls: dict[str, JsonObj] = {}

        context_tokens: int | None = None

        async def on_update(update: JsonObj) -> None:
            nonlocal context_tokens
            if update.get("sessionUpdate") == "usage_update":
                # ACP reports a snapshot, so a later value may decrease after compaction.
                used, size = update.get("used"), update.get("size")
                if all(type(n) is int and 0 <= n < 2**64 for n in (used, size)):
                    context_tokens = used
                return
            for event in _translate_update(update, tool_calls):
                await queue.put(event)

        prompt_task = asyncio.create_task(
            state.client.session_prompt(
                state.session_id,
                _to_acp_prompt(prompt_text),
                on_update=on_update,
                timeout=self._turn_timeout,
            )
        )

        prompt_task.add_done_callback(lambda _: queue.put_nowait(None))

        final_text_parts: list[str] = []
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                if isinstance(event, TextChunk):
                    final_text_parts.append(event.text)
                yield event
            stop_reason = await prompt_task
            if stop_reason == "cancelled":
                yield TurnCancelled()
                return
            yield TurnComplete(
                response="".join(final_text_parts) or None,
                usage={"context_tokens": context_tokens} if context_tokens is not None else None,
            )
            logger.debug("rovo: turn complete stop_reason=%s", stop_reason)
        except Exception as exc:  # noqa: BLE001
            await state.close()
            if isinstance(exc, TimeoutError):
                detail = (
                    f"Rovo ACP prompt exceeded {self._turn_timeout:g}s. "
                    "Increase HARNESS_ROVO_TURN_TIMEOUT for longer prompts."
                )
            else:
                detail = str(exc) or type(exc).__name__
            yield ExecutorError(message=f"Rovo executor error: {detail}")
        finally:
            if not prompt_task.done():
                prompt_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await prompt_task


def _is_first_turn(messages: list[Message]) -> bool:
    """True when this is the conversation's first user turn."""
    return sum(1 for m in messages if m.get("role") == "user") <= 1


def _boot_error_message(exc: Exception, state: _RovoSession) -> str:
    tail = state.stderr_tail
    if state.client is not None:
        tail = state.client.stderr_tail
    base = (
        "Failed to start Rovo Dev ACP session. Ensure `rovo` is installed and "
        "you are logged in (`rovo auth login`). For HARNESS_ROVO_ACLI_PATH, "
        "use `acli rovodev auth login`."
    )
    detail = f"{type(exc).__name__}: {exc}"
    return f"{base}\n{detail}" + (f"\n{tail}" if tail else "")


def _translate_update(update: JsonObj, tool_calls: dict[str, JsonObj]) -> list[ExecutorEvent]:
    """Translate one ACP ``update`` payload into zero or more ExecutorEvents."""
    kind = update.get("sessionUpdate")
    events: list[ExecutorEvent] = []

    if kind == "agent_message_chunk":
        text = _content_text(update.get("content"))
        if text:
            events.append(TextChunk(text=text))
    elif kind == "agent_thought_chunk":
        text = _content_text(update.get("content"))
        if text:
            events.append(ReasoningChunk(delta=text, event_type="reasoning_text"))
    elif kind in {"tool_call", "tool_call_update"}:
        call_id = str(update.get("toolCallId", ""))
        state = tool_calls.setdefault(call_id, {})
        if state.get("_completed"):
            return []
        # ACP updates are patches: omitted/null fields retain earlier values.
        # Only protocol fields may update state; private bookkeeping is local.
        for field in ("title", "kind", "rawInput", "rawOutput", "content", "status"):
            if update.get(field) is not None:
                state[field] = update[field]
        name = str(state.get("title") or state.get("kind") or "tool")
        metadata = {"call_id": call_id} if call_id else {}
        if kind == "tool_call" and not state.get("_announced"):
            events.append(
                ToolCallRequest(name=name, args=state.get("rawInput") or {}, metadata=metadata)
            )
            state["_announced"] = True
        status = state.get("status")
        if status in {"completed", "failed"}:
            result = state.get("rawOutput")
            if result is None:
                content = state.get("content")
                if isinstance(content, list):
                    text = [
                        _content_text(item.get("content"))
                        for item in content
                        if isinstance(item, dict) and item.get("type") == "content"
                    ]
                    result = "\n".join(part for part in text if part) or None
            events.append(
                ToolCallComplete(
                    name=name,
                    status=ToolCallStatus.SUCCESS
                    if status == "completed"
                    else ToolCallStatus.ERROR,
                    result=result,
                    metadata=metadata,
                )
            )
            # Keep only the dedupe marker once the payload has been emitted.
            state.clear()
            state["_completed"] = True
    return events
