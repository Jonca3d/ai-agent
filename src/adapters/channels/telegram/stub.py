# Заглушка для будущего Telegram-адаптера
# Реализация потребует: aiogram или telethon для чтения сообщений
# и отдельный sender для отправки ответов
class TelegramAdapter:
    async def start(self):
        raise NotImplementedError("Telegram адаптер еще не реализован")