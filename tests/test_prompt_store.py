import json
import unittest

from src.core.prompts import get_prompt_spec
from src.core.prompts.store import PROMPTS_DIR, get_prompt


class PromptStoreTests(unittest.TestCase):
    def tearDown(self):
        get_prompt.cache_clear()
        get_prompt_spec.cache_clear()

    def test_prompt_spec_loads_prompt_and_invocation_kwargs(self):
        spec = get_prompt_spec("initial_purchase_analysis")

        self.assertIn("JSON", spec.prompt)
        self.assertEqual(spec.profile, "fast")
        self.assertEqual(spec.invocation_kwargs()["max_tokens"], 2048)

    def test_prompt_spec_allows_unlimited_tokens_with_null(self):
        prompt_path = PROMPTS_DIR / "_test_unlimited.md"
        config_path = PROMPTS_DIR / "_test_unlimited.json"
        try:
            prompt_path.write_text("Test prompt", encoding="utf-8")
            config_path.write_text(json.dumps({"profile": "fast", "max_tokens": None}), encoding="utf-8")
            get_prompt_spec.cache_clear()

            spec = get_prompt_spec("_test_unlimited")

            self.assertEqual(spec.prompt, "Test prompt")
            self.assertEqual(spec.profile, "fast")
            self.assertNotIn("max_tokens", spec.invocation_kwargs())
        finally:
            prompt_path.unlink(missing_ok=True)
            config_path.unlink(missing_ok=True)
            get_prompt_spec.cache_clear()


if __name__ == "__main__":
    unittest.main()
