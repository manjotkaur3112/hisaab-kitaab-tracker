import os
import sys
import types
import unittest
from unittest.mock import patch

from backend import ai


ENV = {
    "GEMINI_API_KEY": "test-gemini-key",
    "GEMINI_MODEL": "gemini-test-model",
    "GROQ_API_KEY": "test-groq-key",
    "GROQ_MODEL": "qwen/qwen3.8-27b",
    "OPENROUTER_API_KEY": "test-openrouter-key",
    "OPENROUTER_MODEL": "google/gemma-4-26b-a4b-it:free",
    "LLM_PROVIDER": "gemini",
    "LLM_FALLBACKS": "groq,openrouter",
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
        model_env = {
            "groq": "GROQ_MODEL",
            "openrouter": "OPENROUTER_MODEL",
        }
        for provider in ai.PROVIDERS:
            with self.subTest(provider=provider), \
                    patch.object(ai, "_gemini", return_value=(provider + " response", {})) as gemini, \
                    patch.object(ai, "_openai_compatible",
                                 return_value=(provider + " response", {},
                                           ENV["GEMINI_MODEL" if provider == "gemini"
                                               else model_env[provider]])) as compatible:
                result = ai.generate_with_metadata(
                    CONTENTS, task="health_check", provider_override=provider,
                    allow_fallback=False)
                self.assertEqual(result.provider, provider)
                if provider == "gemini":
                    self.assertEqual(result.model, ENV["GEMINI_MODEL"])
                    gemini.assert_called_once()
                    compatible.assert_not_called()
                else:
                    self.assertEqual(result.model, ENV[model_env[provider]])
                    compatible.assert_called_once_with(
                        CONTENTS, None, False, 0.0, provider)
                    gemini.assert_not_called()

    def test_gemini_adapter_uses_the_configured_api_and_returns_model_metadata(self):
        request = {}

        def create(**kwargs):
            request.update(kwargs)
            return types.SimpleNamespace(
                output_text='{"entries":[],"payments":[]}', usage={}, model="gemini-actual-model")

        interactions = types.SimpleNamespace(
            create=create)
        fake_genai = types.ModuleType("google.genai")
        fake_genai.Client = lambda **kwargs: types.SimpleNamespace(
            interactions=interactions, close=lambda: None)
        fake_google = types.ModuleType("google")
        fake_google.__path__ = []
        fake_google.genai = fake_genai
        with patch.dict(sys.modules, {"google": fake_google, "google.genai": fake_genai}):
            text, usage, model = ai._gemini(CONTENTS, None, True, 0.0, ENV["GEMINI_MODEL"])
        self.assertEqual(text, '{"entries":[],"payments":[]}')
        self.assertEqual(model, "gemini-actual-model")
        self.assertEqual(request["response_format"], {
            "type": "text", "mime_type": "application/json"})

    def test_groq_and_openrouter_adapters_return_the_model_reported_by_the_server(self):
        class FakeResponse:
            status_code = 200

            def __init__(self, provider):
                self.provider = provider

            def json(self):
                return {"model": self.provider + "-actual-model",
                        "choices": [{"message": {"content": self.provider + " answer"}}]}

        for provider, expected in (("groq", "groq-actual-model"),
                                   ("openrouter", "openrouter-actual-model")):
            with self.subTest(provider=provider), \
                    patch.object(ai, "_post_with_retry", return_value=FakeResponse(provider)):
                text, usage, actual_model = ai._openai_compatible(
                    CONTENTS, None, False, 0.0, provider)
                self.assertEqual(actual_model, expected)
                self.assertIn("answer", text)

    def test_groq_and_openrouter_send_vision_json_requests_to_their_endpoints(self):
        image_contents = [{"parts": [
            {"inline_data": {"mime_type": "image/jpeg", "data": "Zm9v"}},
            {"text": "Read this receipt"},
        ]}]

        class FakeResponse:
            status_code = 200

            def json(self):
                return {"model": "actual-model",
                        "choices": [{"message": {"content": '{"entries":[]}'}}]}

        configs = (
            ("groq", "https://api.groq.com/openai/v1/chat/completions",
             "Bearer test-groq-key", "qwen/qwen3.8-27b"),
            ("openrouter", "https://openrouter.ai/api/v1/chat/completions",
             "Bearer test-openrouter-key", "google/gemma-4-26b-a4b-it:free"),
        )
        for provider, expected_url, expected_auth, expected_model in configs:
            with self.subTest(provider=provider), \
                    patch.object(ai, "_post_with_retry", return_value=FakeResponse()) as post:
                ai._openai_compatible(image_contents, None, True, 0.0, provider)
                args, kwargs = post.call_args
                self.assertEqual(args[0], expected_url)
                self.assertEqual(kwargs["headers"]["Authorization"], expected_auth)
                self.assertEqual(kwargs["json"]["model"], expected_model)
                self.assertEqual(kwargs["json"]["response_format"], {"type": "json_object"})
                content = kwargs["json"]["messages"][0]["content"]
                self.assertEqual(content[0]["image_url"]["url"], "data:image/jpeg;base64,Zm9v")
                if provider == "groq":
                    self.assertIn("max_completion_tokens", kwargs["json"])

    def test_groq_and_openrouter_default_models_are_vision_capable(self):
        self.assertTrue(ai._supports_task("groq", "photo_scan"))
        self.assertTrue(ai._supports_task("openrouter", "photo_scan"))
        with patch.dict(os.environ, {"GROQ_MODEL": "llama-3.1-8b-instant"}):
            self.assertFalse(ai._supports_task("groq", "photo_scan"))

    def test_auto_selection_uses_groq_for_simple_and_complex_chat(self):
        simple = ai.route_plan("ledger_chat", "How much did I pay?", owner_id=None)
        complex_plan = ai.route_plan(
            "ledger_chat", "Please analyze and compare the detailed monthly worker report.",
            owner_id=None)
        self.assertEqual(simple["provider"], "groq")
        self.assertEqual(complex_plan["provider"], "groq")
        self.assertEqual(complex_plan["model"], ENV["GROQ_MODEL"])

    def test_auto_selection_recognizes_punjabi_complexity(self):
        plan = ai.route_plan("ledger_chat", "ਕਿਰਪਾ ਕਰਕੇ ਮਹੀਨੇ ਦੀ ਵਿਸਥਾਰ ਰਿਪੋਰਟ ਦਾ ਵਿਸ਼ਲੇਸ਼ਣ ਕਰੋ")
        self.assertEqual(plan["provider"], "groq")

    def test_removed_provider_preferences_migrate_to_current_providers(self):
        from backend.models import db

        legacy_row = types.SimpleNamespace(
            mode="preferred",
            preferred_provider="huggingface",
            enabled_providers='["gemini","huggingface"]',
            fallback_order='["ollama","openai","huggingface"]',
        )
        fake_session = types.SimpleNamespace(get=lambda model, owner_id: legacy_row)
        with patch.object(db, "session", fake_session), patch.dict(os.environ, {
            "GROQ_API_KEY": "",
            "OPENROUTER_API_KEY": "",
        }):
            settings = ai.provider_settings(owner_id=123)

        self.assertEqual(settings["preferred_provider"], "gemini")
        self.assertEqual(settings["enabled_providers"], list(ai.PROVIDERS))
        self.assertEqual(settings["fallback_order"], list(ai.PROVIDERS))

    def test_auto_mode_falls_back_to_groq_and_reports_the_actual_provider(self):
        with patch.object(ai, "_gemini", side_effect=ai.AIError("Gemini unavailable")), \
                patch.object(ai, "_openai_compatible",
                             return_value=("Groq answer", {}, ENV["GROQ_MODEL"])) as compatible:
            result = ai.generate_with_metadata(CONTENTS, task="general")
        self.assertEqual(result.text, "Groq answer")
        self.assertEqual(result.provider, "groq")
        self.assertEqual(result.model, ENV["GROQ_MODEL"])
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
        self.assertIn("groq", str(raised.exception))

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
            "GROQ_API_KEY": "",
            "OPENROUTER_API_KEY": "",
        }):
            self.assertEqual(ai.model_options(), [("auto", "Automatic (task-based selection)")])


if __name__ == "__main__":
    unittest.main()
