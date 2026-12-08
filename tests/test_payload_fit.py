from __future__ import annotations

import base64
import copy
import io
import random
import unittest

from PIL import Image

from copilot_lan_bridge.payload_fit import (
    _OMITTED_IMAGE_NOTICE,
    fit_chat_payload,
    serialized_json_size,
)


def _noisy_png_data_url(width: int, height: int, seed: int) -> str:
    rng = random.Random(seed)
    raw_pixels = bytes(rng.getrandbits(8) for _ in range(width * height * 3))
    image = Image.frombytes("RGB", (width, height), raw_pixels)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


class PayloadFitTests(unittest.TestCase):
    def test_small_payload_is_returned_unchanged(self) -> None:
        body = {
            "model": "gemini-test",
            "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}],
        }
        result = fit_chat_payload(body, target_bytes=4096)
        self.assertIs(result, body)

    def test_oversized_images_are_reencoded_below_target(self) -> None:
        img1 = _noisy_png_data_url(360, 360, seed=1)
        img2 = _noisy_png_data_url(360, 360, seed=2)
        body = {
            "model": "gemini-test",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "compare these"},
                        {"type": "image_url", "image_url": {"url": img1}},
                        {"type": "image_url", "image_url": {"url": img2}},
                    ],
                }
            ],
        }
        original = copy.deepcopy(body)
        original_size = serialized_json_size(body)
        target = original_size // 4

        fitted = fit_chat_payload(body, target_bytes=target)

        self.assertEqual(body, original)
        self.assertLessEqual(serialized_json_size(fitted), target)
        parts = fitted["messages"][0]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": "compare these"})
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertTrue(parts[2]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_oldest_images_are_dropped_when_compression_alone_is_insufficient(self) -> None:
        img_old = _noisy_png_data_url(200, 200, seed=3)
        img_new = _noisy_png_data_url(200, 200, seed=4)
        body = {
            "model": "gemini-test",
            "messages": [
                {"role": "user", "content": [{"type": "image_url", "image_url": {"url": img_old}}]},
                {"role": "assistant", "content": "noted"},
                {"role": "user", "content": [{"type": "image_url", "image_url": {"url": img_new}}]},
            ],
        }
        single_compressed = fit_chat_payload(
            {"model": "gemini-test", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": img_new}}]}]},
            target_bytes=1,
        )
        # Choose a tight budget that can hold one compressed image plus overhead, but not both.
        # First check compressed size of one image by forcing minimal JPEG size via target_bytes.
        one_img_only = fit_chat_payload(
            {
                "model": "gemini-test",
                "messages": [
                    {"role": "user", "content": [{"type": "text", "text": _OMITTED_IMAGE_NOTICE}]},
                    {"role": "assistant", "content": "noted"},
                    {"role": "user", "content": [{"type": "image_url", "image_url": {"url": img_new}}]},
                ],
            },
            target_bytes=20000,
        )
        self.assertEqual(single_compressed["messages"][0]["content"][0]["text"], _OMITTED_IMAGE_NOTICE)
        tight_target = serialized_json_size(one_img_only) + 200
        # Ensure both compressed images together exceed tight_target.
        both_compressed = fit_chat_payload(body, target_bytes=tight_target)

        self.assertLessEqual(serialized_json_size(both_compressed), tight_target)
        self.assertEqual(
            both_compressed["messages"][0]["content"][0],
            {"type": "text", "text": _OMITTED_IMAGE_NOTICE},
        )
        self.assertEqual(both_compressed["messages"][2]["content"][0]["type"], "image_url")


if __name__ == "__main__":
    unittest.main()
