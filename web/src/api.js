// Thin REST client for the receipt history / edit endpoints.

async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new Error(`${response.status}: ${detail}`);
  }
  return response.json();
}

export const api = {
  listReceipts: (limit = 50) => request(`/api/receipts?limit=${limit}`),
  getReceipt: (id) => request(`/api/receipts/${id}`),
  getCategories: () => request("/api/categories"),
  patchReceipt: (id, changes) =>
    request(`/api/receipts/${id}`, { method: "PATCH", body: JSON.stringify(changes) }),
  patchItem: (receiptId, itemId, changes) =>
    request(`/api/receipts/${receiptId}/items/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    }),
  mediaUrl: (mediaId) => `/api/media/${mediaId}`,
};
