import asyncio
import base64
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from src.adapters.channels.web.app import _maybe_learn_alias
from src.adapters.channels.web.gateway import WebSocketGateway, html_to_text
from src.adapters.infrastructure.broker import InMemoryBroker


class FakeWebSocket:
    def __init__(self):
        self.sent: list[dict] = []

    async def accept(self):
        return None

    async def send_json(self, data):
        self.sent.append(data)


class HtmlToTextTests(unittest.TestCase):
    def test_strips_tags_and_scripts(self):
        html = "<html><body><h1>Чек</h1><p>Молоко 89.90</p><script>alert(1)</script></body></html>"
        text = html_to_text(html)
        self.assertIn("Чек", text)
        self.assertIn("Молоко 89.90", text)
        self.assertNotIn("alert", text)


class GatewayParsingTests(unittest.TestCase):
    def setUp(self):
        self.gateway = WebSocketGateway(InMemoryBroker())

    def test_parse_text(self):
        parsed = self.gateway._parse_message({"type": "text", "text": "  привет  "})
        self.assertEqual(parsed["payload"], "привет")
        self.assertEqual(parsed["content_type"], "text")
        self.assertEqual(parsed["attachments"], [])

    def test_parse_image_with_comment(self):
        data = base64.b64encode(b"img-bytes").decode("ascii")
        parsed = self.gateway._parse_message(
            {"type": "image", "image_base64": data, "mime_type": "image/png", "comment": "чек"}
        )
        self.assertEqual(parsed["content_type"], "image")
        self.assertEqual(parsed["payload"], "чек")
        self.assertEqual(len(parsed["attachments"]), 1)
        self.assertEqual(parsed["attachments"][0].kind, "image")

    def test_parse_audio_strips_data_uri(self):
        raw = base64.b64encode(b"voice").decode("ascii")
        parsed = self.gateway._parse_message(
            {"type": "audio", "audio_base64": f"data:audio/webm;base64,{raw}"}
        )
        self.assertEqual(parsed["content_type"], "audio")
        self.assertEqual(parsed["attachments"][0].data_base64, raw)

    def test_parse_email_to_text_metadata(self):
        parsed = self.gateway._parse_message({"type": "email", "html": "<p>Хлеб 50</p>"})
        self.assertEqual(parsed["content_type"], "text")
        self.assertIn("Хлеб 50", parsed["payload"])
        self.assertIn("email_html", parsed["metadata"])

    def test_invalid_type_raises(self):
        with self.assertRaises(ValueError):
            self.gateway._parse_message({"type": "video"})


class GatewayPublishTests(unittest.TestCase):
    def test_handle_message_publishes_envelope(self):
        async def scenario():
            broker = InMemoryBroker()
            gateway = WebSocketGateway(broker)
            websocket = FakeWebSocket()
            client_id = await gateway.connect(websocket)
            await gateway.handle_message(client_id, {"type": "text", "text": "молоко 80"})
            envelope = await broker.consume_input()
            return envelope, websocket

        envelope, websocket = asyncio.run(scenario())
        self.assertEqual(envelope.source.channel, "web")
        self.assertEqual(envelope.payload, "молоко 80")
        events = [m.get("event") for m in websocket.sent]
        self.assertIn("ready", events)
        self.assertIn("accepted", events)

    def test_hitl_resume_uses_session_id(self):
        async def scenario():
            broker = InMemoryBroker()
            gateway = WebSocketGateway(broker)
            websocket = FakeWebSocket()
            client_id = await gateway.connect(websocket)
            await gateway.set_hitl_waiting(client_id, "hitl-123")
            await gateway.handle_message(client_id, {"type": "text", "text": "да"})
            return await broker.consume_input()

        envelope = asyncio.run(scenario())
        self.assertTrue(envelope.is_resume)
        self.assertEqual(envelope.hitl_session_id, "hitl-123")


class AliasLearningTests(unittest.TestCase):
    def test_alias_saved_when_name_changed(self):
        async def scenario():
            alias_store = SimpleNamespace(save=AsyncMock(return_value="alias-id"))
            app = SimpleNamespace(state=SimpleNamespace(alias_store=alias_store))
            previous_item = SimpleNamespace(raw_name="малако", name="малако")
            await _maybe_learn_alias(app, previous_item, {"name": "молоко"})
            return alias_store.save

        save = asyncio.run(scenario())
        save.assert_awaited_once()
        args, kwargs = save.call_args
        self.assertEqual(args[0], "малако")
        self.assertEqual(args[1], "молоко")

    def test_alias_not_saved_when_unchanged(self):
        async def scenario():
            alias_store = SimpleNamespace(save=AsyncMock())
            app = SimpleNamespace(state=SimpleNamespace(alias_store=alias_store))
            previous_item = SimpleNamespace(raw_name="молоко", name="молоко")
            await _maybe_learn_alias(app, previous_item, {"name": "молоко"})
            return alias_store.save

        save = asyncio.run(scenario())
        save.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
