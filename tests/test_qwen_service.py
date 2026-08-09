import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch


os.environ.setdefault("OPENROUTER_API_KEY", "test-key")

from services import qwen_vl_service


class QwenServiceTests(unittest.TestCase):
    def test_request_uses_non_streaming_completion(self):
        completion = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=" response ")
                )
            ]
        )

        with patch.object(
            qwen_vl_service.client.chat.completions,
            "create",
            return_value=completion,
        ) as create:
            response = qwen_vl_service._send_request(
                [{"role": "user", "content": "prompt"}],
                0.0,
            )

        self.assertIs(response, completion)
        self.assertFalse(create.call_args.kwargs["stream"])
        self.assertEqual(create.call_args.kwargs["temperature"], 0.0)

    def test_diagram_runs_use_their_own_temperature(self):
        completion = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content='{"diagrams": []}')
                )
            ]
        )

        with patch.object(
            qwen_vl_service.client.chat.completions,
            "create",
            return_value=completion,
        ) as create:
            qwen_vl_service._retry_request(
                [{"role": "user", "content": "prompt"}],
                0.3,
            )

        self.assertEqual(create.call_args.kwargs["temperature"], 0.3)

    def test_response_content_is_trimmed(self):
        completion = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=" response ")
                )
            ]
        )

        self.assertEqual(
            qwen_vl_service._read_response(completion),
            "response",
        )

    def test_json_extraction_uses_retry_request(self):
        with patch.object(
            qwen_vl_service,
            "_retry_request",
            return_value='{"value": 1}',
        ):
            result = qwen_vl_service._extract_json_from_messages([], 0.0)

        self.assertEqual(result, {"value": 1})


if __name__ == "__main__":
    unittest.main()
