from config.settings import settings
from psycopg_pool import AsyncConnectionPool


async def create_checkpointer():
    """Создание AsyncPostgresSaver для LangGraph."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    connection_kwargs = {
        "autocommit": True,
        "prepare_threshold": 0
    }

    pool = AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=2,
        max_size=10,
        kwargs=connection_kwargs,
        open=False,
    )

    await pool.open()

    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()

    print("[DB] PostgreSQL checkpointer инициализирован")
    return checkpointer, pool

    # async with AsyncPostgresSaver.from_conn_string(settings.database_url) as checkpointer:
    #     await checkpointer.setup()
    #     return checkpointer

    # checkpointer = AsyncPostgresSaver.from_conn_string(settings.database_url)
    # await checkpointer.setup() # Создает таблицы checkpoints, writes и т.д.
    # return checkpointer

