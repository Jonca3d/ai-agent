import { useEffect, useRef } from "react";
import Composer from "./Composer.jsx";

const KIND_BADGE = {
  image: "🖼️ изображение",
  audio: "🎤 аудио",
  email: "✉️ email",
};

function Bubble({ message }) {
  const isUser = message.role === "user";
  const isSystem = message.role === "system";
  const isHitl = message.kind === "hitl";

  const base = "max-w-[85%] rounded-2xl px-4 py-2.5 text-sm whitespace-pre-wrap break-words animate-fade-in";
  let styles;
  if (isUser) {
    styles = "self-end bg-brand-600 text-white";
  } else if (isSystem) {
    styles = "self-center border border-rose-500/40 bg-rose-500/10 text-rose-200 text-xs";
  } else if (isHitl) {
    styles = "self-start border border-amber-500/40 bg-amber-500/10 text-amber-100";
  } else {
    styles = "self-start border border-slate-700 bg-slate-800/70 text-slate-100";
  }

  return (
    <div className={`${base} ${styles}`}>
      {message.kind && KIND_BADGE[message.kind] && isUser && (
        <span className="mb-1 block text-xs text-brand-100/80">{KIND_BADGE[message.kind]}</span>
      )}
      {message.text}
    </div>
  );
}

export default function ChatPanel({ messages, processing, hitl, actions }) {
  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, processing]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {messages.length === 0 && (
          <div className="mx-auto mt-10 max-w-sm text-center text-slate-500">
            <p className="text-4xl">🧾</p>
            <p className="mt-3 text-sm">
              Отправьте текст, фото чека, голосовое сообщение или HTML-чек — агент разберёт покупки.
            </p>
          </div>
        )}
        <div className="flex flex-col gap-3">
          {messages.map((message) => (
            <Bubble key={message.id} message={message} />
          ))}
          {processing && (
            <div className="self-start rounded-2xl border border-slate-700 bg-slate-800/70 px-4 py-2.5">
              <span className="inline-flex gap-1">
                <Dot /> <Dot delay="150ms" /> <Dot delay="300ms" />
              </span>
            </div>
          )}
        </div>
        <div ref={endRef} />
      </div>

      <Composer
        disabled={processing}
        hitlActive={Boolean(hitl)}
        onSendText={actions.onSendText}
        onSendImage={actions.onSendImage}
        onSendAudio={actions.onSendAudio}
        onSendEmail={actions.onSendEmail}
      />
    </div>
  );
}

function Dot({ delay = "0ms" }) {
  return (
    <span
      className="h-2 w-2 animate-bounce rounded-full bg-slate-400"
      style={{ animationDelay: delay }}
    />
  );
}
