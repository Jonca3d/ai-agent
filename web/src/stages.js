// Ordered timeline definition + friendly Russian labels for graph nodes.
// The realtime "stage" events from the backend carry raw node names; the
// timeline highlights them as they complete.

export const STAGE_LABELS = {
  input: "Приём данных",
  img_to_text: "OCR изображения",
  audio_to_text: "Транскрипция аудио",
  initial_analysis: "Первичный анализ",
  find_receipt_pattern: "Поиск паттерна",
  describe_receipt_structure: "Описание структуры",
  extract_receipt_parts: "Извлечение данных",
  normalize_product_names: "Нормализация названий",
  categorize_purchase_items: "Категоризация трат",
  confirm_receipt_pattern: "Подтверждение (HITL)",
  parse_hitl_feedback: "Разбор правок",
  feedback_replay_router: "Применение правок",
  save_receipt_pattern: "Сохранение паттерна",
};

// Canonical happy-path order used to render the skeleton timeline.
export const STAGE_ORDER = [
  "input",
  "img_to_text",
  "audio_to_text",
  "initial_analysis",
  "find_receipt_pattern",
  "describe_receipt_structure",
  "extract_receipt_parts",
  "normalize_product_names",
  "categorize_purchase_items",
  "confirm_receipt_pattern",
  "save_receipt_pattern",
];

export function stageLabel(node) {
  return STAGE_LABELS[node] || node;
}
