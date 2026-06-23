import asyncio


class InMemoryBroker:
    """In-process шина событий. Для MVP вместо RebbitMQ."""
    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()   # От адаптеров -> в бизнес-слой
        self.outbox: asyncio.Queue = asyncio.Queue()  # От бизнес-слоя -> к адаптерам

    async def publish_input(self, envelope):
        await self.inbox.put(envelope)

    async def publish_output(self, envelope):
        await self.outbox.put(envelope)

    async def consume_input(self):
        return await self.inbox.get()
    
    async def consume_output(self):
        return await self.outbox.get()