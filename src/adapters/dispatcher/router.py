from src.adapters.infrastructure.broker import InMemoryBroker
from src.core.domain.models import MessageEnvelope
from src.adapters.channels.cli.server import CLISocketServer
from src.adapters.channels.web.gateway import WebSocketGateway


class Dispatcher:
    """Смотрит на source_context и вызывает нужный Output Adapter."""
    def __init__(
        self,
        broker: InMemoryBroker,
        cli_server: CLISocketServer | None = None,
        web_gateway: WebSocketGateway | None = None,
    ):
        self.broker = broker
        self.cli_server = cli_server
        self.web_gateway = web_gateway


    async def run(self):
        while True:
            envelope: MessageEnvelope = await self.broker.consume_output()

            if envelope.source.channel == "cli":
                await self._dispatch_cli(envelope)
            elif envelope.source.channel == "web":
                await self._dispatch_web(envelope)
            else:
                print(f"[{envelope.source.channel}] (канал не реализован): {envelope.payload}")

    async def _dispatch_cli(self, envelope: MessageEnvelope) -> None:
        if self.cli_server is None:
            return
        if envelope.metadata.get("event") == "debug":
            await self.cli_server.send_output_to_client(envelope)
            return

        if envelope.reset_thread:
            await self.cli_server.send_output_to_client(envelope)
            await self.cli_server.reset_session(envelope.source.client_id)
        else:
            await self.cli_server.send_output_to_client(envelope)
            await self.cli_server.set_hitl_waiting(envelope.source.client_id, envelope.hitl_session_id)

    async def _dispatch_web(self, envelope: MessageEnvelope) -> None:
        if self.web_gateway is None:
            return

        event = envelope.metadata.get("event")
        if event in {"stage", "debug"}:
            await self.web_gateway.send_output_to_client(envelope)
            return

        await self.web_gateway.send_output_to_client(envelope)
        if envelope.reset_thread:
            await self.web_gateway.reset_session(envelope.source.client_id)
        else:
            await self.web_gateway.set_hitl_waiting(envelope.source.client_id, envelope.hitl_session_id)
