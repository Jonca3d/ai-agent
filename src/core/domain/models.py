from dataclasses import dataclass, field
from typing import Any, Literal, Optional


ContentType = Literal["text", "image", "audio"]


@dataclass
class SourceContext:
    """Source context used to route responses back to an adapter."""

    channel: Literal["cli", "telegram", "email", "api", "web"]
    client_id: str


@dataclass
class MediaAttachment:
    """Binary payload carried through text transports as base64."""

    kind: ContentType
    data_base64: str
    mime_type: str
    filename: Optional[str] = None


@dataclass
class StoredMediaRef:
    bucket: str
    object_key: str
    content_type: str
    filename: Optional[str]
    size_bytes: int
    uploaded_at: str
    status: Literal["uploaded", "failed", "skipped"]
    error: Optional[str] = None
    storage: Literal["minio", "local"] = "minio"
    local_path: Optional[str] = None
    kind: Optional[ContentType] = None


@dataclass
class MessageEnvelope:
    """Common message envelope for all adapters."""

    thread_id: str
    payload: str
    source: SourceContext
    content_type: ContentType = "text"
    attachments: list[MediaAttachment] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    is_resume: bool = False
    reset_thread: bool = False
    hitl_session_id: Optional[str] = None
