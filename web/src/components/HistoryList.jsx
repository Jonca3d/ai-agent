// Left column: list of processed receipts (payment data history).
export default function HistoryList({ receipts, selectedId, onSelect, onRefresh, loading }) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <h2 className="text-sm font-semibold text-slate-200">История</h2>
        <button
          onClick={onRefresh}
          className="rounded-lg border border-slate-700 px-2 py-1 text-xs text-slate-300 transition hover:border-brand-500 hover:text-brand-300"
          title="Обновить"
        >
          ↻
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {loading && <p className="p-3 text-xs text-slate-500">Загрузка…</p>}
        {!loading && receipts.length === 0 && (
          <p className="p-3 text-xs text-slate-500">Пока нет обработанных чеков.</p>
        )}
        <ul className="space-y-1.5">
          {receipts.map((receipt) => (
            <li key={receipt.id}>
              <button
                onClick={() => onSelect(receipt.id)}
                className={[
                  "w-full rounded-xl border p-3 text-left transition",
                  selectedId === receipt.id
                    ? "border-brand-500 bg-brand-600/10"
                    : "border-slate-800 bg-slate-900/40 hover:border-slate-600",
                ].join(" ")}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium text-slate-100">
                    {receipt.store_name || "Без названия"}
                  </span>
                  <KindIcon contentType={receipt.content_type} />
                </div>
                <div className="mt-1 flex items-center justify-between text-xs text-slate-400">
                  <span>{receipt.purchase_datetime || formatCreated(receipt.created_at)}</span>
                  <span className="font-mono text-slate-300">{receipt.receipt_total || "—"}</span>
                </div>
                <div className="mt-1.5 flex items-center gap-1.5">
                  <Dot ok={receipt.sum_matches} />
                  <span className="text-[11px] text-slate-500">{receipt.items_count} поз.</span>
                  {receipt.edited_by_user && (
                    <span className="ml-auto rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                      правлено
                    </span>
                  )}
                </div>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function KindIcon({ contentType }) {
  const map = { image: "🖼️", audio: "🎤", text: "💬" };
  return <span className="text-sm">{map[contentType] || "🧾"}</span>;
}

function Dot({ ok }) {
  if (ok === null || ok === undefined) {
    return <span className="h-2 w-2 rounded-full bg-slate-600" />;
  }
  return <span className={`h-2 w-2 rounded-full ${ok ? "bg-emerald-400" : "bg-rose-400"}`} />;
}

function formatCreated(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" });
  } catch {
    return iso;
  }
}
