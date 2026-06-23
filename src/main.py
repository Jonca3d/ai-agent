import asyncio
import sys
from src.adapters.infrastructure.broker import InMemoryBroker
from src.adapters.channels.cli.server import CLISocketServer
from src.adapters.dispatcher.router import Dispatcher
from src.core.services.orchestrator import Orchestrator


async def main():
    # Инициализация ависимостей
    broker = InMemoryBroker()
    cli_server = CLISocketServer(broker)
    orchestrator = Orchestrator(broker)
    dispatcher = Dispatcher(broker, cli_server)


    # Инициализация графа и PostgreSQL
    await orchestrator.initialize()

    # Параллельный запуск всех сервисов
    print("="*50)
    print("MVP Агент запущен. Используйте клиент для общения.")
    print("="*50)
    await asyncio.gather(
        cli_server.start(),
        orchestrator.run(),
        dispatcher.run()
    )


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())