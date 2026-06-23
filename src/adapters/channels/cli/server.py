import asyncio
import base64
import json
import uuid
from dataclasses import dataclass
from typing import Optional

from config.settings import settings
from src.adapters.infrastructure.broker import InMemoryBroker
from src.core.domain.models import ContentType, MediaAttachment, MessageEnvelope, SourceContext


@dataclass
class SessionState:
    """Per-client session state for transport coordination."""

    thread_id: str
    current_hitl_id: Optional[str] = None
    is_processing: bool = False
    response_protocol: str = "text"


@dataclass(frozen=True)
class ParsedClientMessage:
    payload: str
    content_type: ContentType = "text"
    attachments: tuple[MediaAttachment, ...] = ()
    metadata: dict | None = None
    hitl_session_id: Optional[str] = None
    protocol: Optional[str] = None


class CLISocketServer:
    """TCP server for the CLI transport."""

    def __init__(self, broker: InMemoryBroker):
        self.broker = broker
        self.clients: dict[str, tuple[asyncio.StreamReader, asyncio.StreamWriter]] = {}
        self.sessions: dict[str, SessionState] = {}

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        client_id = str(uuid.uuid4())
        session = SessionState(thread_id=str(uuid.uuid4()))
        self.clients[client_id] = (reader, writer)
        self.sessions[client_id] = session

        addr = writer.get_extra_info("peername")
        print(f"[CLI] Client connected: {addr}, thread_id={session.thread_id}")

        try:
            while True:
                data = await reader.readline()
                if not data:
                    break

                try:
                    parsed = self._parse_client_message(data)
                except ValueError as exc:
                    await self.send_to_client(client_id, f"[Server] {exc}")
                    continue

                if not parsed.payload and not parsed.attachments:
                    if parsed.protocol:
                        session = self.sessions[client_id]
                        session.response_protocol = parsed.protocol
                        print(f"[CLI] Client {client_id} switched response protocol to {parsed.protocol}")
                    continue

                session = self.sessions[client_id]

                if session.is_processing:
                    print(f"[CLI] Client {client_id} already has an active request.")
                    await self.send_to_client(client_id, "[Server] Подождите, предыдущий запрос еще в обработке.")
                    continue

                is_resume = session.current_hitl_id is not None
                hitl_id = session.current_hitl_id

                if is_resume and parsed.hitl_session_id and parsed.hitl_session_id != hitl_id:
                    print(
                        f"[CLI] Rejected stale HITL id from client {client_id}: "
                        f"got {parsed.hitl_session_id}, expected {hitl_id}"
                    )
                    await self.send_to_client(
                        client_id,
                        "[Server] Ответ относится к устаревшему или неизвестному HITL-запросу.",
                    )
                    continue

                if is_resume:
                    print(f"[CLI] RESUME for HITL {hitl_id} from client {client_id}")
                    session.current_hitl_id = None
                else:
                    print(f"[CLI] New {parsed.content_type} message from {client_id}")

                session.is_processing = True
                envelope = MessageEnvelope(
                    thread_id=session.thread_id,
                    payload=parsed.payload,
                    source=SourceContext(channel="cli", client_id=client_id),
                    content_type=parsed.content_type,
                    attachments=list(parsed.attachments),
                    metadata=parsed.metadata or {},
                    is_resume=is_resume,
                    hitl_session_id=hitl_id if is_resume else None,
                )

                try:
                    await self.broker.publish_input(envelope)
                except Exception:
                    session.is_processing = False
                    if is_resume:
                        session.current_hitl_id = hitl_id
                    raise

        except asyncio.CancelledError:
            pass
        finally:
            self.clients.pop(client_id, None)
            self.sessions.pop(client_id, None)
            writer.close()
            await writer.wait_closed()
            print(f"[CLI] Client {client_id} disconnected.")

    def _parse_client_message(self, raw_data: bytes) -> ParsedClientMessage:
        message = raw_data.decode("utf-8").strip()
        if not message:
            return ParsedClientMessage(payload="")

        if not message.startswith("{"):
            return ParsedClientMessage(payload=message)

        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            return ParsedClientMessage(payload=message)

        if not isinstance(payload, dict):
            raise ValueError("Ожидался JSON-объект.")

        protocol = payload.get("protocol")
        if protocol:
            return ParsedClientMessage(payload="", protocol=str(protocol).strip())

        content_type = str(payload.get("content_type", payload.get("type", "text"))).strip().lower()
        if content_type not in {"text", "image", "audio"}:
            raise ValueError("content_type должен быть text, image или audio.")

        hitl_session_id = payload.get("hitl_session_id")
        if hitl_session_id is not None:
            hitl_session_id = str(hitl_session_id).strip() or None

        if content_type == "text":
            return ParsedClientMessage(
                payload=str(payload.get("message", payload.get("text", ""))).strip(),
                content_type="text",
                metadata=_metadata_from_payload(payload),
                hitl_session_id=hitl_session_id,
            )

        if content_type == "image":
            attachment = self._parse_base64_attachment(
                payload=payload,
                kind="image",
                data_keys=("image_base64", "data_base64", "data"),
                default_mime_type="image/jpeg",
            )
            return ParsedClientMessage(
                payload=str(payload.get("comment", payload.get("message", payload.get("text", "")))).strip(),
                content_type="image",
                attachments=(attachment,),
                metadata=_metadata_from_payload(payload),
                hitl_session_id=hitl_session_id,
            )

        attachment = self._parse_base64_attachment(
            payload=payload,
            kind="audio",
            data_keys=("audio_base64", "data_base64", "data"),
            default_mime_type="audio/mpeg",
        )
        return ParsedClientMessage(
            payload=str(payload.get("comment", payload.get("message", payload.get("text", "")))).strip(),
            content_type="audio",
            attachments=(attachment,),
            metadata=_metadata_from_payload(payload),
            hitl_session_id=hitl_session_id,
        )

    def _parse_base64_attachment(
        self,
        *,
        payload: dict,
        kind: ContentType,
        data_keys: tuple[str, ...],
        default_mime_type: str,
    ) -> MediaAttachment:
        data_base64 = next((payload.get(key) for key in data_keys if payload.get(key)), None)
        if not isinstance(data_base64, str) or not data_base64.strip():
            raise ValueError(f"Для content_type={kind} нужно передать base64 данные.")

        normalized_base64 = data_base64.strip()
        if normalized_base64.startswith("data:") and "," in normalized_base64:
            normalized_base64 = normalized_base64.split(",", 1)[1]

        try:
            base64.b64decode(normalized_base64, validate=True)
        except Exception as exc:
            raise ValueError("Некорректные base64 данные вложения.") from exc

        return MediaAttachment(
            kind=kind,
            data_base64=normalized_base64,
            mime_type=str(payload.get("mime_type", default_mime_type)).strip() or default_mime_type,
            filename=str(payload["filename"]).strip() if payload.get("filename") else None,
        )

    async def send_to_client(self, client_id: str, message: str) -> bool:
        """Send a transport message to a specific CLI client."""
        if client_id not in self.clients:
            return False

        _, writer = self.clients[client_id]
        try:
            writer.write((message + "\n").encode("utf-8"))
            await writer.drain()
            return True
        except (ConnectionError, OSError) as exc:
            print(f"[CLI] Failed to send message to client {client_id}: {exc}")
            return False

    async def send_output_to_client(self, envelope: MessageEnvelope) -> bool:
        client_id = envelope.source.client_id
        session = self.sessions.get(client_id)
        if session is not None and session.response_protocol == "json-v1":
            event = envelope.metadata.get("event") or ("final" if envelope.reset_thread else "hitl")
            payload = {
                "event": event,
                "message": envelope.payload,
                "reset_thread": envelope.reset_thread,
                "hitl_session_id": envelope.hitl_session_id,
            }
            if event == "debug":
                payload["debug"] = envelope.metadata.get("debug", {})
            return await self.send_to_client(client_id, json.dumps(payload, ensure_ascii=False))

        if envelope.metadata.get("event") == "debug":
            debug_payload = envelope.metadata.get("debug", {})
            return await self.send_to_client(client_id, f"[DEBUG] {json.dumps(debug_payload, ensure_ascii=False)}")

        return await self.send_to_client(client_id, envelope.payload)

    async def set_hitl_waiting(self, client_id: str, hitl_session_id: str):
        """Mark the session as waiting for a specific HITL response."""
        if client_id in self.sessions:
            session = self.sessions[client_id]
            session.current_hitl_id = hitl_session_id
            session.is_processing = False
            print(f"[CLI] Client {client_id} is waiting for HITL {hitl_session_id}")

    async def reset_session(self, client_id: str):
        """Reset the session after the graph finishes."""
        if client_id in self.sessions:
            session = self.sessions[client_id]
            session.thread_id = str(uuid.uuid4())
            session.current_hitl_id = None
            session.is_processing = False
            print(f"[CLI] Session reset for client {client_id}, new thread_id={session.thread_id}")

    async def start(self):
        server = await asyncio.start_server(
            self.handle_client,
            settings.cli_host,
            settings.cli_port,
            limit=settings.cli_max_frame_bytes,
        )
        print(f"[CLI] Server listening on {settings.cli_host}:{settings.cli_port}")
        async with server:
            await server.serve_forever()


def _metadata_from_payload(payload: dict) -> dict:
    metadata = payload.get("metadata", {})
    return metadata if isinstance(metadata, dict) else {}
