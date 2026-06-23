import asyncio
import base64
import mimetypes
import re
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config.settings import settings
from src.core.domain.models import MediaAttachment, MessageEnvelope, StoredMediaRef

_AUDIO_SUFFIXES = {".mp3", ".webm", ".ogg", ".wav", ".m4a", ".audio"}


def _fallback_suffix(attachment: MediaAttachment) -> str:
    if attachment.kind == "image":
        return ".img"
    if attachment.kind == "audio":
        return ".audio"
    return ".bin"


def _resolve_safe_filename(attachment: MediaAttachment) -> str:
    if attachment.filename:
        path = Path(attachment.filename)
        stem = path.stem or "attachment"
        suffix = path.suffix
    else:
        stem = f"{attachment.kind}-attachment"
        suffix = mimetypes.guess_extension(attachment.mime_type or "") or _fallback_suffix(attachment)

    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", stem).strip("-._") or "attachment"
    safe_suffix = suffix if suffix.startswith(".") else f".{suffix}" if suffix else ""
    return f"{safe_stem}{safe_suffix}"


class MinIOMediaStorage:
    """Persist original media attachments to MinIO-compatible object storage."""

    def __init__(self):
        self._bucket_ensured = False

    def enabled(self) -> bool:
        return bool(
            settings.minio_enabled
            and settings.minio_endpoint_url
            and settings.minio_bucket
            and settings.minio_access_key
            and settings.minio_secret_key
        )

    async def upload_attachments(self, envelope: MessageEnvelope) -> list[StoredMediaRef]:
        if not self.enabled():
            return []
        return await asyncio.gather(
            *(self.upload_attachment(envelope, attachment) for attachment in envelope.attachments)
        )

    async def upload_attachment(self, envelope: MessageEnvelope, attachment: MediaAttachment) -> StoredMediaRef:
        timestamp = datetime.now(UTC)
        try:
            raw_bytes = base64.b64decode(attachment.data_base64, validate=True)
        except Exception as exc:
            return self._failure_ref(envelope, attachment, timestamp, f"invalid_base64: {exc}")

        object_key = self._build_object_key(envelope, attachment, timestamp)
        try:
            await asyncio.to_thread(self._upload_sync, envelope, attachment, raw_bytes, object_key, timestamp)
        except Exception as exc:
            return self._failure_ref(
                envelope,
                attachment,
                timestamp,
                str(exc),
                object_key=object_key,
                size_bytes=len(raw_bytes),
            )

        print(
            f"[MinIO] Uploaded attachment: bucket={settings.minio_bucket}, key={object_key}, "
            f"thread_id={envelope.thread_id}, content_type={attachment.mime_type}"
        )
        return StoredMediaRef(
            bucket=settings.minio_bucket,
            object_key=object_key,
            content_type=attachment.mime_type,
            filename=attachment.filename,
            size_bytes=len(raw_bytes),
            uploaded_at=timestamp.isoformat(),
            status="uploaded",
            storage="minio",
            kind=attachment.kind,
        )

    def metadata_payload(self, refs: list[StoredMediaRef]) -> dict[str, Any]:
        return {"enabled": self.enabled(), "objects": [asdict(item) for item in refs]}

    def _upload_sync(
        self,
        envelope: MessageEnvelope,
        attachment: MediaAttachment,
        raw_bytes: bytes,
        object_key: str,
        timestamp: datetime,
    ) -> None:
        boto3 = self._import_boto3()
        client = boto3.client(
            "s3",
            endpoint_url=settings.minio_endpoint_url,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name=settings.minio_region,
            use_ssl=settings.minio_secure,
        )
        self._ensure_bucket(client)
        client.put_object(
            Bucket=settings.minio_bucket,
            Key=object_key,
            Body=raw_bytes,
            ContentType=attachment.mime_type,
            Metadata={
                "thread_id": envelope.thread_id,
                "channel": envelope.source.channel,
                "client_id": envelope.source.client_id,
                "content_type": attachment.kind,
                "uploaded_at": timestamp.isoformat(),
            },
        )

    def _ensure_bucket(self, client) -> None:
        if self._bucket_ensured:
            return
        try:
            client.head_bucket(Bucket=settings.minio_bucket)
        except Exception:
            create_kwargs: dict[str, Any] = {"Bucket": settings.minio_bucket}
            if settings.minio_region and settings.minio_region != "us-east-1":
                create_kwargs["CreateBucketConfiguration"] = {"LocationConstraint": settings.minio_region}
            client.create_bucket(**create_kwargs)
        self._bucket_ensured = True

    def _build_object_key(self, envelope: MessageEnvelope, attachment: MediaAttachment, timestamp: datetime) -> str:
        prefix = settings.minio_key_prefix.strip().strip("/")
        filename = self._resolved_filename(attachment)
        date_path = timestamp.strftime("%Y/%m/%d")
        parts = [part for part in (prefix, date_path, envelope.thread_id) if part]
        return "/".join(parts + [f"{uuid.uuid4()}-{filename}"])

    def _resolved_filename(self, attachment: MediaAttachment) -> str:
        return _resolve_safe_filename(attachment)

    def _failure_ref(
        self,
        envelope: MessageEnvelope,
        attachment: MediaAttachment,
        timestamp: datetime,
        error: str,
        *,
        object_key: str = "",
        size_bytes: int = 0,
    ) -> StoredMediaRef:
        print(
            f"[MinIO] Upload failed: thread_id={envelope.thread_id}, filename={attachment.filename or '-'}, "
            f"content_type={attachment.mime_type}, error={error}"
        )
        return StoredMediaRef(
            bucket=settings.minio_bucket,
            object_key=object_key,
            content_type=attachment.mime_type,
            filename=attachment.filename,
            size_bytes=size_bytes,
            uploaded_at=timestamp.isoformat(),
            status="failed",
            error=error[:500],
            storage="minio",
            kind=attachment.kind,
        )

    def fetch_bytes(self, bucket: str, object_key: str) -> bytes:
        boto3 = self._import_boto3()
        client = boto3.client(
            "s3",
            endpoint_url=settings.minio_endpoint_url,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name=settings.minio_region,
            use_ssl=settings.minio_secure,
        )
        response = client.get_object(Bucket=bucket, Key=object_key)
        return response["Body"].read()

    def _import_boto3(self):
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError("boto3 is not installed; cannot upload to MinIO.") from exc
        return boto3


