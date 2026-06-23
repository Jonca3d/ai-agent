# Заглушка для будущего FastAPI-адаптера
# Потребует: FastAPI app + WebSocket endpoint для HITL
# или REST endpoint с polling
class APIAdapter:
    async def start(self):
        raise NotImplementedError("API адаптер еще не реализован")