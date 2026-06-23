import base64
import json
import mimetypes
import queue
import socket
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from config.settings import settings


SCENARIOS = ("only_text", "img_and_text", "only_img", "audio")


class SocketUIClient:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("AI Agent Test Client")
        self.sock: socket.socket | None = None
        self.incoming: queue.Queue[dict] = queue.Queue()
        self.selected_file = tk.StringVar()
        self.scenario = tk.StringVar(value="only_text")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self._process_incoming)

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=12)
        main.grid(row=0, column=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        ttk.Label(main, text="Scenario").grid(row=0, column=0, sticky="w")
        scenario_box = ttk.Combobox(main, textvariable=self.scenario, values=SCENARIOS, state="readonly", width=18)
        scenario_box.grid(row=0, column=1, sticky="w", padx=(8, 0))
        scenario_box.bind("<<ComboboxSelected>>", lambda _event: self._sync_controls())

        self.connect_button = ttk.Button(main, text="Connect", command=self.connect)
        self.connect_button.grid(row=0, column=2, sticky="e", padx=(8, 0))

        ttk.Label(main, text="Message / comment").grid(row=1, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self.text_input = scrolledtext.ScrolledText(main, height=5, width=72)
        self.text_input.grid(row=2, column=0, columnspan=3, sticky="ew")

        self.file_label = ttk.Label(main, text="File")
        self.file_label.grid(row=3, column=0, sticky="w", pady=(10, 0))
        self.file_entry = ttk.Entry(main, textvariable=self.selected_file)
        self.file_entry.grid(row=3, column=1, sticky="ew", pady=(10, 0), padx=(8, 8))
        self.file_button = ttk.Button(main, text="Browse", command=self.browse_file)
        self.file_button.grid(row=3, column=2, sticky="e", pady=(10, 0))

        self.send_button = ttk.Button(main, text="Send", command=self.send_current)
        self.send_button.grid(row=4, column=2, sticky="e", pady=(12, 0))

        ttk.Label(main, text="Dialog").grid(row=5, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self.dialog = scrolledtext.ScrolledText(main, height=18, width=72, state="disabled")
        self.dialog.grid(row=6, column=0, columnspan=3, sticky="nsew")

        main.columnconfigure(1, weight=1)
        main.rowconfigure(6, weight=1)
        self._sync_controls()

    def _sync_controls(self):
        needs_file = self.scenario.get() in {"img_and_text", "only_img", "audio"}
        state = "normal" if needs_file else "disabled"
        self.file_entry.configure(state=state)
        self.file_button.configure(state=state)
        self.file_label.configure(state=state)

        if self.scenario.get() == "only_img":
            self.text_input.configure(height=3)
        else:
            self.text_input.configure(height=5)

    def connect(self):
        if self.sock is not None:
            return

        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.connect((settings.cli_host, settings.cli_port))
            self._send_line({"protocol": "json-v1", "client": "tkinter-ui"})
        except OSError as exc:
            self.sock = None
            messagebox.showerror("Connection error", str(exc))
            return

        self.connect_button.configure(state="disabled")
        self._append_dialog("system", f"Connected to {settings.cli_host}:{settings.cli_port}")
        threading.Thread(target=self._receive_loop, daemon=True).start()

    def browse_file(self):
        path = filedialog.askopenfilename()
        if path:
            self.selected_file.set(path)

    def send_current(self):
        if self.sock is None:
            self.connect()
            if self.sock is None:
                return

        try:
            payload = self._build_payload()
            self._send_line(payload)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Send error", str(exc))
            return

        self._append_dialog("user", self._dialog_preview(payload))

    def _build_payload(self) -> dict:
        scenario = self.scenario.get()
        text = self.text_input.get("1.0", "end").strip()

        if scenario == "only_text":
            if not text:
                raise ValueError("Text is required.")
            return {"content_type": "text", "message": text}

        if scenario in {"img_and_text", "only_img"}:
            return self._build_media_payload(
                content_type="image",
                data_key="image_base64",
                comment=text if scenario == "img_and_text" else "",
            )

        return self._build_media_payload(content_type="audio", data_key="audio_base64", comment=text)

    def _build_media_payload(self, *, content_type: str, data_key: str, comment: str) -> dict:
        file_path = Path(self.selected_file.get())
        if not file_path.is_file():
            raise ValueError("Select an existing file.")

        mime_type = mimetypes.guess_type(file_path.name)[0] or (
            "image/jpeg" if content_type == "image" else "audio/mpeg"
        )
        return {
            "content_type": content_type,
            "comment": comment,
            data_key: base64.b64encode(file_path.read_bytes()).decode("ascii"),
            "mime_type": mime_type,
            "filename": file_path.name,
            "metadata": {"scenario": self.scenario.get(), "client": "tkinter-ui"},
        }

    def _send_line(self, payload: dict):
        if self.sock is None:
            raise OSError("Socket is not connected.")
        self.sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))

    def _receive_loop(self):
        assert self.sock is not None
        buffer = b""
        while True:
            try:
                chunk = self.sock.recv(4096)
            except OSError as exc:
                self.incoming.put({"event": "error", "message": str(exc)})
                break
            if not chunk:
                self.incoming.put({"event": "system", "message": "Disconnected."})
                break

            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                self.incoming.put(self._parse_server_line(line.decode("utf-8")))

    def _parse_server_line(self, line: str) -> dict:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return {"event": "message", "message": line}
        return event if isinstance(event, dict) else {"event": "message", "message": line}

    def _process_incoming(self):
        while True:
            try:
                event = self.incoming.get_nowait()
            except queue.Empty:
                break

            event_type = event.get("event", "message")
            message = str(event.get("message", ""))

            if event_type == "debug":
                self._append_dialog("debug", json.dumps(event.get("debug", {}), ensure_ascii=False, indent=2))
            else:
                self._append_dialog("server", message)

            if event_type == "hitl":
                self._open_hitl_dialog(message, event.get("hitl_session_id"))
            elif event_type == "error":
                messagebox.showerror("Socket error", message)

        self.root.after(100, self._process_incoming)

    def _open_hitl_dialog(self, question: str, hitl_session_id: str | None):
        dialog = tk.Toplevel(self.root)
        dialog.title("HITL question")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.geometry("720x560")
        dialog.minsize(520, 360)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(0, weight=1)

        frame = ttk.Frame(dialog, padding=12)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        ttk.Label(frame, text="Server question").grid(row=0, column=0, sticky="w")
        question_view = scrolledtext.ScrolledText(frame, height=18, width=84, wrap="word")
        question_view.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        question_view.insert("1.0", question)
        question_view.configure(state="disabled")

        ttk.Label(frame, text="Answer").grid(row=2, column=0, sticky="w", pady=(10, 0))
        answer = scrolledtext.ScrolledText(frame, height=5, width=56)
        answer.grid(row=3, column=0, sticky="ew", pady=(4, 0))

        def submit():
            text = answer.get("1.0", "end").strip()
            if not text:
                messagebox.showwarning("Empty answer", "Enter an answer.")
                return
            self._send_line({"content_type": "text", "message": text, "hitl_session_id": hitl_session_id})
            self._append_dialog("user", text)
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, column=0, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="Send", command=submit).grid(row=0, column=0)
        answer.focus_set()

    def _append_dialog(self, role: str, message: str):
        self.dialog.configure(state="normal")
        self.dialog.insert("end", f"{'-' * 72}\n{role}: {message}\n\n")
        self.dialog.configure(state="disabled")
        self.dialog.see("end")

    def _dialog_preview(self, payload: dict) -> str:
        content_type = payload.get("content_type", "text")
        if content_type == "text":
            return str(payload.get("message", ""))
        filename = payload.get("filename", "")
        comment = payload.get("comment", "")
        return f"{content_type}: {filename}" + (f" | {comment}" if comment else "")

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.root.destroy()


def main():
    root = tk.Tk()
    root.minsize(760, 560)
    SocketUIClient(root)
    root.mainloop()


if __name__ == "__main__":
    main()
