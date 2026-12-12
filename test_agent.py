import unittest, threading, tempfile
from unittest.mock import patch, MagicMock
from pathlib import Path
import actions, desktop, jarvis, providers as api


class Suite(unittest.TestCase):
    def test_claude(self):
        bot = jarvis.Assistant()
        items = [
            {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "get_system_info",
                        "id": "1",
                        "input": {},
                    }
                ],
                "stop_reason": "tool_use",
            },
            {
                "content": [{"type": "text", "text": "Получено"}],
                "stop_reason": "end_turn",
            },
        ]
        with patch.object(api, "post", side_effect=items) as send, patch.object(
            jarvis, "system_info", return_value={"CPU": "12%"}
        ) as stat:
            result = list(
                bot.reply(
                    "Проверь загрузку",
                    ["fake"],
                    {"provider": "Claude"},
                    lambda x: True,
                    threading.Event(),
                )
            )
            self.assertEqual(result, ["Получено"])
            stat.assert_called_once()
            self.assertEqual(
                send.call_args.args[2]["messages"][-1]["content"][0]["type"],
                "tool_result",
            )

    def test_binding(self):
        v = {}
        api.save_binding(v, "x", "https://example.org/v1/", "dummy")
        self.assertEqual(api.binding(v, "x", "https://example.org/v1"), "dummy")
        self.assertFalse(api.binding(v, "x", "https://example.net/v1"))
        for url in [
            "http://example.org",
            "https://example.org/v1?key=bad",
            "https://user@example.org/v1",
            "https://example.org/v1/audio/speech",
        ]:
            with self.assertRaises(ValueError):
                api.base(url)

    def test_tts(self):
        vault = {"eleven": "demo"}
        api.save_binding(vault, "voice_api", "https://example.org/v1", "other")
        with patch.object(api, "post", return_value=b"ID3!") as req:
            api.speech(api.ELEVEN, {"eleven_voice": "abc"}, vault, "Привет")
            self.assertEqual(req.call_args.args[1], "demo")
            api.speech(
                api.TTS,
                {
                    "voice_base": "https://example.org/v1",
                    "voice_name": "v",
                    "voice_model": "a",
                },
                vault,
                "тест",
            )
            self.assertEqual(
                req.call_args.args[:2], ("https://example.org/v1/audio/speech", "other")
            )

    def test_compat(self):
        with patch.object(
            api,
            "post",
            return_value={
                "choices": [{"message": {"content": "Привет"}, "finish_reason": "stop"}]
            },
        ) as call:
            msg = list(
                jarvis.Assistant().reply(
                    "Тест",
                    ["fake"],
                    {
                        "provider": api.CUSTOM,
                        "chat_base": "https://example.org/v1",
                        "tools": False,
                    },
                    lambda _: False,
                    threading.Event(),
                )
            )
            self.assertEqual(msg, ["Привет"])
            self.assertNotIn("tools", call.call_args.args[2])
            self.assertEqual(
                call.call_args.args[0], "https://example.org/v1/chat/completions"
            )

    def test_app(self):
        self.assertEqual(
            desktop.local_plan("Запиши в Блокнот: Тест", {})[0][1]["value"], "Тест"
        )
        self.assertEqual(
            desktop.local_plan("Разверни браузер", {})[0][1]["action"], "maximize"
        )
        with patch.object(actions, "new_office") as mock:
            bot = jarvis.Assistant()
            self.assertIn(
                "отклонено",
                list(
                    bot.reply(
                        "Напиши в Word: Привет",
                        [],
                        {},
                        lambda _: False,
                        threading.Event(),
                    )
                )[0],
            )
            mock.assert_not_called()

    def test_table(self):
        self.assertEqual(
            actions.table("Имя\tСтатус\nАнна"), (("Имя", "Статус"), ("Анна", ""))
        )
        with self.assertRaises(desktop.Invalid):
            actions.table("Имя\t=2+2")

    def test_pc(self):
        with patch.object(jarvis, "system_info", return_value={"CPU": "12%"}) as stat:
            bot = jarvis.Assistant()
            self.assertIn(
                "12%",
                list(
                    bot.reply(
                        "Озвучь состояние компьютера",
                        [],
                        {},
                        lambda _: False,
                        threading.Event(),
                    )
                )[0],
            )
            self.assertTrue(bot.pc_reply)


if __name__ == "__main__":
    unittest.main()
