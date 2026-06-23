import asyncio
import base64
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from config.settings import settings
from src.adapters.infrastructure.media_storage import MinIOMediaStorage
from src.core.domain.models import MediaAttachment, MessageEnvelope, SourceContext, StoredMediaRef


class MinIOMediaStorageTests(unittest.TestCase):
    def setUp(self):
        self.storage = MinIOMediaStorage()
        self.envelope = MessageEnvelope(
            thread_id="thread-storage",
            payload="comment",
            source=SourceContext(channel="cli", client_id="client-storage"),
            content_type="image",
            attachments=[
                MediaAttachment(
                    kind="image",
                    data_base64=base64.b64encode(b"fake-image").decode("ascii"),
                    mime_type="image/png",
                    filename="receipt image.png",
                )
            ],
        )

    def test_upload_attachment_success_returns_expected_ref(self):
        with (
            patch.object(settings, "minio_enabled", True),
            patch.object(settings, "minio_endpoint_url", "http://127.0.0.1:9000"),
            patch.object(settings, "minio_bucket", "receipt-media"),
            patch.object(settings, "minio_access_key", "minio"),
            patch.object(settings, "minio_secret_key", "minio123"),
            patch.object(self.storage, "_upload_sync", return_value=None),
        ):
            result = asyncio.run(self.storage.upload_attachment(self.envelope, self.envelope.attachments[0]))

        self.assertEqual(result.status, "uploaded")
        self.assertEqual(result.bucket, "receipt-media")
        self.assertTrue(result.object_key.endswith(".png"))
        self.assertEqual(result.content_type, "image/png")
        self.assertEqual(result.size_bytes, len(b"fake-image"))

    def test_invalid_base64_returns_failed_ref(self):
        attachment = MediaAttachment(
            kind="audio",
            data_base64="not-base64",
            mime_type="audio/mpeg",
            filename="voice.mp3",
        )
        result = asyncio.run(self.storage.upload_attachment(self.envelope, attachment))

        self.assertEqual(result.status, "failed")
        self.assertIn("invalid_base64", result.error)

    def test_filename_fallback_uses_mime_extension(self):
        attachment = MediaAttachment(
            kind="audio",
            data_base64=base64.b64encode(b"voice-bytes").decode("ascii"),
            mime_type="audio/mpeg",
            filename=None,
        )
        key = self.storage._build_object_key(self.envelope, attachment, datetime.now(UTC))

        self.assertTrue(key.endswith(".mp3"))

    def test_metadata_payload_serializes_refs(self):
        ref = StoredMediaRef(
            bucket="receipt-media",
            object_key="uploads/2026/06/15/thread/file.png",
            content_type="image/png",
            filename="file.png",
            size_bytes=12,
            uploaded_at="2026-06-15T10:00:00+00:00",
            status="uploaded",
            error=None,
        )
        payload = self.storage.metadata_payload([ref])

        self.assertIn(payload["enabled"], {True, False})
        self.assertEqual(len(payload["objects"]), 1)
