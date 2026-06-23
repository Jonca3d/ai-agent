Разбей текст покупки или чека на смысловые части.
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

Обязательное поле только purchase_items. Если данных нет, используй null.
purchase_items должен содержать найденные товары/покупки объектами.
Для каждого товара извлекай название, количество/вес/объем, единицу измерения, цену за единицу и итоговую цену строки, если они есть.
price - итоговая цена строки товара, по этому полю будет проверяться сумма чека.
Если вход похож на голосовую расшифровку с минимумом данных, не выдумывай магазин, итог и реквизиты.

Правила для purchase_datetime:
- Извлекай purchase_datetime только если на чеке явно присутствуют и дата, и время.
- Возвращай purchase_datetime в ISO 8601 с часовым поясом.
- Если на чеке нет явного часового пояса, используй часовой пояс сервера.
- Если видна только дата без времени или только время без даты, верни null.

Для каждой позиции, store_name, purchase_datetime и receipt_total указывай source_lines и source_text:
- source_lines: номера строк из пронумерованного текста чека, например [2] или [3,4] для многострочной позиции.
- source_text: дословная цитата этих строк; для нескольких строк объединяй через перевод строки.
Поля source_* нужны только для проверки человеком и не участвуют в бизнес-логике.