class LocalMediaStorage:
    """Persist original media attachments to the local filesystem.

    Used as a fallback when MinIO is not configured, so the web UI can still
    show the original image / play the original audio.
    """

    def __init__(self, base_dir: str | None = None):
        self.base_dir = Path(base_dir or settings.media_local_dir)

    def enabled(self) -> bool:
        return True

    async def upload_attachments(self, envelope: MessageEnvelope) -> list[StoredMediaRef]:
        return await asyncio.gather(
            *(self.upload_attachment(envelope, attachment) for attachment in envelope.attachments)
        )

    async def upload_attachment(self, envelope: MessageEnvelope, attachment: MediaAttachment) -> StoredMediaRef:
        timestamp = datetime.now(UTC)
        try:
            raw_bytes = base64.b64decode(attachment.data_base64, validate=True)
        except Exception as exc:
            return StoredMediaRef(
                bucket="",
                object_key="",
                content_type=attachment.mime_type,
                filename=attachment.filename,
                size_bytes=0,
                uploaded_at=timestamp.isoformat(),
                status="failed",
                error=f"invalid_base64: {exc}"[:500],
                storage="local",
                kind=attachment.kind,
            )

        relative_key = self._build_relative_key(envelope, attachment, timestamp)
        target_path = self.base_dir / relative_key
        try:
            await asyncio.to_thread(self._write_sync, target_path, raw_bytes)
        except Exception as exc:
            return StoredMediaRef(
                bucket="",
                object_key=relative_key,
                content_type=attachment.mime_type,
                filename=attachment.filename,
                size_bytes=len(raw_bytes),
                uploaded_at=timestamp.isoformat(),
                status="failed",
                error=str(exc)[:500],
                storage="local",
                kind=attachment.kind,
            )

        print(f"[LocalMedia] Stored attachment: path={target_path}, thread_id={envelope.thread_id}")
        return StoredMediaRef(
            bucket="",
            object_key=relative_key,
            content_type=attachment.mime_type,
            filename=attachment.filename,
            size_bytes=len(raw_bytes),
            uploaded_at=timestamp.isoformat(),
            status="uploaded",
            storage="local",
            local_path=str(target_path.resolve()),
            kind=attachment.kind,
        )

    def metadata_payload(self, refs: list[StoredMediaRef]) -> dict[str, Any]:
        return {"enabled": True, "objects": [asdict(item) for item in refs]}

    def fetch_bytes(self, local_path: str) -> bytes:
        return Path(local_path).read_bytes()

    def resolve_path(self, local_path: str | None) -> str:
        if not local_path:
            raise FileNotFoundError("local_path is empty")
        path = Path(local_path)
        if not path.is_absolute():
            path = self.base_dir / path
        return str(path.resolve())

    def discover_by_thread_id(self, thread_id: str) -> list[dict[str, Any]]:
        if not thread_id:
            return []
        matches = sorted(self.base_dir.glob(f"**/{thread_id}/*"))
        discovered: list[dict[str, Any]] = []
        for path in matches:
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            kind = "audio" if suffix in _AUDIO_SUFFIXES else "image"
            mime_type = mimetypes.guess_type(path.name)[0] or (
                "audio/mpeg" if kind == "audio" else "application/octet-stream"
            )
            discovered.append(
                {
                    "kind": kind,
                    "content_type": mime_type,
                    "filename": path.name,
                    "storage": "local",
                    "bucket": "",
                    "object_key": str(path.relative_to(self.base_dir.resolve())),
                    "local_path": str(path.resolve()),
                    "size_bytes": path.stat().st_size,
                    "status": "uploaded",
                }
            )
        return discovered

    def _write_sync(self, target_path: Path, raw_bytes: bytes) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(raw_bytes)

    def _build_relative_key(self, envelope: MessageEnvelope, attachment: MediaAttachment, timestamp: datetime) -> str:
        filename = _resolve_safe_filename(attachment)
        date_path = timestamp.strftime("%Y/%m/%d")
        return "/".join([date_path, envelope.thread_id, f"{uuid.uuid4()}-{filename}"])


