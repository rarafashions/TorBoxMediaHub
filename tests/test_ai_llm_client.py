import json
import unittest
import urllib.error
from unittest.mock import patch

import ai_llm_client as llm_client


class AiLlmClientTests(unittest.TestCase):
    def test_extract_json_object_handles_fences_and_prose(self):
        raw = 'Here is your plan:\n```json\n{"keywords": ["sci-fi", "time loop"], "year_min": 2020}\n```'
        parsed = llm_client.extract_json_object(raw)
        self.assertEqual(parsed, {"keywords": ["sci-fi", "time loop"], "year_min": 2020})

    def test_disabled_provider_uses_fallback(self):
        with patch.object(
            llm_client,
            "get_llm_config",
            return_value={"provider": "disabled"},
        ):
            res = llm_client.generate_json(
                "sys",
                "user",
                fallback_fn=lambda: {"mode": "heuristic", "ok": True},
            )
        self.assertTrue(res["ok"])
        self.assertTrue(res["fallback"])
        self.assertEqual(res["provider"], "local_heuristic")
        self.assertEqual(res["data"], {"mode": "heuristic", "ok": True})

    def test_gemini_openai_ollama_routing(self):
        base_cfg = {
            "gemini_api_key": "gem-test",
            "gemini_model": "gemini-2.5-flash",
            "openai_api_key": "sk-test",
            "openai_model": "gpt-4o-mini",
            "openai_base_url": "https://api.openai.com/v1",
            "ollama_url": "http://127.0.0.1:11434",
            "ollama_model": "llama3.2",
        }
        with patch.object(llm_client, "get_llm_config", return_value={**base_cfg, "provider": "gemini"}), \
             patch.object(llm_client, "_http_json", return_value={
                 "candidates": [{"content": {"parts": [{"text": '{"status":"ok","via":"gemini"}'}]}}]
             }):
            res = llm_client.generate_json("sys", "user")
            self.assertEqual(res["provider"], "gemini")
            self.assertFalse(res["fallback"])
            self.assertEqual(res["data"], {"status": "ok", "via": "gemini"})

        with patch.object(llm_client, "get_llm_config", return_value={**base_cfg, "provider": "openai"}), \
             patch.object(llm_client, "_http_json", return_value={
                 "choices": [{"message": {"content": '{"status":"ok","via":"openai"}'}}]
             }):
            res = llm_client.generate_json("sys", "user")
            self.assertEqual(res["provider"], "openai")
            self.assertEqual(res["data"], {"status": "ok", "via": "openai"})

        with patch.object(llm_client, "get_llm_config", return_value={**base_cfg, "provider": "ollama"}), \
             patch.object(llm_client, "_http_json", return_value={
                 "message": {"content": '{"status":"ok","via":"ollama"}'}
             }):
            res = llm_client.generate_json("sys", "user")
            self.assertEqual(res["provider"], "ollama")
            self.assertEqual(res["data"], {"status": "ok", "via": "ollama"})

    def test_provider_failure_falls_back_gracefully(self):
        with patch.object(
            llm_client,
            "get_llm_config",
            return_value={
                "provider": "ollama",
                "ollama_url": "http://127.0.0.1:11434",
                "ollama_model": "llama3.2",
            },
        ), patch.object(llm_client, "_http_json", side_effect=OSError("connection refused")):
            res = llm_client.generate_json(
                "sys",
                "user",
                fallback_fn=lambda: {"recovered": True},
            )
        self.assertTrue(res["ok"])
        self.assertTrue(res["degraded"])
        self.assertTrue(res["fallback"])
        self.assertEqual(res["data"], {"recovered": True})
        self.assertIn("connection refused", res["error"])

    def test_failed_provider_without_fallback_is_not_ok(self):
        with patch.object(
            llm_client,
            "get_llm_config",
            return_value={
                "provider": "ollama",
                "ollama_url": "http://127.0.0.1:11434",
                "ollama_model": "llama3.2",
            },
        ), patch.object(llm_client, "_http_json", side_effect=OSError("connection refused")):
            res = llm_client.generate_json("sys", "user")
        self.assertFalse(res["ok"])
        self.assertTrue(res["degraded"])
        self.assertEqual(res["data"], {})

    def test_success_is_not_degraded(self):
        with patch.object(
            llm_client,
            "get_llm_config",
            return_value={
                "provider": "gemini",
                "gemini_api_key": "gem-test",
                "gemini_model": "gemini-2.5-flash",
            },
        ), patch.object(llm_client, "_http_json", return_value={
            "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]
        }):
            res = llm_client.generate_json("sys", "user")
        self.assertTrue(res["ok"])
        self.assertFalse(res["degraded"])
        self.assertFalse(res["fallback"])

    def test_validate_ai_endpoint_accepts_https_and_loopback_http(self):
        self.assertEqual(
            llm_client.validate_ai_endpoint("https://api.example.test/v1/"),
            ("https://api.example.test/v1", ""),
        )
        self.assertEqual(
            llm_client.validate_ai_endpoint("http://127.0.0.1:11434"),
            ("http://127.0.0.1:11434", ""),
        )
        self.assertEqual(
            llm_client.validate_ai_endpoint("http://localhost:8000/v1"),
            ("http://localhost:8000/v1", ""),
        )

    def test_validate_ai_endpoint_rejects_unsafe_values(self):
        for value in (
            "",
            "ftp://example.test/v1",
            "http://api.example.test/v1",
            "https://user:pass@example.test/v1",
            "https://example.test/v1\nInjected: 1",
            "not a url",
        ):
            with self.subTest(value=value):
                _cleaned, error = llm_client.validate_ai_endpoint(value)
                self.assertTrue(error)

    def test_gemini_uses_header_and_never_puts_key_in_the_url(self):
        with patch.object(llm_client, "_http_json", return_value={
            "candidates": [{"content": {"parts": [{"text": '{"status": "ready"}'}]}}]
        }) as http_json:
            raw = llm_client._call_gemini("super-secret-key", "gemini-x", "sys", "user")
        self.assertEqual(raw, '{"status": "ready"}')
        url = http_json.call_args.args[0]
        self.assertNotIn("super-secret-key", url)
        self.assertNotIn("key=", url)
        self.assertEqual(http_json.call_args.kwargs["headers"]["x-goog-api-key"], "super-secret-key")

    def test_connection_probe_requires_valid_json_content(self):
        with patch.object(llm_client, "get_llm_config", return_value={}), \
             patch.object(llm_client, "_call_gemini", return_value="I am ready!"):
            res = llm_client.test_llm_connection("gemini", api_key="gem-test")
        self.assertFalse(res["valid"])
        self.assertNotIn("connected", res["message"].lower())
        self.assertIn("not valid json", res["message"].lower())

        with patch.object(llm_client, "get_llm_config", return_value={}), \
             patch.object(llm_client, "_call_gemini", return_value='{"status": "ready"}'):
            res = llm_client.test_llm_connection("gemini", api_key="gem-test")
        self.assertTrue(res["valid"])

    def test_connection_401_is_reported_as_authentication_failure(self):
        error = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 401, "Unauthorized", {}, None
        )
        with patch.object(llm_client, "get_llm_config", return_value={}), \
             patch.object(llm_client, "_call_gemini", side_effect=error):
            res = llm_client.test_llm_connection("gemini", api_key="secret-key-123456")
        self.assertFalse(res["valid"])
        self.assertIn("authentication failed", res["message"].lower())
        self.assertIn("401", res["message"])
        self.assertNotIn("connected", res["message"].lower())

    def test_connection_errors_redact_keys_and_url_credentials(self):
        secret = "secret-key-123456"
        failure = RuntimeError(f"POST https://api.example.test/v1?key={secret} failed")
        with patch.object(llm_client, "get_llm_config", return_value={}), \
             patch.object(llm_client, "_call_openai", side_effect=failure):
            res = llm_client.test_llm_connection("openai", api_key=secret)
        self.assertFalse(res["valid"])
        self.assertNotIn(secret, res["message"])
        self.assertIn("***", res["message"])


if __name__ == "__main__":
    unittest.main()
