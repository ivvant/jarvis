import os, threading, unittest, json
from unittest.mock import patch
import conversation as v, desktop, jarvis
from google.genai import types


class Tests(unittest.TestCase):
    def test_segment(self):
        d = v.Detector(16000, 200, 900)
        silent = bytes(960)
        speech = b"\x00\x08" * 480
        for _ in range(80):
            d.feed(silent)
        d.feed(speech)
        for _ in range(20):
            d.feed(silent)
        self.assertFalse(d.started)
        for _ in range(30):
            d.feed(speech)
        self.assertTrue(d.started)
        for _ in range(29):
            d.feed(silent)
        self.assertFalse(d.done)
        d.feed(silent)
        self.assertTrue(d.done)
        self.assertLess(len(d.frames), 82)

    def test_browser(self):
        with patch.object(desktop, "launch_browser") as browser, patch.object(
            v, "api", side_effect=AssertionError
        ):
            a = jarvis.Assistant()
            for approve in (False, True):
                list(
                    a.reply(
                        "Джарвис, открой браузер!",
                        [],
                        {"provider": "Локально"},
                        lambda _: approve,
                        threading.Event(),
                    )
                )
            browser.assert_called_once()

    def test_custom(self):
        self.assertEqual(
            desktop.local_plan(
                "открой мой плеер", {"apps": {"Мой плеер": "unused.exe"}}
            )[0][1]["target"],
            "Мой плеер",
        )
        self.assertEqual(
            desktop.local_plan("открой браузер и проводник", {}),
            [
                ("open_url_or_app", {"target": "browser"}),
                ("open_url_or_app", {"target": "explorer"}),
            ],
        )
        self.assertEqual(desktop.local_plan("Открой браузер", {"tools": False}), [])

    def test_openai(self):
        res = [
            {"text": "Проверь состояние"},
            {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "one",
                                    "type": "function",
                                    "function": {
                                        "name": "get_system_info",
                                        "arguments": "{}",
                                    },
                                }
                            ]
                        },
                    }
                ]
            },
            {
                "choices": [
                    {"finish_reason": "stop", "message": {"content": "Всё хорошо"}}
                ]
            },
            b"MP3",
        ]
        with patch.object(v, "api", side_effect=res) as mock:
            a = jarvis.Assistant()
            response = list(
                a.reply(
                    types.Part.from_bytes(data=b"fake", mime_type="audio/wav"),
                    ["dummy"],
                    {"provider": "OpenAI"},
                    lambda _: True,
                    threading.Event(),
                )
            )
            self.assertEqual(response, ["Всё хорошо"])
            self.assertEqual(len(a.oa_history), 2)
            self.assertEqual(
                mock.call_args.kwargs["json"]["messages"][-1]["role"], "tool"
            )
            self.assertEqual(v.speak("dummy", "Привет", "marin"), b"MP3")
            self.assertEqual(
                [x.args[1] for x in mock.call_args_list],
                [
                    "audio/transcriptions",
                    "chat/completions",
                    "chat/completions",
                    "audio/speech",
                ],
            )

    def test_local_audio(self):
        with patch.object(v, "offline", return_value="открой браузер"), patch.object(
            v, "api", side_effect=AssertionError
        ), patch.object(desktop, "launch_browser") as launch:
            a = jarvis.Assistant()
            list(
                a.reply(
                    types.Part.from_bytes(data=b"fake", mime_type="audio/wav"),
                    ["dummy"],
                    {"provider": "OpenAI", "stt": "Vosk"},
                    lambda _: True,
                    threading.Event(),
                )
            )
            launch.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
