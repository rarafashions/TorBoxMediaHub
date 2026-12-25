import json
import unittest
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
        self.assertTrue(res["fallback"])
        self.assertEqual(res["data"], {"recovered": True})
        self.assertIn("connection refused", res["error"])


if __name__ == "__main__":
    unittest.main()
