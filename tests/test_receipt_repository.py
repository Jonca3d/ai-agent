import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from src.adapters.infrastructure.media_storage import MediaStore
from src.adapters.infrastructure.orm import Receipt, ReceiptItem
from src.adapters.infrastructure.receipt_repository import (
    ReceiptRepository,
    parse_purchase_datetime,
)
from src.core.domain.models import MessageEnvelope, SourceContext
from src.core.services.orchestrator import Orchestrator
from src.adapters.infrastructure.broker import InMemoryBroker


class ParseDatetimeTests(unittest.TestCase):
    def test_iso(self):
        self.assertEqual(
            parse_purchase_datetime("2026-06-21T14:30:00"),
            datetime(2026, 6, 21, 14, 30, 0),
        )

    def test_ru_format(self):
        self.assertEqual(parse_purchase_datetime("21.06.2026 14:30"), datetime(2026, 6, 21, 14, 30))

    def test_date_only(self):
        self.assertEqual(parse_purchase_datetime("2026-06-21"), datetime(2026, 6, 21, 0, 0))

    def test_empty_and_garbage(self):
        self.assertIsNone(parse_purchase_datetime(""))
        self.assertIsNone(parse_purchase_datetime(None))
        self.assertIsNone(parse_purchase_datetime("вчера вечером"))


class RecomputeSumTests(unittest.TestCase):
    def setUp(self):
        self.repo = ReceiptRepository()

    def test_sum_matches_true(self):
        receipt = Receipt(receipt_total="100.00")
        receipt.items = [
            ReceiptItem(name="a", price="60.00"),
            ReceiptItem(name="b", price="40.00"),
        ]
        self.repo._recompute_sum(receipt)
        self.assertTrue(receipt.sum_matches)
        self.assertEqual(receipt.sum_validation["calculated_total"], "100.00")

    def test_sum_matches_false_after_edit(self):
        receipt = Receipt(receipt_total="100.00")
        receipt.items = [
            ReceiptItem(name="a", price="60.00"),
            ReceiptItem(name="b", price="30.00"),
        ]
        self.repo._recompute_sum(receipt)
        self.assertFalse(receipt.sum_matches)


class ItemAndMediaBuildersTests(unittest.TestCase):
    def setUp(self):
        self.repo = ReceiptRepository()
        self.envelope = MessageEnvelope(
            thread_id="t-1",
            payload="",
            source=SourceContext(channel="web", client_id="c-1"),
            content_type="image",
        )

    def test_item_from_dict_parses_quantity(self):
        item = self.repo._item_from_dict(
            2, {"name": "Хлеб", "raw_name": "хлеб", "price": "49.90", "quantity": "2"}
        )
        self.assertEqual(item.position, 2)
        self.assertEqual(item.name, "Хлеб")
        self.assertEqual(item.quantity, 2.0)
        self.assertEqual(item.price, "49.90")

    def test_media_from_metadata_sets_ocr_for_image(self):
        metadata = {
            "media_storage": {
                "objects": [
                    {
                        "kind": "image",
                        "content_type": "image/png",
                        "storage": "local",
                        "object_key": "k",
                        "local_path": "/tmp/x.png",
                    }
                ]
            }
        }
        media = self.repo._media_from_metadata(metadata, self.envelope, "OCR TEXT")
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0].kind, "image")
        self.assertEqual(media[0].ocr_text, "OCR TEXT")
        self.assertIsNone(media[0].transcript)

    def test_media_from_metadata_email_html_fallback(self):
        envelope = MessageEnvelope(
            thread_id="t-2",
            payload="text",
            source=SourceContext(channel="web", client_id="c-2"),
            content_type="text",
            metadata={"email_html": "<p>hi</p>"},
        )
        media = self.repo._media_from_metadata({}, envelope, "")
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0].kind, "email_html")
        self.assertEqual(media[0].html_content, "<p>hi</p>")

    def test_media_from_discovered_local_file_when_metadata_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            thread_id = "thread-discover"
            target_dir = Path(tmp) / "2026" / "06" / "21" / thread_id
            target_dir.mkdir(parents=True)
            image_path = target_dir / "receipt.webp"
            image_path.write_bytes(b"webp-bytes")

            store = MediaStore()
            store.local.base_dir = Path(tmp)
            repo = ReceiptRepository(media_store=store)
            envelope = MessageEnvelope(
                thread_id=thread_id,
                payload="",
                source=SourceContext(channel="web", client_id="c-3"),
                content_type="image",
            )
            media = repo._media_from_metadata({}, envelope, "OCR from image")
            self.assertEqual(len(media), 1)
            self.assertEqual(media[0].kind, "image")
            self.assertEqual(media[0].ocr_text, "OCR from image")
            self.assertTrue(Path(media[0].local_path).exists())


class OrchestratorMediaCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_media_metadata_reuses_cached_upload_on_hitl_resume(self):
        orchestrator = Orchestrator(InMemoryBroker())
        envelope = MessageEnvelope(
            thread_id="thread-hitl-media",
            payload="да",
            source=SourceContext(channel="web", client_id="client-1"),
            content_type="text",
            is_resume=True,
        )
        cached = {
            "media_storage": {
                "objects": [
                    {
                        "kind": "image",
                        "content_type": "image/webp",
                        "storage": "local",
                        "local_path": "data/media/receipt.webp",
                        "status": "uploaded",
                    }
                ]
            }
        }
        orchestrator._thread_media_metadata[envelope.thread_id] = cached
        resolved = await orchestrator._resolve_media_metadata(envelope, None)
        self.assertEqual(resolved, cached)


if __name__ == "__main__":
    unittest.main()
