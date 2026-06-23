import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";

// Editable view of a stored receipt: store name, purchase date/time, and one
// row per item (name, qty, price, category). Saves go to PATCH endpoints which
// recompute sum validation and persist an audit trail; correcting a name also
// teaches Qdrant a product-name alias on the backend.
export default function ReceiptEditor({ receipt, categories, onUpdated }) {
  const [store, setStore] = useState(receipt.store_name || "");
  const [datetime, setDatetime] = useState(receipt.purchase_datetime || "");
  const [savingHeader, setSavingHeader] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    setStore(receipt.store_name || "");
    setDatetime(receipt.purchase_datetime || "");
  }, [receipt.id]);

  const headerDirty =
    store !== (receipt.store_name || "") || datetime !== (receipt.purchase_datetime || "");

  const saveHeader = async () => {
    setSavingHeader(true);
    setError("");
    try {
      const updated = await api.patchReceipt(receipt.id, {
        store_name: store,
        purchase_datetime: datetime,
      });
      onUpdated(updated);
    } catch (e) {
      setError(String(e.message || e));
    } finally {
      setSavingHeader(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
          Данные чека
        </h4>
        <SumBadge matches={receipt.sum_matches} validation={receipt.sum_validation} />
      </div>

      <Field label="Магазин">
        <input
          value={store}
          onChange={(e) => setStore(e.target.value)}
          className="editor-input"
          placeholder="Название магазина"
        />
      </Field>
      <Field label="Дата и время покупки">
        <input
          value={datetime}
          onChange={(e) => setDatetime(e.target.value)}
          className="editor-input"
          placeholder="2026-06-21 14:30"
        />
      </Field>

      <div className="flex items-center justify-between">
        <span className="text-xs text-slate-500">
          Итог: {receipt.receipt_total || "—"}
        </span>
        <button
          disabled={!headerDirty || savingHeader}
          onClick={saveHeader}
          className="rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-brand-500 disabled:opacity-40"
        >
          {savingHeader ? "Сохранение…" : "Сохранить шапку"}
        </button>
      </div>

      <div>
        <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
          Позиции ({receipt.items.length})
        </h4>
        <div className="space-y-2">
          {receipt.items.map((item) => (
            <ItemRow
              key={item.id}
              receiptId={receipt.id}
              item={item}
              categories={categories}
              onUpdated={onUpdated}
              onError={setError}
            />
          ))}
        </div>
      </div>

      {error && <p className="text-xs text-rose-400">{error}</p>}
    </div>
  );
}

function ItemRow({ receiptId, item, categories, onUpdated, onError }) {
  const [draft, setDraft] = useState(() => normalize(item));
  const [saving, setSaving] = useState(false);

  useEffect(() => setDraft(normalize(item)), [item]);

  const dirty = useMemo(() => {
    const base = normalize(item);
    return Object.keys(draft).some((key) => draft[key] !== base[key]);
  }, [draft, item]);

  const save = async () => {
    setSaving(true);
    onError("");
    try {
      const category = categories.find((c) => c.id === draft.expense_category_id);
      const updated = await api.patchItem(receiptId, item.id, {
        raw_name: draft.raw_name,
        name: draft.name,
        quantity: draft.quantity === "" ? null : Number(draft.quantity),
        unit: draft.unit,
        price: draft.price,
        expense_category_id: draft.expense_category_id || null,
        expense_category_name: category ? category.name : null,
      });
      onUpdated(updated);
    } catch (e) {
      onError(String(e.message || e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="rounded-lg border border-slate-700 bg-slate-800/40 p-2.5">
      <div className="grid grid-cols-12 gap-2">
        <input
          className="editor-input col-span-12"
          value={draft.name}
          placeholder="Название"
          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        />
        {item.raw_name && item.raw_name !== draft.name && (
          <p className="col-span-12 -mt-1 text-[11px] text-slate-500">
            OCR: <span className="text-slate-400">{item.raw_name}</span>
          </p>
        )}
        <input
          className="editor-input col-span-3"
          value={draft.quantity}
          placeholder="Кол-во"
          onChange={(e) => setDraft({ ...draft, quantity: e.target.value })}
        />
        <input
          className="editor-input col-span-3"
          value={draft.unit}
          placeholder="Ед."
          onChange={(e) => setDraft({ ...draft, unit: e.target.value })}
        />
        <input
          className="editor-input col-span-6"
          value={draft.price}
          placeholder="Цена"
          onChange={(e) => setDraft({ ...draft, price: e.target.value })}
        />
        <select
          className="editor-input col-span-9"
          value={draft.expense_category_id}
          onChange={(e) => setDraft({ ...draft, expense_category_id: e.target.value })}
        >
          <option value="">— категория —</option>
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <button
          disabled={!dirty || saving}
          onClick={save}
          className="col-span-3 rounded-lg bg-slate-700 px-2 py-1.5 text-xs font-medium text-white transition hover:bg-brand-500 disabled:opacity-40"
        >
          {saving ? "…" : "Сохранить"}
        </button>
      </div>
    </div>
  );
}

function normalize(item) {
  return {
    raw_name: item.raw_name || "",
    name: item.name || "",
    quantity: item.quantity ?? "",
    unit: item.unit || "",
    price: item.price || "",
    expense_category_id: item.expense_category_id || "",
  };
}

function Field({ label, children }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs text-slate-400">{label}</span>
      {children}
    </label>
  );
}

function SumBadge({ matches, validation }) {
  if (matches === null || matches === undefined) {
    return <span className="rounded-full bg-slate-700 px-2 py-0.5 text-xs text-slate-300">сумма —</span>;
  }
  const cls = matches
    ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
    : "bg-rose-500/20 text-rose-300 border border-rose-500/40";
  const diff = validation?.difference;
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs ${cls}`} title={diff ? `Разница: ${diff}` : ""}>
      {matches ? "сумма сходится" : "сумма расходится"}
    </span>
  );
}
