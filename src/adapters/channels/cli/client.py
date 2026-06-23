"""
Run separately from the server:
python -m src.adapters.channels.cli.client

Supported input:
- plain text: any line
- image with comment: /image C:\path\receipt.jpg optional comment
- audio with comment: /audio C:\path\voice.mp3 optional comment
"""

import base64
import json
import mimetypes
import shlex
import socket
import threading
from pathlib import Path

from config.settings import settings


def receive_messages(sock: socket.socket):
    """Read server responses."""
    while True:
        try:
            data = sock.recv(4096)
            if not data:
                break
            print(data.decode("utf-8"), end="", flush=True)
        except Exception:
            break


def build_outbound_message(raw_message: str) -> str:
    if raw_message.startswith("/image "):
        return _build_media_message(raw_message, command="/image", content_type="image", data_key="image_base64")
    if raw_message.startswith("/audio "):
        return _build_media_message(raw_message, command="/audio", content_type="audio", data_key="audio_base64")
    return raw_message


def _build_media_message(raw_message: str, *, command: str, content_type: str, data_key: str) -> str:
    parts = shlex.split(raw_message, posix=False)
    if len(parts) < 2:
        raise ValueError(f"Usage: {command} <file_path> [comment]")

    file_path = Path(parts[1].strip("\"'")).expanduser()
    if not file_path.is_file():
        raise ValueError(f"File not found: {file_path}")

    comment = " ".join(parts[2:]).strip()
    mime_type = mimetypes.guess_type(file_path.name)[0] or _default_mime_type(content_type)
    payload = {
        "content_type": content_type,
        "comment": comment,
        data_key: base64.b64encode(file_path.read_bytes()).decode("ascii"),
        "mime_type": mime_type,
        "filename": file_path.name,
    }
    return json.dumps(payload, ensure_ascii=False)


def _default_mime_type(content_type: str) -> str:
    return "image/jpeg" if content_type == "image" else "audio/mpeg"


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.connect((settings.cli_host, settings.cli_port))
        print(f"Connected to {settings.cli_host}:{settings.cli_port}")
        print("Enter text, /image <file> [comment], or /audio <file> [comment]. Ctrl+C exits.")

        recv_thread = threading.Thread(target=receive_messages, args=(sock,), daemon=True)
        recv_thread.start()

        while True:
            raw_message = input()
            try:
                outbound_message = build_outbound_message(raw_message)
            except ValueError as exc:
                print(f"[Client] {exc}")
                continue
            sock.sendall((outbound_message + "\n").encode("utf-8"))
    except KeyboardInterrupt:
        print("\nExit.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
