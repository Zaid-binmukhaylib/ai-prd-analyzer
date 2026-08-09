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

    def test_first_json_attempt_keeps_the_requested_temperature(self):
        with patch.object(
            qwen_vl_service,
            "_retry_request",
            return_value='{"value": 1}',
        ) as retry_request:
            qwen_vl_service._extract_json_from_messages([], 0.0)

        self.assertEqual(retry_request.call_args.args[1], 0.0)

    def test_json_retry_raises_temperature_off_the_broken_reply(self):
        # A retry at temperature 0 would reproduce the same unparseable text.
        replies = ["not json at all", '{"value": 1}']

        with patch.object(
            qwen_vl_service,
            "_retry_request",
            side_effect=replies,
        ) as retry_request:
            result = qwen_vl_service._extract_json_from_messages([], 0.0)

        self.assertEqual(result, {"value": 1})
        self.assertEqual(retry_request.call_count, 2)
        self.assertEqual(retry_request.call_args_list[0].args[1], 0.0)
        self.assertGreater(retry_request.call_args_list[1].args[1], 0.0)

    def test_json_retry_shows_the_model_its_broken_reply(self):
        original = [{"role": "user", "content": "prompt"}]

        with patch.object(
            qwen_vl_service,
            "_retry_request",
            side_effect=["not json at all", '{"value": 1}'],
        ) as retry_request:
            qwen_vl_service._extract_json_from_messages(original, 0.0)

        retry_messages = retry_request.call_args_list[1].args[0]

        self.assertEqual(retry_messages[0], original[0])
        self.assertEqual(retry_messages[1]["role"], "assistant")
        self.assertEqual(retry_messages[1]["content"], "not json at all")
        self.assertEqual(retry_messages[2]["role"], "user")
        self.assertIn("JSON", retry_messages[2]["content"])
        self.assertEqual(original, [{"role": "user", "content": "prompt"}])

    def test_json_retry_truncates_a_huge_broken_reply(self):
        with patch.object(
            qwen_vl_service,
            "_retry_request",
            side_effect=["x" * 50000, '{"value": 1}'],
        ) as retry_request:
            qwen_vl_service._extract_json_from_messages([], 0.0)

        echoed = retry_request.call_args_list[1].args[0][0]["content"]
        self.assertEqual(len(echoed), qwen_vl_service._ECHOED_REPLY_LIMIT)

    def test_json_extraction_reports_the_last_parse_failure(self):
        with patch.object(
            qwen_vl_service,
            "_retry_request",
            return_value="still not json",
        ):
            with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
                qwen_vl_service._extract_json_from_messages([], 0.0)


if __name__ == "__main__":
    unittest.main()
