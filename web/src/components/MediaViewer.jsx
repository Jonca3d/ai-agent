import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";

// Renders the original payload for a receipt: image (+ OCR text), audio player,
// or the HTML email receipt inside a sandboxed iframe.
export default function MediaViewer({ media, sourceText, contentType, receiptId }) {
  if (!media || media.length === 0) {
    if (contentType === "image" && receiptId) {
      return (
        <MediaItem
          item={{
            kind: "image",
            url: `/api/receipts/${receiptId}/original`,
            ocr_text: sourceText,
          }}
        />
      );
    }
    if (!sourceText) return null;
    return (
      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
          Исходный текст
        </h4>
        <pre className="max-h-48 overflow-auto rounded-lg border border-slate-700 bg-slate-950/60 p-3 text-xs text-slate-300 whitespace-pre-wrap">
          {sourceText}
        </pre>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {media.map((item, index) => (
        <MediaItem key={item.id || item.url || String(index)} item={item} />
      ))}
    </div>
  );
}

function MediaItem({ item }) {
  const [showOcr, setShowOcr] = useState(true);
  const [imageError, setImageError] = useState(false);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const url = item.url || (item.id ? api.mediaUrl(item.id) : null);

  const closeLightbox = useCallback(() => setLightboxOpen(false), []);

  useEffect(() => {
    if (!lightboxOpen) return undefined;
    const onKeyDown = (event) => {
      if (event.key === "Escape") closeLightbox();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightboxOpen, closeLightbox]);

  if (item.kind === "image") {
    return (
      <div>
        <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
          Оригинал изображения
        </h4>
        <div className="overflow-hidden rounded-lg border border-slate-700 bg-slate-950/40">
          {url && !imageError ? (
            <button
              type="button"
              onClick={() => setLightboxOpen(true)}
              className="group block w-full cursor-zoom-in text-left"
              title="Нажмите для увеличения"
            >
              <img
                src={url}
                alt={item.filename || "receipt"}
                className="max-h-[min(420px,50vh)] w-full object-contain transition group-hover:brightness-110"
                onError={() => setImageError(true)}
              />
              <p className="border-t border-slate-800 px-3 py-1.5 text-center text-[11px] text-slate-500 group-hover:text-slate-400">
                Нажмите для увеличения
              </p>
            </button>
          ) : (
            <p className="p-4 text-sm text-rose-300">
              Не удалось загрузить изображение. Файл мог быть удалён с диска.
            </p>
          )}
        </div>

        {lightboxOpen && url && !imageError && (
          <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/90 p-4 backdrop-blur-sm"
            onClick={closeLightbox}
            role="dialog"
            aria-modal="true"
            aria-label="Увеличенное изображение чека"
          >
            <button
              type="button"
              onClick={closeLightbox}
              className="absolute right-4 top-4 rounded-lg border border-slate-600 bg-slate-800/80 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700"
            >
              Закрыть
            </button>
            <img
              src={url}
              alt={item.filename || "receipt"}
              className="max-h-[92vh] max-w-[min(96vw,1200px)] object-contain shadow-2xl"
              onClick={(event) => event.stopPropagation()}
            />
          </div>
        )}

        {item.ocr_text && (
          <div className="mt-2">
            <button
              onClick={() => setShowOcr((v) => !v)}
              className="text-xs text-brand-300 hover:text-brand-200"
            >
              {showOcr ? "Скрыть OCR-текст" : "Показать OCR-текст"}
            </button>
            {showOcr && (
              <pre className="mt-1 max-h-48 overflow-auto rounded-lg border border-slate-700 bg-slate-950/60 p-3 text-xs text-slate-300 whitespace-pre-wrap">
                {item.ocr_text}
              </pre>
            )}
          </div>
        )}
      </div>
    );
  }

  if (item.kind === "audio") {
    const audioUrl = item.url || (item.id ? api.mediaUrl(item.id) : null);
    return (
      <div>
        <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
          Оригинал аудио
        </h4>
        {audioUrl ? <audio controls src={audioUrl} className="w-full" /> : null}
        {item.transcript && (
          <div className="mt-2">
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
              Транскрипт
            </h4>
            <pre className="max-h-40 overflow-auto rounded-lg border border-slate-700 bg-slate-950/60 p-3 text-xs text-slate-300 whitespace-pre-wrap">
              {item.transcript}
            </pre>
          </div>
        )}
      </div>
    );
  }

  if (item.kind === "email_html") {
    return (
      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
          Электронный чек
        </h4>
        <iframe
          title={`email-${item.id}`}
          src={url}
          sandbox=""
          className="h-72 w-full rounded-lg border border-slate-700 bg-white"
        />
      </div>
    );
  }

  return null;
}
