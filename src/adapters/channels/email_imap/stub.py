# Заглушка для будущего Email-адаптера
# Потребует: APScheduler для периодического опроса IMAP
# и SMTP sender для отправки писем в рамках HITL
class EmailAdapter:
    async def start(self):
        raise NotImplementedError("Email адаптер еще не реализован")