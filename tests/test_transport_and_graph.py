import asyncio
import base64
import json
import unittest
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from src.adapters.channels.cli.server import CLISocketServer
from src.adapters.dispatcher.router import Dispatcher
from src.adapters.infrastructure.broker import InMemoryBroker
from src.adapters.infrastructure.media_storage import MinIOMediaStorage
from config.settings import settings
from src.core.domain.models import MediaAttachment, MessageEnvelope, SourceContext
from src.core.graph.builder import build_graph
from src.core.llm import LLMRegistry
from src.core.product_name_aliases import ProductNameAliasMatch
from src.core.services.orchestrator import Orchestrator


RECEIPT_PARTS_JSON = (
    '{"store_name":"Store ABC","purchase_items":['
    '{"name":"Milk","quantity":1,"unit":"шт","unit_price":null,"price":"100"},'
    '{"name":"Bread","quantity":1,"unit":"шт","unit_price":null,"price":"50"}],'
    '"receipt_total":"150","store_details":null,"additional_details":null}'
)

RECEIPT_PARTS_WITH_SOURCES_JSON = (
    '{"store_name":"Store ABC","store_name_source_lines":[1],"store_name_source_text":"Store ABC",'
    '"purchase_items":['
    '{"name":"Milk","quantity":1,"unit":"шт","unit_price":null,"price":"100","source_lines":[2],"source_text":"Milk 100"},'
    '{"name":"Bread","quantity":1,"unit":"шт","unit_price":null,"price":"50","source_lines":[3],"source_text":"Bread 50"}],'
    '"receipt_total":"150","receipt_total_source_lines":[4],"receipt_total_source_text":"Total 150",'
    '"store_details":null,"additional_details":null}'
)

RECEIPT_PARTS_WITH_DATETIME_JSON = (
    '{"store_name":"Store ABC","purchase_datetime":"2026-06-14T19:45:00+03:00",'
    '"purchase_datetime_source_lines":[1],"purchase_datetime_source_text":"14.06.2026 19:45",'
    '"purchase_items":['
    '{"name":"Milk","quantity":1,"unit":"С€С‚","unit_price":null,"price":"100","source_lines":[2],"source_text":"Milk 100"}],'
    '"receipt_total":"100","receipt_total_source_lines":[3],"receipt_total_source_text":"Total 100",'
    '"store_details":null,"additional_details":null}'
)


def build_passthrough_normalize_response(user_message: str) -> str:
    marker = "Items to normalize as JSON:\n"
    if marker not in user_message:
        return '{"items":[]}'
    payload = json.loads(user_message.split(marker, 1)[1])
    items = []
    for item in payload.get("items", []):
        raw_name = str(item.get("raw_name") or "")
        items.append(
            {
                "index": item["index"],
                "normalized_name": raw_name,
                "confidence": 0.99,
                "issue_types": [],
                "changed": False,
            }
        )
    return json.dumps({"items": items}, ensure_ascii=False)


def build_passthrough_categorize_response(user_message: str) -> str:
    marker = "Items to categorize as JSON:\n"
    if marker not in user_message:
        return '{"items":[]}'
    payload = json.loads(user_message.split(marker, 1)[1])
    items = []
    for item in payload.get("items", []):
        items.append(
            {
                "index": item["index"],
                "category_id": "products",
                "confidence": 0.92,
                "reason": "test categorization",
            }
        )
    return json.dumps({"items": items}, ensure_ascii=False)


