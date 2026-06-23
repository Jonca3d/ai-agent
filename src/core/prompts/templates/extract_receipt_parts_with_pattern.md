Извлеки данные о покупках из текста чека, строго используя переданные правила структуры.
Верни только JSON без markdown.

Схема:
{
  "store_name": string | null,
  "store_name_source_lines": [number] | null,
  "store_name_source_text": string | null,
  "purchase_datetime": string | null,
  "purchase_datetime_source_lines": [number] | null,
  "purchase_datetime_source_text": string | null,
  "purchase_items": [
    {
      "name": string,
      "quantity": number | null,
      "unit": string | null,
      "unit_price": string | null,
      "price": string | null,
      "source_lines": [number] | null,
      "source_text": string | null
    }
  ],
  "receipt_total": string | null,
  "receipt_total_source_lines": [number] | null,
  "receipt_total_source_text": string | null,
  "store_details": string | null,
  "additional_details": string | null
}

Обязательное поле только purchase_items.
Если товар занимает несколько строк, объединяй эти строки в одну покупку.
Каждый товар должен быть объектом, а не строкой.
name - название товара без служебных данных.
quantity - количество, вес или объем числом, если оно явно есть.
unit - единица измерения: шт, кг, г, л, мл или другая из чека.
unit_price - цена за единицу, если она явно указана.
price - итоговая цена строки товара; это поле будет суммироваться для проверки с итогом чека.
Не добавляй служебные строки, реквизиты, рекламные тексты и итоговые строки в purchase_items.
Если данных нет, используй null для необязательных полей.

Правила для purchase_datetime:
- Извлекай purchase_datetime только если на чеке явно присутствуют и дата, и время.
- Возвращай purchase_datetime в ISO 8601 с часовым поясом.
- Если на чеке нет явного часового пояса, используй часовой пояс сервера.
- Если видна только дата без времени или только время без даты, верни null.

Для каждой позиции, store_name, purchase_datetime и receipt_total указывай source_lines и source_text:
- source_lines: номера строк из пронумерованного текста чека, например [2] или [3,4] для многострочной позиции.
- source_text: дословная цитата этих строк; для нескольких строк объединяй через перевод строки.
Поля source_* нужны только для проверки человеком и не участвуют в бизнес-логике.
