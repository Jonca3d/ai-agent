import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import { useAgentSocket } from "./useAgentSocket.js";
import HistoryList from "./components/HistoryList.jsx";
import ChatPanel from "./components/ChatPanel.jsx";
import Timeline from "./components/Timeline.jsx";
import MediaViewer from "./components/MediaViewer.jsx";
import ReceiptEditor from "./components/ReceiptEditor.jsx";

export default function App() {
  const [receipts, setReceipts] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [categories, setCategories] = useState([]);

  const refreshHistory = useCallback(async () => {
    setLoadingHistory(true);
    try {
      setReceipts(await api.listReceipts());
    } catch {
      /* backend may be starting up */
    } finally {
      setLoadingHistory(false);
    }
  }, []);

  const selectReceipt = useCallback(async (id) => {
    setSelectedId(id);
    if (!id) {
      setDetail(null);
      return;
    }
    try {
      setDetail(await api.getReceipt(id));
    } catch {
      setDetail(null);
    }
  }, []);

  const onFinal = useCallback(
    async (receiptId) => {
      await refreshHistory();
      if (receiptId) selectReceipt(receiptId);
    },
    [refreshHistory, selectReceipt]
  );

  const socket = useAgentSocket({ onFinal });

  useEffect(() => {
    refreshHistory();
    api.getCategories().then(setCategories).catch(() => setCategories([]));
  }, [refreshHistory]);

  const handleText = socket.hitl ? socket.sendHitlAnswer : socket.sendText;

  const onReceiptUpdated = useCallback(
    (updated) => {
      setDetail(updated);
      setReceipts((prev) =>
        prev.map((r) =>
          r.id === updated.id
            ? {
                ...r,
                store_name: updated.store_name,
                purchase_datetime: updated.purchase_datetime,
                receipt_total: updated.receipt_total,
                sum_matches: updated.sum_matches,
                items_count: updated.items.length,
                edited_by_user: updated.edited_by_user,
              }
            : r
        )
      );
    },
    []
  );

  return (
    <div className="flex h-screen flex-col bg-slate-950 text-slate-100">
      <Header connected={socket.connected} />

      <div className="grid min-h-0 flex-1 grid-cols-12">
        {/* Left: history */}
        <aside className="col-span-3 min-h-0 border-r border-slate-800 bg-slate-900/40">
          <HistoryList
            receipts={receipts}
            selectedId={selectedId}
            onSelect={selectReceipt}
            onRefresh={refreshHistory}
            loading={loadingHistory}
          />
        </aside>

        {/* Center: chat */}
        <main className="col-span-5 min-h-0 border-r border-slate-800">
          <ChatPanel
            messages={socket.messages}
            processing={socket.processing}
            hitl={socket.hitl}
            actions={{
              onSendText: handleText,
              onSendImage: socket.sendImage,
              onSendAudio: socket.sendAudio,
              onSendEmail: socket.sendEmail,
            }}
          />
        </main>

        {/* Right: timeline + context/editor */}
        <section className="col-span-4 min-h-0 overflow-y-auto bg-slate-900/40">
          <div className="border-b border-slate-800 p-4">
            <h3 className="mb-3 text-sm font-semibold text-slate-200">Этапы обработки</h3>
            <Timeline stages={socket.stages} processing={socket.processing} />
          </div>

          <div className="p-4">
            {detail ? (
              <div className="space-y-5">
                <MediaViewer
                  media={detail.media}
                  sourceText={detail.source_text}
                  contentType={detail.content_type}
                  receiptId={detail.id}
                />
                <ReceiptEditor
                  receipt={detail}
                  categories={categories}
                  onUpdated={onReceiptUpdated}
                />
              </div>
            ) : (
              <p className="text-sm text-slate-500">
                Выберите чек в истории, чтобы увидеть оригинал и отредактировать данные.
              </p>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

function Header({ connected }) {
  return (
    <header className="flex items-center justify-between border-b border-slate-800 bg-slate-900/70 px-5 py-3">
      <div className="flex items-center gap-2">
        <span className="text-lg">🧾</span>
        <h1 className="text-base font-semibold text-slate-100">Receipt Agent</h1>
        <span className="text-xs text-slate-500">разбор чеков</span>
      </div>
      <div className="flex items-center gap-2 text-xs">
        <span
          className={`h-2.5 w-2.5 rounded-full ${
            connected ? "bg-emerald-400" : "bg-rose-400 animate-pulse"
          }`}
        />
        <span className="text-slate-400">{connected ? "подключено" : "переподключение…"}</span>
      </div>
    </header>
  );
}