@dataclass
class FakeLLMRuntime:
    responses: list[str]
    profile: str = "fast"
    model_name: str = "fake/fast-model"
    calls: list = field(default_factory=list)
    plain_calls: list = field(default_factory=list)

    async def ainvoke(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return AIMessage(content="")

    async def ainvoke_plain(self, messages, **kwargs):
        self.plain_calls.append((messages, kwargs))
        user_message = messages[-1].content if messages else ""
        if isinstance(user_message, str) and "Items to normalize as JSON" in user_message:
            content = build_passthrough_normalize_response(user_message)
            return AIMessage(content=content)
        if isinstance(user_message, str) and "Items to categorize as JSON" in user_message:
            content = build_passthrough_categorize_response(user_message)
            return AIMessage(content=content)
        content = self.responses.pop(0) if self.responses else '{"probability":0.0,"comment":"no response"}'
        return AIMessage(content=content)


class FakeMediaStorage(MinIOMediaStorage):
    def __init__(self, *, enabled: bool = True, refs: list[dict[str, Any]] | None = None, delay: float = 0.0):
        super().__init__()
        self._enabled = enabled
        self.refs = refs or []
        self.delay = delay
        self.calls: list[MessageEnvelope] = []

    def enabled(self) -> bool:
        return self._enabled

    async def upload_attachments(self, envelope: MessageEnvelope):
        self.calls.append(envelope)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.refs

    def metadata_payload(self, refs):
        return {"enabled": self._enabled, "objects": refs}


def fake_llm_registry(
    *,
    fast: FakeLLMRuntime | None = None,
    strong: FakeLLMRuntime | None = None,
    vision: FakeLLMRuntime | None = None,
) -> LLMRegistry:
    fast_runtime = fast or FakeLLMRuntime(
        ['{"probability":0.95,"comment":"contains purchase data"}', RECEIPT_PARTS_JSON]
    )
    strong_runtime = strong or FakeLLMRuntime(["extracted receipt text"], profile="strong", model_name="fake/strong-model")
    vision_runtime = vision or FakeLLMRuntime(["vision ocr text"], profile="vision", model_name="fake/vision-model")
    return LLMRegistry(
        runtimes={
            "default": fast_runtime,
            "fast": fast_runtime,
            "strong": strong_runtime,
            "vision": vision_runtime,
            "receipt_extraction": fast_runtime,
        },
        default_profile="default",
        power_routes={"fast": "fast", "strong": "strong"},
    )


async def run_graph_once(envelope: MessageEnvelope, registry: LLMRegistry) -> dict:
    orchestrator = Orchestrator(InMemoryBroker())
    orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
    config = {
        "configurable": {
            "thread_id": envelope.thread_id,
            "llm_registry": registry,
        }
    }
    return await orchestrator._run_graph(envelope, config)


async def consume_next_non_debug_output(broker: InMemoryBroker, timeout: float = 2):
    while True:
        output = await asyncio.wait_for(broker.consume_output(), timeout=timeout)
        if output.metadata.get("event") != "debug":
            return output


class GraphAndTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_input_routes_to_receipt_parts_extraction(self):
        fast = FakeLLMRuntime(['{"probability":0.91,"comment":"items and prices found"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-text",
            payload="Milk 100, bread 50, total 150",
            source=SourceContext(channel="cli", client_id="client-1"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertTrue(result["interrupted"])
        self.assertIn("Проверьте разбор структуры чека", result["question"])
        self.assertIn("Исходный текст (OCR):", result["question"])
        self.assertIn("[L001]", result["question"])
        self.assertEqual(result["state"]["request_type"], "text")
        self.assertEqual(result["state"]["source_text"], "Milk 100, bread 50, total 150")
        self.assertEqual(result["state"]["source_lines"], ["Milk 100, bread 50, total 150"])
        self.assertEqual(result["state"]["purchase_probability"], 0.91)
        self.assertEqual(result["state"]["analysis_attempts"], 1)
        self.assertEqual(result["state"]["purchase_datetime_source"], "system_now")
        self.assertIn("T", result["state"]["purchase_datetime"])
        self.assertEqual(result["state"]["store_name"], "Store ABC")
        self.assertEqual(result["state"]["purchase_items"][0]["name"], "Milk")
        self.assertEqual(result["state"]["purchase_items"][0]["price"], "100")
        self.assertEqual(result["state"]["purchase_items"][1]["name"], "Bread")
        self.assertTrue(result["state"]["receipt_sum_validation"]["matches"])
        self.assertEqual(result["state"]["receipt_total"], "150")
        self.assertEqual(result["state"]["receipt_parts_attempts"], 1)
        self.assertIn("Покупок: 2", result["state"]["final_answer"])

    async def test_low_confidence_initial_analysis_ends_graph(self):
        fast = FakeLLMRuntime(['{"probability":0.1,"comment":"not about purchases"}'])
        envelope = MessageEnvelope(
            thread_id="thread-low",
            payload="What is LangGraph?",
            source=SourceContext(channel="cli", client_id="client-1"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertFalse(result["interrupted"])
        self.assertEqual(result["state"]["purchase_probability"], 0.1)
        self.assertNotIn("purchase_items", result["state"])
        self.assertEqual(len(fast.plain_calls), 1)
        self.assertIn("0.10", result["state"]["final_answer"])

    async def test_initial_analysis_retries_invalid_json_then_extracts_parts(self):
        fast = FakeLLMRuntime(["not-json", '{"probability":0.8,"comment":"receipt-like text"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-retry",
            payload="Store ABC total 540 paid by card",
            source=SourceContext(channel="cli", client_id="client-1"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertEqual(result["state"]["purchase_probability"], 0.8)
        self.assertEqual(result["state"]["analysis_attempts"], 2)
        self.assertEqual(result["state"]["purchase_items"][0]["name"], "Milk")
        self.assertTrue(result["state"]["receipt_sum_validation"]["matches"])
        self.assertEqual(len(fast.plain_calls), 5)
        self.assertEqual(len(fast.calls), 0)
        self.assertIn("Validation error", fast.plain_calls[1][0][-1].content)

    async def test_extract_receipt_parts_retries_invalid_json(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.9,"comment":"receipt"}',
                '{"store_name":"Store ABC","purchase_items":[],"receipt_total":null,"store_details":null,"additional_details":null}',
                RECEIPT_PARTS_JSON,
            ]
        )
        envelope = MessageEnvelope(
            thread_id="thread-parts-retry",
            payload="Milk 100, bread 50, total 150",
            source=SourceContext(channel="cli", client_id="client-1"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertEqual(result["state"]["receipt_parts_attempts"], 2)
        self.assertEqual(result["state"]["purchase_items"][0]["name"], "Milk")
        self.assertTrue(result["state"]["receipt_sum_validation"]["matches"])
        self.assertIn("Validation error", fast.plain_calls[2][0][-1].content)

    async def test_initial_analysis_retries_empty_llm_content(self):
        fast = FakeLLMRuntime(["", '{"probability":0.82,"comment":"valid after empty content"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-empty",
            payload="Receipt total 540 paid by card",
            source=SourceContext(channel="cli", client_id="client-1"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertEqual(result["state"]["purchase_probability"], 0.82)
        self.assertEqual(result["state"]["analysis_attempts"], 2)
        self.assertEqual(len(fast.plain_calls), 5)
        self.assertIn("empty content", fast.plain_calls[1][0][-1].content)

    async def test_image_input_routes_through_image_extraction(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.93,"comment":"receipt text found"}',
                RECEIPT_PARTS_WITH_DATETIME_JSON,
            ]
        )
        envelope = MessageEnvelope(
            thread_id="thread-image",
            payload="receipt comment",
            source=SourceContext(channel="cli", client_id="client-1"),
            content_type="image",
            attachments=[
                MediaAttachment(
                    kind="image",
                    data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                    mime_type="image/png",
                    filename="receipt.png",
                )
            ],
            metadata={"extracted_text": "Store ABC\nTotal 500"},
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertEqual(result["state"]["request_type"], "image")
        self.assertEqual(result["state"]["comment"], "receipt comment")
        self.assertEqual(result["state"]["extracted_text"], "Store ABC\nTotal 500")
        self.assertEqual(result["state"]["source_lines"], ["Store ABC", "Total 500"])
        self.assertIn("receipt comment", result["state"]["analysis_text"])
        self.assertEqual(result["state"]["purchase_probability"], 0.93)
        self.assertEqual(result["state"]["store_name"], "Store ABC")
        self.assertEqual(result["state"]["receipt_total"], "100")
        self.assertEqual(result["state"]["purchase_datetime"], "2026-06-14T19:45:00+03:00")
        self.assertEqual(result["state"]["purchase_datetime_source"], "receipt_extracted")

    async def test_image_input_uses_paddle_ocr_before_vision_llm(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.94,"comment":"ocr receipt text"}',
                '{"store_name":"OCR Store","purchase_items":[{"name":"Total","quantity":null,"unit":null,"unit_price":null,"price":"700"}],"receipt_total":"700","store_details":null,"additional_details":null}',
            ]
        )
        vision = FakeLLMRuntime(["vision should not be called"], profile="vision", model_name="fake/vision-model")
        envelope = MessageEnvelope(
            thread_id="thread-image-ocr",
            payload="receipt comment",
            source=SourceContext(channel="cli", client_id="client-1"),
            content_type="image",
            attachments=[
                MediaAttachment(
                    kind="image",
                    data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                    mime_type="image/png",
                    filename="receipt.png",
                )
            ],
        )

        with patch(
            "src.core.graph.nodes.img_to_text.extract_lines_from_attachment",
            return_value=(["OCR Store", "Total 700"], "OCR Store\nTotal 700"),
        ):
            result = await run_graph_once(envelope, fake_llm_registry(fast=fast, vision=vision))

        self.assertEqual(result["state"]["extracted_text"], "OCR Store\nTotal 700")
        self.assertEqual(result["state"]["source_lines"], ["OCR Store", "Total 700"])
        self.assertIn("OCR Store", result["state"]["analysis_text"])
        self.assertEqual(result["state"]["purchase_probability"], 0.94)
        self.assertEqual(result["state"]["store_name"], "OCR Store")
        self.assertEqual(result["state"]["purchase_datetime_source"], "system_now")
        self.assertIn("T", result["state"]["purchase_datetime"])
        self.assertEqual(len(vision.plain_calls), 0)

    async def test_image_input_falls_back_to_vision_llm_when_paddle_unavailable(self):
        from src.core.ocr import PaddleOCRUnavailableError

        fast = FakeLLMRuntime(
            [
                '{"probability":0.93,"comment":"vision receipt text"}',
                '{"store_name":"Vision Store","purchase_items":[{"name":"Total","quantity":null,"unit":null,"unit_price":null,"price":"500"}],"receipt_total":"500","store_details":null,"additional_details":null}',
            ]
        )
        vision = FakeLLMRuntime(["Vision Store\nTotal 500"], profile="vision", model_name="fake/vision-model")
        envelope = MessageEnvelope(
            thread_id="thread-image-vision",
            payload="",
            source=SourceContext(channel="cli", client_id="client-1"),
            content_type="image",
            attachments=[
                MediaAttachment(
                    kind="image",
                    data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                    mime_type="image/png",
                    filename="receipt.png",
                )
            ],
        )

        with patch(
            "src.core.graph.nodes.img_to_text.extract_lines_from_attachment",
            side_effect=PaddleOCRUnavailableError("paddleocr is not installed."),
        ):
            result = await run_graph_once(envelope, fake_llm_registry(fast=fast, vision=vision))

        self.assertEqual(result["state"]["extracted_text"], "Vision Store\nTotal 500")
        self.assertEqual(len(vision.plain_calls), 1)
        self.assertEqual(result["state"]["store_name"], "Vision Store")

    async def test_image_input_uses_vision_only_when_engine_is_vision(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.93,"comment":"vision receipt text"}',
                '{"store_name":"Vision Store","purchase_items":[{"name":"Total","quantity":null,"unit":null,"unit_price":null,"price":"500"}],"receipt_total":"500","store_details":null,"additional_details":null}',
            ]
        )
        vision = FakeLLMRuntime(["Vision Store\nTotal 500"], profile="vision", model_name="fake/vision-model")
        envelope = MessageEnvelope(
            thread_id="thread-image-vision-only",
            payload="",
            source=SourceContext(channel="cli", client_id="client-1"),
            content_type="image",
            attachments=[
                MediaAttachment(
                    kind="image",
                    data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                    mime_type="image/png",
                    filename="receipt.png",
                )
            ],
        )

        def ocr_should_not_run(*_args, **_kwargs):
            raise AssertionError("PaddleOCR must not run when RECEIPT_IMAGE_ENGINE=vision")

        with (
            patch.object(settings, "receipt_image_engine", "vision"),
            patch(
                "src.core.graph.nodes.img_to_text.extract_lines_from_attachment",
                side_effect=ocr_should_not_run,
            ),
        ):
            result = await run_graph_once(envelope, fake_llm_registry(fast=fast, vision=vision))

        self.assertEqual(result["state"]["extracted_text"], "Vision Store\nTotal 500")
        self.assertEqual(len(vision.plain_calls), 1)

    async def test_image_input_paddleocr_only_does_not_fallback_to_vision(self):
        from src.core.ocr import PaddleOCRUnavailableError

        fast = FakeLLMRuntime(
            [
                '{"probability":0.1,"comment":"no purchase"}',
            ]
        )
        vision = FakeLLMRuntime(["Vision should not be called"], profile="vision", model_name="fake/vision-model")
        envelope = MessageEnvelope(
            thread_id="thread-image-paddle-only",
            payload="",
            source=SourceContext(channel="cli", client_id="client-1"),
            content_type="image",
            attachments=[
                MediaAttachment(
                    kind="image",
                    data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                    mime_type="image/png",
                    filename="receipt.png",
                )
            ],
        )

        with (
            patch.object(settings, "receipt_image_engine", "paddleocr"),
            patch(
                "src.core.graph.nodes.img_to_text.extract_lines_from_attachment",
                side_effect=PaddleOCRUnavailableError("paddleocr is not installed."),
            ),
        ):
            result = await run_graph_once(envelope, fake_llm_registry(fast=fast, vision=vision))

        self.assertIn("paddleocr is not installed", result["state"]["extraction_error"])
        self.assertEqual(result["state"]["extracted_text"], "")
        self.assertEqual(len(vision.plain_calls), 0)

    async def test_initial_analysis_uses_plain_llm_not_tool_bound_runtime(self):
        fast = FakeLLMRuntime(['{"probability":0.71,"comment":"purchase info"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-plain",
            payload="Receipt total 1200 paid by card",
            source=SourceContext(channel="cli", client_id="client-1"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertEqual(result["state"]["purchase_probability"], 0.71)
        self.assertEqual(len(fast.calls), 0)
        self.assertEqual(len(fast.plain_calls), 4)

    async def test_audio_input_routes_through_audio_transcription(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.88,"comment":"spoken purchase data"}',
                '{"store_name":null,"purchase_items":[{"name":"coffee","quantity":1,"unit":"шт","unit_price":null,"price":"250"}],"receipt_total":null,"store_details":null,"additional_details":null}',
            ]
        )
        envelope = MessageEnvelope(
            thread_id="thread-audio",
            payload="",
            source=SourceContext(channel="cli", client_id="client-1"),
            content_type="audio",
            attachments=[
                MediaAttachment(
                    kind="audio",
                    data_base64=base64.b64encode(b"fake-audio").decode("ascii"),
                    mime_type="audio/mpeg",
                    filename="voice.mp3",
                )
            ],
            metadata={"transcript": "I bought coffee for 250"},
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertEqual(result["state"]["request_type"], "audio")
        self.assertEqual(result["state"]["extracted_text"], "I bought coffee for 250")
        self.assertEqual(result["state"]["purchase_probability"], 0.88)
        self.assertEqual(result["state"]["purchase_datetime_source"], "system_now")
        self.assertIn("T", result["state"]["purchase_datetime"])
        self.assertEqual(result["state"]["purchase_items"][0]["name"], "coffee")
        self.assertEqual(result["state"]["purchase_items"][0]["price"], "250")

    async def test_orchestrator_sends_final_receipt_parts_answer(self):
        broker = InMemoryBroker()
        orchestrator = Orchestrator(broker)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        orchestrator.llms = fake_llm_registry(
            fast=FakeLLMRuntime(
                [
                    '{"probability":0.77,"comment":"purchase candidate"}',
                    '{"store_name":"Store X","purchase_items":[{"name":"total","quantity":1,"unit":"шт","unit_price":null,"price":"100"}],"receipt_total":"100","store_details":null,"additional_details":null}',
                ]
            )
        )

        run_task = asyncio.create_task(orchestrator.run())
        try:
            await broker.publish_input(
                MessageEnvelope(
                    thread_id="thread-final",
                    payload="Store X total 100",
                    source=SourceContext(channel="cli", client_id="client-final"),
                )
            )
            output = await consume_next_non_debug_output(broker, timeout=30)

            self.assertFalse(output.reset_thread)
            self.assertIn("Проверьте разбор структуры чека", output.payload)

            await broker.publish_input(
                MessageEnvelope(
                    thread_id="thread-final",
                    payload="да",
                    source=SourceContext(channel="cli", client_id="client-final"),
                    is_resume=True,
                )
            )
            output = await consume_next_non_debug_output(broker, timeout=30)

            self.assertTrue(output.reset_thread)
            self.assertIn("Магазин", output.payload)
            self.assertIn("Покупок: 1", output.payload)
        finally:
            run_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await run_task

    async def test_orchestrator_uploads_image_to_media_storage_and_sets_output_metadata(self):
        broker = InMemoryBroker()
        storage = FakeMediaStorage(
            refs=[
                {
                    "bucket": "receipt-media",
                    "object_key": "uploads/2026/06/15/thread-image/file.png",
                    "content_type": "image/png",
                    "filename": "receipt.png",
                    "size_bytes": 10,
                    "uploaded_at": "2026-06-15T12:00:00+00:00",
                    "status": "uploaded",
                    "error": None,
                }
            ],
            delay=0.01,
        )
        orchestrator = Orchestrator(broker, media_storage=storage)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        orchestrator.llms = fake_llm_registry(
            fast=FakeLLMRuntime(
                [
                    '{"probability":0.93,"comment":"receipt text found"}',
                    '{"store_name":"Store ABC","purchase_items":[{"name":"Total","quantity":null,"unit":null,"unit_price":null,"price":"500"}],"receipt_total":"500","store_details":null,"additional_details":"receipt comment"}',
                ]
            )
        )

        run_task = asyncio.create_task(orchestrator.run())
        try:
            await broker.publish_input(
                MessageEnvelope(
                    thread_id="thread-image-store",
                    payload="receipt comment",
                    source=SourceContext(channel="cli", client_id="client-image-store"),
                    content_type="image",
                    attachments=[
                        MediaAttachment(
                            kind="image",
                            data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                            mime_type="image/png",
                            filename="receipt.png",
                        )
                    ],
                    metadata={"extracted_text": "Store ABC\nTotal 500"},
                )
            )
            output = await consume_next_non_debug_output(broker, timeout=30)

            self.assertEqual(len(storage.calls), 1)
            self.assertIn("media_storage", output.metadata)
            self.assertEqual(output.metadata["media_storage"]["objects"][0]["status"], "uploaded")
        finally:
            run_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await run_task

    async def test_orchestrator_does_not_upload_text_or_resume_messages(self):
        broker = InMemoryBroker()
        storage = FakeMediaStorage(refs=[])
        orchestrator = Orchestrator(broker, media_storage=storage)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        orchestrator.llms = fake_llm_registry(
            fast=FakeLLMRuntime(
                [
                    '{"probability":0.77,"comment":"purchase candidate"}',
                    '{"store_name":"Store X","purchase_items":[{"name":"total","quantity":1,"unit":"шт","unit_price":null,"price":"100"}],"receipt_total":"100","store_details":null,"additional_details":null}',
                ]
            )
        )

        run_task = asyncio.create_task(orchestrator.run())
        try:
            await broker.publish_input(
                MessageEnvelope(
                    thread_id="thread-text-no-upload",
                    payload="Store X total 100",
                    source=SourceContext(channel="cli", client_id="client-text-no-upload"),
                )
            )
            output = await consume_next_non_debug_output(broker, timeout=30)
            self.assertEqual(len(storage.calls), 0)
            self.assertEqual(output.metadata["media_storage"]["objects"], [])

            await broker.publish_input(
                MessageEnvelope(
                    thread_id="thread-text-no-upload",
                    payload="да",
                    source=SourceContext(channel="cli", client_id="client-text-no-upload"),
                    is_resume=True,
                )
            )
            output = await consume_next_non_debug_output(broker, timeout=30)
            self.assertEqual(len(storage.calls), 0)
            self.assertEqual(output.metadata["media_storage"]["objects"], [])
        finally:
            run_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await run_task

    async def test_orchestrator_continues_when_media_upload_fails(self):
        broker = InMemoryBroker()
        storage = FakeMediaStorage(
            refs=[
                {
                    "bucket": "receipt-media",
                    "object_key": "",
                    "content_type": "audio/mpeg",
                    "filename": "voice.mp3",
                    "size_bytes": 0,
                    "uploaded_at": "2026-06-15T12:00:00+00:00",
                    "status": "failed",
                    "error": "timeout",
                }
            ]
        )
        orchestrator = Orchestrator(broker, media_storage=storage)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        orchestrator.llms = fake_llm_registry(
            fast=FakeLLMRuntime(
                [
                    '{"probability":0.88,"comment":"spoken purchase data"}',
                    '{"store_name":null,"purchase_items":[{"name":"coffee","quantity":1,"unit":"шт","unit_price":null,"price":"250"}],"receipt_total":null,"store_details":null,"additional_details":null}',
                ]
            )
        )

        run_task = asyncio.create_task(orchestrator.run())
        try:
            await broker.publish_input(
                MessageEnvelope(
                    thread_id="thread-audio-store",
                    payload="",
                    source=SourceContext(channel="cli", client_id="client-audio-store"),
                    content_type="audio",
                    attachments=[
                        MediaAttachment(
                            kind="audio",
                            data_base64=base64.b64encode(b"fake-audio").decode("ascii"),
                            mime_type="audio/mpeg",
                            filename="voice.mp3",
                        )
                    ],
                    metadata={"transcript": "I bought coffee for 250"},
                )
            )
            output = await consume_next_non_debug_output(broker, timeout=30)

            self.assertFalse(output.reset_thread)
            self.assertEqual(output.metadata["media_storage"]["objects"][0]["status"], "failed")
        finally:
            run_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await run_task

    async def test_debug_mode_publishes_graph_events(self):
        broker = InMemoryBroker()
        orchestrator = Orchestrator(broker)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        orchestrator.llms = fake_llm_registry(
            fast=FakeLLMRuntime(['{"probability":0.1,"comment":"not purchase"}'])
        )
        envelope = MessageEnvelope(
            thread_id="thread-debug",
            payload="What is LangGraph?",
            source=SourceContext(channel="cli", client_id="client-debug"),
        )

        with patch.object(settings, "debug", True):
            result = await orchestrator._run_graph(
                envelope,
                {
                    "configurable": {
                        "thread_id": envelope.thread_id,
                        "llm_registry": orchestrator.llms,
                    }
                },
            )

        debug_outputs = []
        while not broker.outbox.empty():
            debug_outputs.append(await broker.consume_output())

        self.assertFalse(result["interrupted"])
        self.assertGreater(len(debug_outputs), 0)
        self.assertTrue(all(item.metadata.get("event") == "debug" for item in debug_outputs))
        self.assertTrue(any(item.metadata["debug"].get("debug_event") == "node_enter" for item in debug_outputs))
        self.assertTrue(any(item.metadata["debug"].get("debug_event") == "llm_call" for item in debug_outputs))

    async def test_spam_without_hitl_does_not_enqueue_second_graph_run(self):
        broker = InMemoryBroker()
        server = CLISocketServer(broker)
        tcp_server = await asyncio.start_server(server.handle_client, "127.0.0.1", 0)
        port = tcp_server.sockets[0].getsockname()[1]

        async with tcp_server:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)

            writer.write(b"hello\n")
            await writer.drain()
            first_envelope = await asyncio.wait_for(broker.consume_input(), timeout=2)

            writer.write(b"spam\n")
            await writer.drain()
            response = await asyncio.wait_for(reader.readline(), timeout=2)

            self.assertEqual(first_envelope.payload, "hello")
            self.assertIn("Подождите", response.decode("utf-8"))
            self.assertTrue(broker.inbox.empty())

            writer.close()
            await writer.wait_closed()

    async def test_cli_accepts_image_with_comment_over_socket(self):
        broker = InMemoryBroker()
        server = CLISocketServer(broker)
        tcp_server = await asyncio.start_server(server.handle_client, "127.0.0.1", 0)
        port = tcp_server.sockets[0].getsockname()[1]

        async with tcp_server:
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            image_payload = {
                "content_type": "image",
                "comment": "receipt from store",
                "image_base64": base64.b64encode(b"fake-image").decode("ascii"),
                "mime_type": "image/png",
                "filename": "receipt.png",
                "metadata": {"channel_test": True},
            }

            writer.write((json.dumps(image_payload) + "\n").encode("utf-8"))
            await writer.drain()
            envelope = await asyncio.wait_for(broker.consume_input(), timeout=2)

            self.assertEqual(envelope.content_type, "image")
            self.assertEqual(envelope.payload, "receipt from store")
            self.assertEqual(envelope.metadata, {"channel_test": True})
            self.assertEqual(len(envelope.attachments), 1)
            self.assertEqual(envelope.attachments[0].kind, "image")

            writer.close()
            await writer.wait_closed()

    async def test_json_ui_protocol_marks_hitl_response(self):
        broker = InMemoryBroker()
        server = CLISocketServer(broker)
        dispatcher = Dispatcher(broker, server)
        tcp_server = await asyncio.start_server(server.handle_client, "127.0.0.1", 0)
        port = tcp_server.sockets[0].getsockname()[1]

        async with tcp_server:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)

            writer.write(b'{"protocol":"json-v1","client":"test-ui"}\n')
            await writer.drain()
            await asyncio.sleep(0.05)
            self.assertTrue(broker.inbox.empty())

            client_id = next(iter(server.sessions))
            source = SourceContext(channel="cli", client_id=client_id)
            await broker.publish_output(
                MessageEnvelope(
                    thread_id=server.sessions[client_id].thread_id,
                    payload="What do you want to know?",
                    source=source,
                    hitl_session_id="hitl-json-1",
                )
            )

            dispatch_task = asyncio.create_task(dispatcher.run())
            response = json.loads((await asyncio.wait_for(reader.readline(), timeout=2)).decode("utf-8"))

            self.assertEqual(response["event"], "hitl")
            self.assertEqual(response["message"], "What do you want to know?")
            self.assertEqual(response["hitl_session_id"], "hitl-json-1")

            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task

            writer.close()
            await writer.wait_closed()

    async def test_json_ui_protocol_marks_debug_response(self):
        broker = InMemoryBroker()
        server = CLISocketServer(broker)
        dispatcher = Dispatcher(broker, server)
        tcp_server = await asyncio.start_server(server.handle_client, "127.0.0.1", 0)
        port = tcp_server.sockets[0].getsockname()[1]

        async with tcp_server:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)

            writer.write(b'{"protocol":"json-v1","client":"test-ui"}\n')
            await writer.drain()
            await asyncio.sleep(0.05)

            client_id = next(iter(server.sessions))
            await broker.publish_output(
                MessageEnvelope(
                    thread_id=server.sessions[client_id].thread_id,
                    payload="node_enter",
                    source=SourceContext(channel="cli", client_id=client_id),
                    metadata={
                        "event": "debug",
                        "debug": {"event": "debug", "debug_event": "node_enter", "node": "input"},
                    },
                )
            )

            dispatch_task = asyncio.create_task(dispatcher.run())
            response = json.loads((await asyncio.wait_for(reader.readline(), timeout=2)).decode("utf-8"))

            self.assertEqual(response["event"], "debug")
            self.assertEqual(response["debug"]["debug_event"], "node_enter")
            self.assertIsNone(server.sessions[client_id].current_hitl_id)

            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task

            writer.close()
            await writer.wait_closed()

    async def test_session_reset_switches_to_new_thread_id(self):
        broker = InMemoryBroker()
        server = CLISocketServer(broker)
        tcp_server = await asyncio.start_server(server.handle_client, "127.0.0.1", 0)
        port = tcp_server.sockets[0].getsockname()[1]

        async with tcp_server:
            _, writer = await asyncio.open_connection("127.0.0.1", port)

            writer.write(b"hello\n")
            await writer.drain()
            first_envelope = await asyncio.wait_for(broker.consume_input(), timeout=2)

            await server.reset_session(first_envelope.source.client_id)
            new_thread_id = server.sessions[first_envelope.source.client_id].thread_id

            writer.write(b"new question\n")
            await writer.drain()
            next_envelope = await asyncio.wait_for(broker.consume_input(), timeout=2)

            self.assertNotEqual(first_envelope.thread_id, new_thread_id)
            self.assertEqual(next_envelope.thread_id, new_thread_id)

            writer.close()
            await writer.wait_closed()

    async def test_hitl_question_includes_source_citations(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.91,"comment":"items and prices found"}',
                RECEIPT_PARTS_WITH_SOURCES_JSON,
            ]
        )
        envelope = MessageEnvelope(
            thread_id="thread-hitl-sources",
            payload="Store ABC\nMilk 100\nBread 50\nTotal 150",
            source=SourceContext(channel="cli", client_id="client-hitl-sources"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertTrue(result["interrupted"])
        self.assertIn("Извлеченные данные с источниками:", result["question"])
        self.assertIn("[L002]", result["question"])
        self.assertIn("Milk 100", result["question"])
        self.assertIn("Purchase datetime:", result["question"])
        self.assertIn("Источник", result["question"])
        self.assertEqual(result["state"]["purchase_items"][0]["source_text"], "Milk 100")
        self.assertEqual(result["state"]["purchase_items"][0]["source_lines"], [2])

    async def test_extract_receipt_parts_user_message_uses_numbered_lines(self):
        fast = FakeLLMRuntime(['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-numbered",
            payload="Store ABC\nMilk 100",
            source=SourceContext(channel="cli", client_id="client-numbered"),
        )

        await run_graph_once(envelope, fake_llm_registry(fast=fast))

        extract_message = fast.plain_calls[1][0][-1].content
        self.assertIn("[L001] Store ABC", extract_message)
        self.assertIn("[L002] Milk 100", extract_message)

    async def test_hitl_question_includes_name_normalization(self):
        fast = FakeLLMRuntime(['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-name-norm",
            payload="Store ABC\nMilk 100\nBread 50",
            source=SourceContext(channel="cli", client_id="client-name-norm"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertTrue(result["interrupted"])
        self.assertIn("Нормализация названий:", result["question"])
        self.assertEqual(result["state"]["purchase_items"][0]["raw_name"], "Milk")
        self.assertEqual(result["state"]["purchase_items"][0]["name_normalization_source"], "llm")

    async def test_normalize_product_names_applies_llm_result_with_one_based_index(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.91,"comment":"items found"}',
                '{"store_name":"Store ABC","purchase_items":[{"name":"ШОК.БАТ.МАПС","quantity":1,"unit":"шт","unit_price":null,"price":"89.90"}],"receipt_total":"89.90","store_details":null,"additional_details":null}',
            ]
        )

        async def normalize_with_one_based_indices(messages, **kwargs):
            fast.plain_calls.append((messages, kwargs))
            user_message = messages[-1].content
            if isinstance(user_message, str) and "Items to normalize as JSON" in user_message:
                return AIMessage(
                    content=(
                        '{"items":[{"index":1,"normalized_name":"Шоколадный батончик MARS",'
                        '"confidence":0.91,"issue_types":["abbreviation","translit"],"changed":false}]}'
                    )
                )
            content = fast.responses.pop(0) if fast.responses else '{"probability":0.0,"comment":"no response"}'
            return AIMessage(content=content)

        fast.ainvoke_plain = normalize_with_one_based_indices

        envelope = MessageEnvelope(
            thread_id="thread-one-based-index",
            payload="Store ABC\nШОК.БАТ.МАПС 89.90",
            source=SourceContext(channel="cli", client_id="client-one-based-index"),
        )

        with patch("src.core.graph.nodes.normalize_product_names.ProductNameAliasStore") as store_cls:
            store = store_cls.return_value
            store.find = AsyncMock(return_value=None)
            result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        item = result["state"]["purchase_items"][0]
        self.assertEqual(item["raw_name"], "ШОК.БАТ.МАПС")
        self.assertEqual(item["name"], "Шоколадный батончик MARS")
        self.assertEqual(item["name_normalization_source"], "llm")
        self.assertIn("ШОК.БАТ.МАПС -> Шоколадный батончик MARS", result["question"])

    async def test_normalize_product_names_applies_qdrant_alias(self):
        fast = FakeLLMRuntime(
            [
                '{"probability":0.91,"comment":"items found"}',
                '{"store_name":"Store ABC","purchase_items":[{"name":"ШОК.БАТ.МАПС","quantity":1,"unit":"шт","unit_price":null,"price":"89.90"}],"receipt_total":"89.90","store_details":null,"additional_details":null}',
            ]
        )
        envelope = MessageEnvelope(
            thread_id="thread-qdrant-alias",
            payload="Store ABC\nШОК.БАТ.МАПС 89.90",
            source=SourceContext(channel="cli", client_id="client-qdrant-alias"),
        )
        alias_match = ProductNameAliasMatch(
            alias_id="alias-mars",
            score=1.0,
            match_type="exact",
            payload={
                "normalized_name": "Шоколадный батончик MARS",
                "issue_types": ["abbreviation", "translit"],
            },
        )

        with patch("src.core.graph.nodes.normalize_product_names.ProductNameAliasStore") as store_cls:
            store = store_cls.return_value
            store.find = AsyncMock(return_value=alias_match)
            result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        item = result["state"]["purchase_items"][0]
        self.assertEqual(item["raw_name"], "ШОК.БАТ.МАПС")
        self.assertEqual(item["name"], "Шоколадный батончик MARS")
        self.assertEqual(item["name_normalization_source"], "qdrant")
        self.assertIn("ШОК.БАТ.МАПС -> Шоколадный батончик MARS", result["question"])

    async def test_hitl_question_includes_expense_categories(self):
        fast = FakeLLMRuntime(['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-expense-categories",
            payload="Store ABC\nMilk 100\nBread 50",
            source=SourceContext(channel="cli", client_id="client-expense-categories"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertTrue(result["interrupted"])
        self.assertIn("Категории трат:", result["question"])
        self.assertIn("Milk -> Продукты (products", result["question"])
        self.assertEqual(result["state"]["purchase_items"][0]["expense_category_id"], "products")
        self.assertEqual(result["state"]["purchase_items"][0]["expense_category_name"], "Продукты")

    async def test_graph_runs_categorize_node_after_normalize(self):
        fast = FakeLLMRuntime(['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON])
        envelope = MessageEnvelope(
            thread_id="thread-categorize-node",
            payload="Store ABC\nMilk 100",
            source=SourceContext(channel="cli", client_id="client-categorize-node"),
        )

        result = await run_graph_once(envelope, fake_llm_registry(fast=fast))

        self.assertIn("[categorize_purchase_items]", "\n".join(result["state"]["history"]))
        categorize_calls = [call for call in fast.plain_calls if "Items to categorize as JSON" in call[0][-1].content]
        self.assertEqual(len(categorize_calls), 1)

    async def test_mixed_hitl_feedback_fans_out_in_order(self):
        structure_json = (
            '{"merchant_name":"Store ABC","structure_description":"corrected structure",'
            '"extraction_prompt":"extract items carefully","validation_rules":["keep totals out"],'
            '"ignore_rules":["discount lines"],"multi_line_item_rules":[],"confidence":0.91}'
        )
        parse_feedback_json = """{
  "tasks": [
    {"task_type":"structure_correction","raw_fragment":"структура чека немного не такая","item_index":null,"item_name_hint":null,"desired_value":null,"confidence":0.93,"ambiguous":false},
    {"task_type":"item_name_correction","raw_fragment":"товар 1 распознан неправильно","item_index":0,"item_name_hint":"товар 1","desired_value":"Milk","confidence":0.94,"ambiguous":false},
    {"task_type":"item_category_correction","raw_fragment":"товар 2 нужно отнести к другой категории","item_index":1,"item_name_hint":"товар 2","desired_value":"transport","confidence":0.95,"ambiguous":false}
  ]
}"""
        fast = FakeLLMRuntime(
            ['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON, parse_feedback_json, structure_json, RECEIPT_PARTS_JSON]
        )
        broker = InMemoryBroker()
        orchestrator = Orchestrator(broker)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "thread-hitl-mixed", "llm_registry": fake_llm_registry(fast=fast)}}
        envelope = MessageEnvelope(
            thread_id="thread-hitl-mixed",
            payload="Store ABC\nMilk 100\nBread 50",
            source=SourceContext(channel="cli", client_id="client-hitl-mixed"),
        )

        first = await orchestrator._run_graph(envelope, config)
        self.assertTrue(first["interrupted"])
        initial_calls = len(fast.plain_calls)

        second = await orchestrator._run_graph(
            MessageEnvelope(
                thread_id="thread-hitl-mixed",
                payload="структура чека немного не такая, товар 1 распознан неправильно, товар 2 нужно отнести к другой категории",
                source=envelope.source,
                is_resume=True,
            ),
            config,
        )

        self.assertTrue(second["interrupted"])
        replay_calls = fast.plain_calls[initial_calls:]
        self.assertEqual(len(replay_calls), 5)
        self.assertIn("Parse this HITL feedback", replay_calls[0][0][-1].content)
        self.assertIn("Receipt structure/rules JSON", replay_calls[2][0][-1].content)
        normalize_payload = json.loads(replay_calls[3][0][-1].content.split("Items to normalize as JSON:\n", 1)[1])
        categorize_payload = json.loads(replay_calls[4][0][-1].content.split("Items to categorize as JSON:\n", 1)[1])
        self.assertEqual(len(normalize_payload["items"]), 1)
        self.assertEqual(normalize_payload["items"][0]["index"], 0)
        self.assertEqual(len(categorize_payload["items"]), 1)
        self.assertEqual(categorize_payload["items"][0]["index"], 1)

    async def test_category_only_hitl_feedback_skips_structure_and_normalize(self):
        parse_feedback_json = """{
  "tasks": [
    {"task_type":"item_category_correction","raw_fragment":"товар 2: категория должна быть транспорт","item_index":1,"item_name_hint":"товар 2","desired_value":"transport","confidence":0.95,"ambiguous":false}
  ]
}"""
        fast = FakeLLMRuntime(['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON, parse_feedback_json])
        broker = InMemoryBroker()
        orchestrator = Orchestrator(broker)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "thread-hitl-category", "llm_registry": fake_llm_registry(fast=fast)}}
        envelope = MessageEnvelope(
            thread_id="thread-hitl-category",
            payload="Store ABC\nMilk 100\nBread 50",
            source=SourceContext(channel="cli", client_id="client-hitl-category"),
        )

        first = await orchestrator._run_graph(envelope, config)
        self.assertTrue(first["interrupted"])
        initial_calls = len(fast.plain_calls)

        second = await orchestrator._run_graph(
            MessageEnvelope(
                thread_id="thread-hitl-category",
                payload="товар 2: категория должна быть транспорт",
                source=envelope.source,
                is_resume=True,
            ),
            config,
        )

        self.assertTrue(second["interrupted"])
        replay_calls = fast.plain_calls[initial_calls:]
        self.assertEqual(len(replay_calls), 2)
        self.assertIn("Parse this HITL feedback", replay_calls[0][0][-1].content)
        self.assertIn("Items to categorize as JSON", replay_calls[1][0][-1].content)

    async def test_unresolved_hitl_feedback_returns_to_confirm(self):
        structure_json = (
            '{"merchant_name":"Store ABC","structure_description":"corrected structure",'
            '"extraction_prompt":"extract items carefully","validation_rules":["keep totals out"],'
            '"ignore_rules":["discount lines"],"multi_line_item_rules":[],"confidence":0.91}'
        )
        one_item_receipt = (
            '{"store_name":"Store ABC","purchase_items":['
            '{"name":"Milk","quantity":1,"unit":"шт","unit_price":null,"price":"100"}],'
            '"receipt_total":"100","store_details":null,"additional_details":null}'
        )
        parse_feedback_json = """{
  "tasks": [
    {"task_type":"structure_correction","raw_fragment":"структура чека немного не такая","item_index":null,"item_name_hint":null,"desired_value":null,"confidence":0.91,"ambiguous":false},
    {"task_type":"item_name_correction","raw_fragment":"товар 2 распознан неправильно","item_index":1,"item_name_hint":"товар 2","desired_value":"Bread","confidence":0.82,"ambiguous":false}
  ]
}"""
        fast = FakeLLMRuntime(
            ['{"probability":0.91,"comment":"items found"}', RECEIPT_PARTS_JSON, parse_feedback_json, structure_json, one_item_receipt]
        )
        broker = InMemoryBroker()
        orchestrator = Orchestrator(broker)
        orchestrator.graph = build_graph().compile(checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "thread-hitl-unresolved", "llm_registry": fake_llm_registry(fast=fast)}}
        envelope = MessageEnvelope(
            thread_id="thread-hitl-unresolved",
            payload="Store ABC\nMilk 100\nBread 50",
            source=SourceContext(channel="cli", client_id="client-hitl-unresolved"),
        )

        first = await orchestrator._run_graph(envelope, config)
        self.assertTrue(first["interrupted"])

        second = await orchestrator._run_graph(
            MessageEnvelope(
                thread_id="thread-hitl-unresolved",
                payload="структура чека немного не такая, товар 2 распознан неправильно",
                source=envelope.source,
                is_resume=True,
            ),
            config,
        )

        self.assertTrue(second["interrupted"])
        self.assertTrue(second["state"]["hitl_feedback_unresolved"])
        self.assertEqual(second["state"]["hitl_feedback_unresolved"][0]["resolution_error"], "item_index_out_of_range")


if __name__ == "__main__":
    unittest.main()
