import unittest

from config.settings import Settings
from src.core.llm import DEFAULT_TOOLS, create_llm_registry, create_llm_runtime


class LLMRuntimeTests(unittest.TestCase):
    def test_runtime_binds_default_tools_without_network_call(self):
        runtime = create_llm_runtime(
            app_settings=Settings(openrouter_api_key="test-key"),
        )

        self.assertEqual([tool.name for tool in runtime.tools], [tool.name for tool in DEFAULT_TOOLS])
        self.assertIsNotNone(runtime.model)
        self.assertIsNotNone(runtime.model_with_tools)

    def test_registry_creates_multiple_model_profiles(self):
        registry = create_llm_registry(
            app_settings=Settings(
                openrouter_api_key="test-key",
                openrouter_model="provider/default-model",
                openrouter_fast_model="provider/fast-model",
                openrouter_strong_model="provider/strong-model",
                llm_profiles={"critic": "provider/critic-model"},
            ),
        )

        self.assertEqual(registry.get().model_name, "provider/default-model")
        self.assertEqual(registry.get("fast").model_name, "provider/fast-model")
        self.assertEqual(registry.by_power("strong").model_name, "provider/strong-model")
        self.assertEqual(registry.get("vision").model_name, Settings(openrouter_api_key="x").openrouter_vision_model)
        self.assertEqual(registry.get("critic").model_name, "provider/critic-model")
        self.assertEqual([tool.name for tool in registry.by_power("fast").tools], [tool.name for tool in DEFAULT_TOOLS])


if __name__ == "__main__":
    unittest.main()