class MediaStore:
    """Facade choosing between MinIO and local filesystem for media persistence.

    Backend selection follows ``settings.media_storage_backend``:
    - ``minio``: always MinIO (no fallback).
    - ``local``: always local filesystem.
    - ``auto`` (default): MinIO when configured, otherwise local filesystem.
    """

    def __init__(self):
        self.minio = MinIOMediaStorage()
        self.local = LocalMediaStorage()

    def _active(self):
        backend = (settings.media_storage_backend or "auto").lower()
        if backend == "minio":
            return self.minio
        if backend == "local":
            return self.local
        return self.minio if self.minio.enabled() else self.local

    def enabled(self) -> bool:
        return self._active().enabled()

    async def upload_attachments(self, envelope: MessageEnvelope) -> list[StoredMediaRef]:
        return await self._active().upload_attachments(envelope)

    def metadata_payload(self, refs: list[StoredMediaRef]) -> dict[str, Any]:
        return {"enabled": self.enabled(), "objects": [asdict(item) for item in refs]}

    def fetch_bytes(self, ref) -> bytes:
        storage = getattr(ref, "storage", None) or ("local" if getattr(ref, "local_path", None) else "minio")
        if storage == "local":
            return self.local.fetch_bytes(self.local.resolve_path(getattr(ref, "local_path", None)))
        return self.minio.fetch_bytes(ref.bucket, ref.object_key)

    def discover_local_by_thread_id(self, thread_id: str) -> list[dict[str, Any]]:
        """Find locally stored originals for a LangGraph thread (used as DB backfill)."""
        return self.local.discover_by_thread_id(thread_id)
