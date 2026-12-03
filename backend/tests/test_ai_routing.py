import os
import sys
import types
import unittest
from unittest.mock import patch

from backend import ai


ENV = {
    "GEMINI_API_KEY": "test-gemini-key",
    "GEMINI_MODEL": "gemini-test-model",
    "OPENAI_API_KEY": "test-openai-key",
    "OPENAI_MODEL": "openai-test-model",
    "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
    "OLLAMA_MODEL": "ollama-test-model",
    "LLM_PROVIDER": "gemini",
    "LLM_FALLBACKS": "openai,ollama",
}
CONTENTS = [{"parts": [{"text": "test prompt"}]}]


class AIRoutingTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, ENV, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.health = patch.object(ai, "_record_provider_health")
        self.audit = patch.object(ai, "_audit")
        self.health.start()
        self.audit.start()
        self.addCleanup(self.health.stop)
        self.addCleanup(self.audit.stop)

    def test_each_provider_can_process_an_explicit_request(self):
        for provider in ai.PROVIDERS:
            with self.subTest(provider=provider), \
                    patch.object(ai, "_gemini", return_value=(provider + " response", {})) as gemini, \
                    patch.object(ai, "_openai_compatible",
                                 return_value=(provider + " response", {}, ENV[
                                     "OPENAI_MODEL" if provider == "openai" else "OLLAMA_MODEL"])) as compatible:
                result = ai.generate_with_metadata(
                    CONTENTS, task="health_check", provider_override=provider,
                    allow_fallback=False)
                self.assertEqual(result.provider, provider)
                if provider == "gemini":
                    self.assertEqual(result.model, ENV["GEMINI_MODEL"])
                    gemini.assert_called_once()
                    compatible.assert_not_called()
                else:
                    self.assertEqual(result.model, ENV[
                        "OPENAI_MODEL" if provider == "openai" else "OLLAMA_MODEL"])
                    compatible.assert_called_once_with(
                        CONTENTS, None, False, 0.0, provider)
                    gemini.assert_not_called()

    def test_gemini_adapter_uses_the_configured_api_and_returns_model_metadata(self):
        interactions = types.SimpleNamespace(
            create=lambda **kwargs: types.SimpleNamespace(
                output_text="Gemini answer", usage={}, model="gemini-actual-model"))
        fake_genai = types.ModuleType("google.genai")
        fake_genai.Client = lambda **kwargs: types.SimpleNamespace(
            interactions=interactions, close=lambda: None)
        fake_google = types.ModuleType("google")
        fake_google.__path__ = []
        fake_google.genai = fake_genai
        with patch.dict(sys.modules, {"google": fake_google, "google.genai": fake_genai}):
            text, usage, model = ai._gemini(CONTENTS, None, False, 0.0, ENV["GEMINI_MODEL"])
        self.assertEqual(text, "Gemini answer")
        self.assertEqual(model, "gemini-actual-model")

    def test_openai_and_ollama_adapters_return_the_model_reported_by_the_server(self):
        class FakeResponse:
            status_code = 200

            def __init__(self, provider):
                self.provider = provider

            def json(self):
                if self.provider == "ollama":
                    return {"model": "ollama-actual-model",
                            "message": {"content": "Ollama answer"}}
                return {"model": "openai-actual-model",
                        "choices": [{"message": {"content": "OpenAI answer"}}]}

        for provider, expected in (("openai", "openai-actual-model"),
                                   ("ollama", "ollama-actual-model")):
            with self.subTest(provider=provider), \
                    patch.object(ai, "_post_with_retry", return_value=FakeResponse(provider)):
                text, usage, actual_model = ai._openai_compatible(
                    CONTENTS, None, False, 0.0, provider)
                self.assertEqual(actual_model, expected)
                self.assertIn("answer", text)

    def test_auto_selection_uses_local_for_simple_and_openai_for_complex_chat(self):
        simple = ai.route_plan("ledger_chat", "How much did I pay?", owner_id=None)
        complex_plan = ai.route_plan(
            "ledger_chat", "Please analyze and compare the detailed monthly worker report.",
            owner_id=None)
        self.assertEqual(simple["provider"], "ollama")
        self.assertEqual(complex_plan["provider"], "openai")
        self.assertEqual(complex_plan["model"], ENV["OPENAI_MODEL"])

    def test_auto_selection_recognizes_punjabi_complexity(self):
        plan = ai.route_plan("ledger_chat", "ਕਿਰਪਾ ਕਰਕੇ ਮਹੀਨੇ ਦੀ ਵਿਸਥਾਰ ਰਿਪੋਰਟ ਦਾ ਵਿਸ਼ਲੇਸ਼ਣ ਕਰੋ")
        self.assertEqual(plan["provider"], "openai")

    def test_auto_mode_falls_back_and_reports_the_actual_provider(self):
        with patch.object(ai, "_gemini", side_effect=ai.AIError("Gemini unavailable")), \
                patch.object(ai, "_openai_compatible",
                             return_value=("OpenAI answer", {}, ENV["OPENAI_MODEL"])) as compatible:
            result = ai.generate_with_metadata(CONTENTS, task="general")
        self.assertEqual(result.text, "OpenAI answer")
        self.assertEqual(result.provider, "openai")
        self.assertEqual(result.model, ENV["OPENAI_MODEL"])
        self.assertTrue(result.fallback_used)
        self.assertEqual(result.fallback_from, ["gemini"])
        compatible.assert_called_once()

    def test_provider_errors_are_redacted_and_not_reported_as_success(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "private-key"}), \
                patch.object(ai, "_gemini", side_effect=RuntimeError("failed private-key")), \
                patch.object(ai, "_openai_compatible", side_effect=RuntimeError("also failed")):
            with self.assertRaises(ai.AIError) as raised:
                ai.generate_with_metadata(CONTENTS, task="general")
        self.assertIn("[REDACTED]", str(raised.exception))
        self.assertNotIn("private-key", str(raised.exception))
        self.assertIn("openai", str(raised.exception))

    def test_health_storage_failure_does_not_discard_a_successful_ai_response(self):
        with patch.object(ai, "_gemini", return_value=("valid answer", {})), \
                patch.object(ai, "_record_provider_health", side_effect=RuntimeError("database unavailable")):
            result = ai.generate_with_metadata(CONTENTS, task="general")
        self.assertEqual(result.text, "valid answer")
        self.assertEqual(result.provider, "gemini")
        self.assertIn("connection state may be stale", result.status_warning)

    def test_unconfigured_providers_are_not_listed_as_available_models(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "",
            "GOOGLE_API_KEY": "",
            "OPENAI_API_KEY": "",
            "OLLAMA_BASE_URL": "",
        }):
            self.assertEqual(ai.model_options(), [("auto", "Automatic (task-based selection)")])


if __name__ == "__main__":
    unittest.main()
