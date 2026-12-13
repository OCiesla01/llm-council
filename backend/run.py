"""One council run: the 3-stage pipeline as a single task, its events and partial state."""

import asyncio
import json
import random
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import anyio
from fastapi.responses import StreamingResponse

from . import council, direct_models, pricing, settings, storage
from .providers import call_target

# Runs that have started and not yet closed, by conversation id (strong refs,
# so a run is never garbage collected while its tasks are alive)
ACTIVE_RUNS: Dict[str, "CouncilRun"] = {}

CANCELLED = "Cancelled"

# How long the response waits for a stopped run to save its result
CLOSE_TIMEOUT = 10.0

# How long saving the result waits for the model catalog (cost estimates)
CATALOG_WAIT = 3.0


class CouncilRun:
    """
    The whole pipeline of one question runs in ONE asyncio task.

    The task is created with asyncio.create_task, outside the response's
    anyio cancel scope, so a client disconnect never cancels it half-way:
    stop() cancels it explicitly and the task's finalizer saves exactly one
    assistant message (complete, cancelled or error).

    Events go to `events` (unbounded queue, None = end of stream) and are
    folded into the partial state, so a cancelled run can save the text
    that already arrived.

    The key mode and the answer length are read once at creation; every
    call in the run uses them. Personas come with the members (snapshot
    from main.resolve_council), so persona edits mid-run do not apply.
    """

    def __init__(
        self,
        conversation_id: str,
        user_query: str,
        members: List[Dict[str, Any]],
        chairman: Dict[str, Any],
        *,
        history: Optional[List[Dict[str, str]]] = None,
        generate_title: bool = False,
        rng: Optional[random.Random] = None,
        key_mode: Optional[str] = None,
        answer_length: Optional[str] = None,
        question_id: Optional[str] = None
    ):
        self.conversation_id = conversation_id
        self.user_query = user_query
        # Id of the stored user message; the answer is saved right after it
        self.question_id = question_id
        self.members = members
        self.chairman = chairman
        self.council = {"members": members, "chairman": chairman}
        self.history = list(history or [])
        self.generate_title = generate_title
        self.rng = rng if rng is not None else random.Random()
        # Snapshot: switching the key mode mid-run never mixes modes in one run
        self.key_mode = key_mode if key_mode is not None else settings.get_key_mode()
        # Snapshot too: a mid-run change applies from the next question
        self.answer_length = answer_length if answer_length is not None else settings.get_answer_length()

        self.events: asyncio.Queue = asyncio.Queue()
        # new -> running -> finalizing -> closed
        self.phase = "new"
        self.status: Optional[str] = None
        self.error: Optional[str] = None

        self._task: Optional[asyncio.Task] = None
        self._title_task: Optional[asyncio.Task] = None
        self._catalog_task: Optional[asyncio.Task] = None
        self._entered = False
        self._stop_requested = False
        self._closed = asyncio.Event()

        # Partial state
        self._reached_stage = 0
        self._streams: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.stage1: Optional[List[Dict[str, Any]]] = None
        self.rankers: Optional[List[Dict[str, Any]]] = None
        self.stage2: Optional[List[Dict[str, Any]]] = None
        self.stage2_skipped = False
        self.label_to_member: Dict[str, str] = {}
        self.aggregate_rankings: List[Dict[str, Any]] = []
        self.stage3: Optional[Dict[str, Any]] = None
        self._chairman_called = False
        self._title_usage: Optional[Dict[str, Any]] = None
        self.saved_message: Optional[Dict[str, Any]] = None

    # --- control ---

    def start(self):
        """Start the pipeline task (once)."""
        if self.phase != "new":
            return
        self.phase = "running"
        ACTIVE_RUNS[self.conversation_id] = self
        self._task = asyncio.create_task(self._main())
        self._task.add_done_callback(_retrieve_exception)

    def stop(self):
        """Cancel the run; a no-op unless it is still running. Idempotent."""
        if self.phase != "running" or self._stop_requested:
            return
        self._stop_requested = True
        if self._entered and self._task is not None:
            self._task.cancel()
        # Not entered yet: _main sees _stop_requested and finishes as cancelled

    async def wait_closed(self):
        """Wait until the result is saved and the event stream has ended."""
        if self._task is None:
            return
        await self._closed.wait()

    # --- events ---

    def _emit(self, event: Dict[str, Any]):
        """Single sink: queue the event for the client and fold it into the partial state."""
        self.events.put_nowait(event)
        kind = event["type"]
        if kind in ("member_delta", "member_complete", "member_error"):
            stream = self._streams.setdefault(
                (event["stage"], event["member_id"]),
                {"parts": [], "done": False, "error": None, "usage": None},
            )
            if kind == "member_delta":
                stream["parts"].append(event["text"])
            elif kind == "member_complete":
                stream["done"] = True
                stream["usage"] = event.get("usage")
            else:
                stream["done"] = True
                stream["error"] = event["message"]
                stream["usage"] = event.get("usage")

    # --- task ---

    async def _main(self):
        self._entered = True
        status = "error"
        try:
            if self._stop_requested:
                raise asyncio.CancelledError()
            self._start_catalog_prefetch()
            await self._pipeline()
            status = "complete"
        except asyncio.CancelledError:
            status = "cancelled"
            task = asyncio.current_task()
            if task is not None and hasattr(task, "uncancel"):
                task.uncancel()
        except Exception as e:
            # Type name only: messages may hold request details
            print(f"Error in council run: {type(e).__name__}")
            self.error = f"Internal error: {type(e).__name__}"
        finally:
            # Set before any await, so stop() is a no-op from here on
            self.phase = "finalizing"
            self.status = status
            try:
                await self._finalize()
            except Exception as e:
                # Never let the task end with an exception nobody retrieves
                print(f"Error finalizing council run: {type(e).__name__}")
            finally:
                self.events.put_nowait(None)
                self.phase = "closed"
                if ACTIVE_RUNS.get(self.conversation_id) is self:
                    del ACTIVE_RUNS[self.conversation_id]
                self._closed.set()

    async def _pipeline(self):
        query = self.user_query
        members = self.members
        emit = self._emit

        emit({"type": "stage1_start", "metadata": {"council": self.council}})
        if self.generate_title:
            self._title_task = asyncio.create_task(self._make_title())

        # Stage 1: every member answers (with the conversation history)
        self._reached_stage = 1
        stage1 = await council.stage1_collect_responses(
            query, members, history=self.history, emit=emit, key_mode=self.key_mode,
            answer_length=self.answer_length
        )
        self.stage1 = stage1
        emit({"type": "stage1_complete", "data": stage1, "metadata": {"council": self.council}})

        # Stage 2: peer review, skipped with fewer than 2 answers
        answers = council.count_successful(stage1)
        if answers < council.MIN_ANSWERS_FOR_REVIEW:
            self.stage2 = []
            self.stage2_skipped = True
        else:
            rankers, label_to_member, messages = council.build_stage2_plan(
                query, stage1, members, self.rng
            )
            self.rankers = rankers
            self.label_to_member = label_to_member
            self._reached_stage = 2
            emit({"type": "stage2_start", "metadata": {"label_to_member": label_to_member}})
            stage2 = await council.stage2_run_rankings(
                rankers, messages, emit=emit, key_mode=self.key_mode
            )
            self.stage2 = stage2
            self.aggregate_rankings = council.calculate_aggregate_rankings(stage2, label_to_member)
        emit({
            "type": "stage2_complete",
            "data": self.stage2,
            "metadata": {
                "label_to_member": self.label_to_member,
                "aggregate_rankings": self.aggregate_rankings,
                "skipped": self.stage2_skipped,
            },
        })

        # Stage 3: chairman
        self._reached_stage = 3
        emit({"type": "stage3_start"})
        if answers > 0:
            self._chairman_called = True
            stage3 = await council.stage3_synthesize_final(
                query, stage1, self.stage2, members, self.chairman,
                history=self.history, emit=emit, key_mode=self.key_mode,
                label_to_member=self.label_to_member,
                aggregate_rankings=self.aggregate_rankings
            )
        else:
            stage3 = {
                "member_id": council.CHAIRMAN_MEMBER_ID,
                "content": None,
                "error": "All council members failed to respond. Please try again."
            }
        self.stage3 = stage3
        emit({"type": "stage3_complete", "data": stage3})

        # Let a pending title finish (it emits title_complete itself)
        if self._title_task is not None:
            try:
                await asyncio.wait([self._title_task])
            except asyncio.CancelledError:
                # The answer is complete; only the title is cut short
                task = asyncio.current_task()
                if task is not None and hasattr(task, "uncancel"):
                    task.uncancel()

    def _needs_catalog(self) -> bool:
        """
        True if a cost may have to be estimated from the OpenRouter catalog.

        OpenRouter mode: always (the catalog is the only fallback when a cost
        is not reported; ensure_catalog does not refetch a fresh catalog).
        Direct mode: when a member, the chairman or the title model has no
        data/models.json price.
        """
        models = [*self.members, self.chairman]
        if self.generate_title:
            models.append(council.TITLE_MODEL)
        for member in models:
            provider, model = call_target(member, self.key_mode)
            if provider == "openrouter":
                return True
            if direct_models.direct_price(provider, model) is None:
                return True
        return False

    def _start_catalog_prefetch(self):
        """Refresh the catalog in the background while the run goes on. Never raises."""
        try:
            if self._needs_catalog():
                self._catalog_task = pricing.prefetch_catalog()
        except Exception as e:
            print(f"Error starting catalog prefetch: {type(e).__name__}")

    async def _make_title(self) -> str:
        title = await council.generate_conversation_title(
            self.user_query, on_usage=self._set_title_usage, key_mode=self.key_mode
        )
        self._emit({"type": "title_complete", "data": {"title": title}, "usage": self._title_usage})
        return title

    def _set_title_usage(self, record: Dict[str, Any]):
        self._title_usage = record

    async def _finalize(self):
        """Stop children, save exactly once, then send the terminal event."""
        title = None
        if self._title_task is not None:
            if not self._title_task.done():
                self._title_task.cancel()
            await asyncio.wait([self._title_task])
            if not self._title_task.cancelled():
                if self._title_task.exception() is None:
                    title = self._title_task.result()
                else:
                    print(f"Error generating title: {type(self._title_task.exception()).__name__}")

        try:
            try:
                message = self._build_message()
            except Exception as e:
                print(f"Error building council result: {type(e).__name__}")
                self.status = "error"
                self.error = f"Internal error: {type(e).__name__}"
                message = self._fallback_message()
            await self._estimate_costs(message)
            # A failing title update must never block saving the answer
            if title is not None and title != storage.DEFAULT_TITLE:
                try:
                    await asyncio.to_thread(storage.update_conversation_title, self.conversation_id, title)
                except Exception as e:
                    print(f"Error saving title: {type(e).__name__}")
            # Saved right after its own question, even when a newer question
            # was stored while this run was stopping (late save).
            # False: the conversation was deleted (DELETE did not wait for this
            # run to close); nothing to save into, which is not an error
            await asyncio.to_thread(
                storage.add_assistant_message, self.conversation_id, message, self.question_id
            )
            self.saved_message = message
        except Exception as e:
            print(f"Error saving council result: {type(e).__name__}")
            if self.status == "complete":
                self.status = "error"
                self.error = f"Internal error: {type(e).__name__}"

        # The terminal event carries the saved usage (it replaces the live one)
        if self.status == "complete":
            self._emit({"type": "complete", "status": "complete", "usage": self.saved_message["usage"]})
        elif self.status == "error":
            event = {"type": "error", "message": self.error or "Internal error"}
            if self.saved_message is not None:
                event["usage"] = self.saved_message.get("usage") or []
            self._emit(event)
        # Cancelled: the client has gone (Stop) or was replaced by a newer run

    async def _estimate_costs(self, message: Dict[str, Any]):
        """
        Price records that have tokens but no cost. Never raises.

        Waits at most CATALOG_WAIT for the catalog (the fetch goes on in the
        background); a cancelled run does not wait and is priced only from
        what is already in memory.
        """
        try:
            records = message.get("usage") or []
            if not any(pricing.needs_estimate(r) for r in records):
                return
            if self.status != "cancelled":
                task = self._catalog_task
                if task is None:
                    task = pricing.prefetch_catalog()
                await pricing.wait_for_catalog(task, CATALOG_WAIT)
            models = {member["id"]: member["model"] for member in self.members}
            models[council.CHAIRMAN_MEMBER_ID] = self.chairman["model"]
            models[council.TITLE_MEMBER_ID] = council.TITLE_MODEL["model"]
            message["usage"] = [
                pricing.reprice(r, models[r["member_id"]]) if r.get("member_id") in models else r
                for r in records
            ]
        except Exception as e:
            print(f"Error estimating costs: {type(e).__name__}")

    # --- partial result ---

    def _entry(self, stage: int, member_id: str) -> Dict[str, Any]:
        """Stage entry built from streamed events (finished, failed or in flight)."""
        stream = self._streams.get((stage, member_id))
        text = "".join(stream["parts"]) if stream else ""
        if stream is not None and stream["done"]:
            if stream["error"] is not None:
                return {"member_id": member_id, "content": None, "error": stream["error"]}
            return {"member_id": member_id, "content": text, "error": None}
        return {"member_id": member_id, "content": text or None, "error": CANCELLED}

    def _stage2_entry(self, member_id: str) -> Dict[str, Any]:
        entry = self._entry(2, member_id)
        # Partial text is never parsed
        finished = entry["error"] is None
        parsed = council.parse_ranking_from_text(entry["content"]) if finished else []
        return {
            "member_id": member_id,
            "content": entry["content"],
            "parsed_ranking": parsed,
            "error": entry["error"],
        }

    def _usage_records(self) -> List[Dict[str, Any]]:
        """
        Usage records of every call made, in stage and council order, then the title.

        A call still in flight when the run stopped gets a record with unknown
        usage; a member that failed before any call (e.g. no key) gets none.
        """
        records: List[Dict[str, Any]] = []

        def add(stage: int, member: Dict[str, Any], member_id: str):
            stream = self._streams.get((stage, member_id))
            if stream is not None and stream["done"]:
                if stream["usage"] is not None:
                    records.append(stream["usage"])
                return
            record = council.unknown_usage_record({**member, "id": member_id}, stage, self.key_mode)
            if record is not None:
                records.append(record)

        if self._reached_stage >= 1:
            for member in self.members:
                add(1, member, member["id"])
        if self.rankers is not None:
            for member in self.rankers:
                add(2, member, member["id"])
        if self._chairman_called:
            add(3, self.chairman, council.CHAIRMAN_MEMBER_ID)
        if self._title_usage is not None:
            records.append(self._title_usage)
        return records

    def _fallback_message(self) -> Dict[str, Any]:
        """Minimal error message, saved when the partial result cannot be built."""
        try:
            usage = self._usage_records()
        except Exception as e:
            print(f"Error collecting usage: {type(e).__name__}")
            usage = []
        return storage.build_assistant_message(
            status="error",
            error=self.error,
            council=self.council,
            stage1=[],
            stage2=[],
            stage2_skipped=False,
            stage3={"member_id": council.CHAIRMAN_MEMBER_ID, "content": None, "error": self.error},
            label_to_member={},
            aggregate_rankings=[],
            usage=usage,
            created_at=storage.local_now_iso(),
        )

    def _build_message(self) -> Dict[str, Any]:
        if self.status == "cancelled":
            not_reached = CANCELLED
        else:
            not_reached = self.error or CANCELLED

        stage1 = self.stage1
        if stage1 is None:
            stage1 = [self._entry(1, member["id"]) for member in self.members]

        stage2 = self.stage2
        aggregate_rankings = self.aggregate_rankings
        if stage2 is None:
            if self.rankers is not None:
                stage2 = [self._stage2_entry(member["id"]) for member in self.rankers]
                # Finished rankers only (others have an empty parsed_ranking)
                aggregate_rankings = council.calculate_aggregate_rankings(stage2, self.label_to_member)
            else:
                stage2 = []
                aggregate_rankings = []

        stage3 = self.stage3
        if stage3 is None:
            if self._reached_stage >= 3:
                stage3 = self._entry(3, council.CHAIRMAN_MEMBER_ID)
            else:
                stage3 = {"member_id": council.CHAIRMAN_MEMBER_ID, "content": None, "error": not_reached}

        return storage.build_assistant_message(
            status=self.status,
            error=None if self.status in ("complete", "cancelled") else self.error,
            council=self.council,
            stage1=stage1,
            stage2=stage2,
            stage2_skipped=self.stage2_skipped,
            stage3=stage3,
            label_to_member=self.label_to_member if self.rankers is not None else {},
            aggregate_rankings=aggregate_rankings,
            usage=self._usage_records(),
            created_at=storage.local_now_iso(),
        )


