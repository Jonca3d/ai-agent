import { useCallback, useEffect, useRef, useState } from "react";
import { blobToBase64 } from "../lib/files.js";

// Chat composer: text, image attachment (picker + drag-drop), microphone
// recording (MediaRecorder -> base64 audio for the AUDIO branch), and an HTML
// email-receipt upload.
export default function Composer({
  disabled,
  hitlActive,
  onSendText,
  onSendImage,
  onSendAudio,
  onSendEmail,
}) {
  const [text, setText] = useState("");
  const [image, setImage] = useState(null); // { dataBase64, mimeType, filename, preview }
  const [dragOver, setDragOver] = useState(false);
  const [recording, setRecording] = useState(false);
  const [recordError, setRecordError] = useState("");

  const fileInputRef = useRef(null);
  const emailInputRef = useRef(null);
  const recorderRef = useRef(null);
  const chunksRef = useRef([]);

  const attachImage = useCallback(async (file) => {
    if (!file) return;
    const dataBase64 = await blobToBase64(file);
    setImage({
      dataBase64,
      mimeType: file.type || "image/jpeg",
      filename: file.name || "receipt.jpg",
      preview: URL.createObjectURL(file),
    });
  }, []);

  const handleConfirmYes = useCallback(() => {
    if (disabled || recording || !hitlActive) return;
    onSendText("да");
    setText("");
  }, [disabled, recording, hitlActive, onSendText]);

  const handleSend = useCallback(() => {
    if (disabled) return;
    if (image) {
      onSendImage({
        dataBase64: image.dataBase64,
        mimeType: image.mimeType,
        filename: image.filename,
        comment: text.trim(),
      });
      setImage(null);
      setText("");
      return;
    }
    if (text.trim()) {
      onSendText(text.trim());
      setText("");
    }
  }, [disabled, image, text, onSendImage, onSendText]);

  const onKeyDown = (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleSend();
    }
  };

  const onDrop = useCallback(
    (event) => {
      event.preventDefault();
      setDragOver(false);
      if (hitlActive || disabled) return;
      const file = event.dataTransfer.files?.[0];
      if (file && file.type.startsWith("image/")) attachImage(file);
    },
    [attachImage, hitlActive, disabled]
  );

  const startRecording = useCallback(async () => {
    setRecordError("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "audio/ogg";
      const recorder = new MediaRecorder(stream, { mimeType });
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop());
        const blob = new Blob(chunksRef.current, { type: mimeType });
        const dataBase64 = await blobToBase64(blob);
        onSendAudio({
          dataBase64,
          mimeType,
          filename: `voice.${mimeType.includes("ogg") ? "ogg" : "webm"}`,
          comment: text.trim(),
        });
        setText("");
      };
      recorder.start();
      recorderRef.current = recorder;
      setRecording(true);
    } catch (err) {
      setRecordError("Нет доступа к микрофону");
    }
  }, [onSendAudio, text]);

  const stopRecording = useCallback(() => {
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    }
    setRecording(false);
  }, []);

  useEffect(() => {
    return () => {
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        recorderRef.current.stop();
      }
    };
  }, []);

  return (
    <div
      className={[
        "border-t border-slate-800 bg-slate-900/60 p-3 transition-colors",
        dragOver ? "ring-2 ring-brand-500/60 ring-inset" : "",
      ].join(" ")}
      onDragOver={(e) => {
        e.preventDefault();
        if (!hitlActive && !disabled) setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={onDrop}
    >
      {hitlActive && (
        <p className="mb-2 text-xs text-amber-400">
          Агент ждёт ответа: напишите «да» или опишите, что исправить.
        </p>
      )}

      {image && (
        <div className="mb-2 flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/70 p-2">
          <img src={image.preview} alt="preview" className="h-12 w-12 rounded object-cover" />
          <span className="flex-1 truncate text-sm text-slate-300">{image.filename}</span>
          <button
            className="text-slate-400 hover:text-rose-400"
            onClick={() => setImage(null)}
            title="Убрать"
          >
            ✕
          </button>
        </div>
      )}

      {recordError && <p className="mb-2 text-xs text-rose-400">{recordError}</p>}

      <div className="flex items-end gap-2">
        <div className="flex gap-1">
          <IconButton
            title="Прикрепить изображение"
            disabled={hitlActive || disabled || recording}
            onClick={() => fileInputRef.current?.click()}
          >
            🖼️
          </IconButton>
          <IconButton
            title="Загрузить HTML-чек (email)"
            disabled={hitlActive || disabled || recording}
            onClick={() => emailInputRef.current?.click()}
          >
            ✉️
          </IconButton>
          <IconButton
            title={recording ? "Остановить запись" : "Записать голос"}
            active={recording}
            disabled={hitlActive || disabled}
            onClick={recording ? stopRecording : startRecording}
          >
            {recording ? "⏹️" : "🎤"}
          </IconButton>
        </div>

        <textarea
          rows={1}
          value={text}
          disabled={disabled || recording}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={recording ? "Идёт запись…" : "Сообщение, текст чека или комментарий…"}
          className="max-h-32 min-h-[44px] flex-1 resize-none rounded-xl border border-slate-700 bg-slate-950/60 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-brand-500 focus:outline-none focus:ring-1 focus:ring-brand-500 disabled:opacity-50"
        />

        <button
          onClick={handleSend}
          disabled={disabled || recording || (!text.trim() && !image)}
          className="h-11 shrink-0 rounded-xl bg-brand-600 px-4 text-sm font-medium text-white transition hover:bg-brand-500 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Отправить
        </button>

        {hitlActive && (
          <button
            type="button"
            onClick={handleConfirmYes}
            disabled={disabled || recording}
            className="h-11 shrink-0 rounded-xl border border-emerald-500/50 bg-emerald-600/20 px-4 text-sm font-medium text-emerald-200 transition hover:border-emerald-400 hover:bg-emerald-500/30 disabled:cursor-not-allowed disabled:opacity-40"
            title="Подтвердить разбор без правок"
          >
            Ответить «Да»
          </button>
        )}
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={(e) => {
          attachImage(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      <input
        ref={emailInputRef}
        type="file"
        accept=".html,.htm,text/html"
        className="hidden"
        onChange={async (e) => {
          const file = e.target.files?.[0];
          if (file) onSendEmail(await file.text());
          e.target.value = "";
        }}
      />
    </div>
  );
}

function IconButton({ children, onClick, title, disabled, active }) {
  return (
    <button
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={[
        "flex h-11 w-11 items-center justify-center rounded-xl border text-lg transition",
        active
          ? "border-rose-500 bg-rose-500/20 text-rose-300 animate-pulse-glow"
          : "border-slate-700 bg-slate-800/60 text-slate-300 hover:border-brand-500 hover:text-brand-300",
        disabled ? "cursor-not-allowed opacity-40" : "",
      ].join(" ")}
    >
      {children}
    </button>
  );
}
