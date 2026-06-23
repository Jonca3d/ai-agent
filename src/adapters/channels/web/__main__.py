"""Entry point: ``python -m src.adapters.channels.web``.

On Windows, async psycopg cannot run on the ProactorEventLoop. uvicorn's own
runner (``uvicorn.run`` / the ``uvicorn`` CLI) forces a Proactor loop factory on
Windows, ignoring the global event-loop policy. To guarantee a SelectorEventLoop
we drive uvicorn's ``Server.serve()`` coroutine ourselves via ``asyncio.run``
under the selector policy.
"""

import asyncio
import sys

import uvicorn

from config.settings import settings


def main() -> None:
    config = uvicorn.Config(
        "src.adapters.channels.web.app:app",
        host=settings.web_host,
        port=settings.web_port,
    )
    server = uvicorn.Server(config)

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    asyncio.run(server.serve())


if __name__ == "__main__":
    main()
