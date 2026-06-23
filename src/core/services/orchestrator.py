import asyncio
import uuid
from datetime import datetime

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from config.settings import settings
from src.adapters.infrastructure.broker import InMemoryBroker
from src.adapters.infrastructure.db import create_checkpointer
from src.adapters.infrastructure.media_storage import MediaStore
from src.adapters.infrastructure.receipt_repository import ReceiptRepository
from src.core.domain.models import MessageEnvelope
from src.core.graph.builder import build_graph
from src.core.llm import LLMRegistry, create_llm_registry
from src.core.observability import langfuse_callbacks


class Orchestrator:
    """Business layer coordinating incoming messages and the graph."""

    def __init__(
        self,
        broker: InMemoryBroker,
        media_storage: MediaStore | None = None,
        repository: ReceiptRepository | None = None,
    ):
        self.broker = broker
        self.graph: CompiledStateGraph | None = None
        self.llms: LLMRegistry | None = None
        self.media_storage = media_storage or MediaStore()
        self.repository = repository or ReceiptRepository()
        self.langfuse_callbacks: list = []
        self._thread_media_metadata: dict[str, dict] = {}

    async def initialize(self):
        checkpointer, pool = await create_checkpointer()
        self.llms = create_llm_registry()
        self.langfuse_callbacks = langfuse_callbacks()
        builder = build_graph()
        self.graph = builder.compile(checkpointer=checkpointer)
        print("[Orchestrator] Graph compiled and ready.")
        print(f"[Orchestrator] LLM registry initialized with profiles: {', '.join(sorted(self.llms.runtimes))}.")
        return pool

    async def run(self):
        """Main loop for processing inbound messages."""
        while True:
            envelope: MessageEnvelope = await self.broker.consume_input()
            print(f"[Orchestrator] Received message for thread_id={envelope.thread_id}")

            config = {"configurable": {"thread_id": envelope.thread_id}}
            if self.llms is not None:
                config["configurable"]["llm_registry"] = self.llms

            try:
                upload_task = self._create_media_upload_task(envelope)
                result = await self._run_graph(envelope, config)
                media_metadata = await self._resolve_media_metadata(envelope, upload_task)

                if result["interrupted"]:
                    hitl_session_id = str(uuid.uuid4())
                    print(f"[Orchestrator] HITL request {hitl_session_id}: {result['question']}")

                    await self.broker.publish_output(
                        MessageEnvelope(
                            thread_id=envelope.thread_id,
                            payload=str(result["question"]),
                            source=envelope.source,
                            reset_thread=False,
                            hitl_session_id=hitl_session_id,
                            metadata=media_metadata,
                        )
                    )
                else:
                    final = result["state"].get("final_answer", "Обработка завершена")
                    print(f"[Orchestrator] Final answer: {final}")
                    receipt_id = await self._persist_receipt(result["state"], envelope, media_metadata)
                    final_metadata = dict(media_metadata)
                    if receipt_id is not None:
                        final_metadata["receipt_id"] = str(receipt_id)
                    await self.broker.publish_output(
                        MessageEnvelope(
                            thread_id=envelope.thread_id,
                            payload=final,
                            source=envelope.source,
                            reset_thread=True,
                            metadata=final_metadata,
                        )
                    )
                    self._thread_media_metadata.pop(envelope.thread_id, None)
            except Exception as exc:
                print(f"[Orchestrator] Error: {type(exc).__name__}: {exc}")
                import traceback

                traceback.print_exc()

    async def _run_graph(self, envelope: MessageEnvelope, config: dict) -> dict:
        """Run the graph and detect whether execution paused on HITL."""
        if self.graph is None:
            raise RuntimeError("Graph is not initialized.")

        print(f"[_run_graph] Starting graph execution for thread_id={envelope.thread_id}")
        input_metadata = dict(envelope.metadata or {})
        if not envelope.is_resume:
            input_metadata.setdefault("request_received_at", datetime.now().astimezone().isoformat())
        input_data = (
            Command(resume=envelope.payload)
            if envelope.is_resume
            else {
                "input": envelope.payload,
                "content_type": envelope.content_type,
                "attachments": envelope.attachments,
                "metadata": input_metadata,
            }
        )

        last_state = None
        interrupted = False
        question = None

        run_config = self._with_observability(config, envelope)

        is_web = envelope.source.channel == "web"
        stream_modes: list[str] = ["values"]
        if is_web:
            stream_modes.append("updates")
        if settings.debug:
            stream_modes.append("custom")

        try:
            use_tuple = len(stream_modes) > 1
            stream_mode = stream_modes if use_tuple else "values"
            async for event in self.graph.astream(input_data, run_config, stream_mode=stream_mode):
                if use_tuple and isinstance(event, tuple) and len(event) == 2:
                    mode, chunk = event
                    if mode == "custom":
                        await self._publish_debug_event(envelope, chunk)
                        continue
                    if mode == "updates":
                        for node_name in chunk:
                            if node_name != "__interrupt__":
                                await self._publish_stage_event(envelope, node_name)
                        continue
                    event = chunk

                last_state = event
                if "__interrupt__" in event:
                    interrupted = True
                    question = event["__interrupt__"][0].value
                    break
        except Exception as exc:
            print(f"[_run_graph] Graph execution error: {type(exc).__name__}: {exc}")
            raise

        return {
            "interrupted": interrupted,
            "question": question,
            "state": last_state or {},
        }

    def _with_observability(self, config: dict, envelope: MessageEnvelope) -> dict:
        """Attach LangFuse callbacks and trace metadata when tracing is enabled."""
        if not self.langfuse_callbacks:
            return config

        run_config = dict(config)
        run_config["callbacks"] = [*run_config.get("callbacks", []), *self.langfuse_callbacks]
        run_config["metadata"] = {
            **run_config.get("metadata", {}),
            "langfuse_session_id": envelope.thread_id,
            "langfuse_tags": ["receipt-agent", f"source:{envelope.source.channel}"],
        }
        return run_config

    async def _publish_debug_event(self, envelope: MessageEnvelope, event: dict) -> None:
        await self.broker.publish_output(
            MessageEnvelope(
                thread_id=envelope.thread_id,
                payload=str(event.get("debug_event", event.get("event", "debug"))),
                source=envelope.source,
                metadata={"event": "debug", "debug": event},
            )
        )

    def _create_media_upload_task(self, envelope: MessageEnvelope):
        if not self._should_upload_attachments(envelope):
            return None
        return asyncio.create_task(self.media_storage.upload_attachments(envelope))

    def _should_upload_attachments(self, envelope: MessageEnvelope) -> bool:
        return (
            not envelope.is_resume
            and envelope.content_type in {"image", "audio"}
            and bool(envelope.attachments)
            and self.media_storage.enabled()
        )

    async def _await_media_upload_metadata(self, upload_task) -> dict:
        if upload_task is None:
            return {"media_storage": {"enabled": self.media_storage.enabled(), "objects": []}}
        refs = await upload_task
        return {"media_storage": self.media_storage.metadata_payload(refs)}

    async def _resolve_media_metadata(self, envelope: MessageEnvelope, upload_task) -> dict:
        """Merge freshly uploaded media refs with cached refs from the initial message.

        HITL resume messages do not re-upload attachments, so without this cache the
        final persist would store OCR text but lose the link to the original file.
        """
        media_metadata = await self._await_media_upload_metadata(upload_task)
        objects = (media_metadata.get("media_storage") or {}).get("objects") or []
        if objects:
            self._thread_media_metadata[envelope.thread_id] = media_metadata
            return media_metadata
        cached = self._thread_media_metadata.get(envelope.thread_id)
        return cached or media_metadata

    async def _persist_receipt(self, state: dict, envelope: MessageEnvelope, media_metadata: dict):
        """Persist a finished receipt into PostgreSQL (best-effort, channel-agnostic)."""
        if not state or not state.get("purchase_items"):
            return None
        try:
            receipt_id = await self.repository.save_from_state(state, envelope, media_metadata)
            print(f"[Orchestrator] Receipt persisted: id={receipt_id}")
            return receipt_id
        except Exception as exc:
            print(f"[Orchestrator] Receipt persistence skipped: {type(exc).__name__}: {exc}")
            return None

    async def _publish_stage_event(self, envelope: MessageEnvelope, node: str) -> None:
        """Emit a realtime stage event for the web timeline (web channel only)."""
        if envelope.source.channel != "web":
            return
        await self.broker.publish_output(
            MessageEnvelope(
                thread_id=envelope.thread_id,
                payload=node,
                source=envelope.source,
                metadata={"event": "stage", "stage": {"node": node, "status": "completed"}},
            )
        )