def _retrieve_exception(task: asyncio.Task):
    """Done callback: mark a task exception as retrieved (logged by type only)."""
    if not task.cancelled() and task.exception() is not None:
        print(f"Council run task failed: {type(task.exception()).__name__}")


def sse_frame(event: Dict[str, Any]) -> str:
    """One Server-Sent Events frame."""
    return f"data: {json.dumps(event)}\n\n"


async def relay(run: CouncilRun) -> AsyncIterator[str]:
    """Yield SSE frames from the run's events until the end-of-stream sentinel."""
    while True:
        batch = [await run.events.get()]
        # Send whatever else is already queued in the same chunk
        while not run.events.empty():
            batch.append(run.events.get_nowait())
        finished = None in batch
        frames = "".join(sse_frame(event) for event in batch if event is not None)
        if frames:
            yield frames
        if finished:
            return


class RunStreamResponse(StreamingResponse):
    """
    SSE response that owns a CouncilRun.

    The run starts only when the response is sent, so a response that is
    never sent cannot leave a paid run behind. When sending ends for any
    reason (finished, client disconnect, server cancel) the run is stopped
    and its result saved before the response returns.
    """

    def __init__(self, run: CouncilRun):
        super().__init__(
            relay(run),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        self.run = run

    async def __call__(self, scope, receive, send) -> None:
        try:
            self.run.start()
            await super().__call__(scope, receive, send)
        finally:
            self.run.stop()
            with anyio.move_on_after(CLOSE_TIMEOUT, shield=True):
                await self.run.wait_closed()
