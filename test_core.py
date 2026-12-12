"""Offline regression checks. No calls to Google and no audio device required."""

import unittest, tempfile, threading, os
from pathlib import Path
from unittest.mock import patch
import desktop as d
import jarvis as c
from google.genai import models, types as t


def reply(*parts):
    return t.GenerateContentResponse(
        candidates=[
            t.Candidate(
                content=t.Content(
                    role="model",
                    parts=[t.Part(text=x) if isinstance(x, str) else x for x in parts],
                ),
                finish_reason="STOP",
            )
        ]
    )


def call(name, **params):
    return t.Part.from_function_call(name=name, args=params)


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()
        self.cfg = {"model": "gemini-2.5-flash"}
        loc = patch.object(c, "HOME", self.path)
        loc.start()
        self.addCleanup(loc.stop)
        self.log = []
        self.bot = c.Assistant(self.log.append)
        self.stop = threading.Event()
        self.tools = d.Tools(
            self.path, self.cfg, lambda _: True, self.stop, self.log.append, lambda: {}
        )

    def ask(self, msg, confirm=lambda x: True, keys=("test-only",)):
        return "".join(self.bot.reply(msg, keys, self.cfg, confirm, self.stop))

    def test_agent_sequence(self):
        folder = self.path / "Notes"
        folder.mkdir()
        with patch.object(
            models.Models,
            "generate_content",
            side_effect=[
                reply(call("make_folder", path="Notes/Проект")),
                reply(
                    call("write_file", path="Notes/Проект/План.txt", content="Встреча")
                ),
                reply("Сохранено"),
            ],
        ) as mock:
            self.assertEqual(self.ask("Сделай папку и запиши план"), "Сохранено")
            self.assertEqual(
                (folder / "Проект" / "План.txt").read_text("utf8"), "Встреча"
            )
            request = mock.call_args.kwargs
            self.assertEqual(len(request["config"].tools[0].function_declarations), 16)
            self.assertTrue(request["config"].automatic_function_calling.disable)
            self.assertEqual(
                request["contents"][-1].parts[0].function_response.name, "write_file"
            )
            self.assertEqual(len(self.log), 2)

    def test_denied(self):
        with patch.object(
            models.Models,
            "generate_content",
            return_value=reply(
                call("write_file", path="Notes/A.txt", content="A"),
                call("write_file", path="Notes/B.txt", content="B"),
            ),
        ) as mock:
            self.assertIn("отклонено", self.ask("Напиши два файла", lambda x: False))
            self.assertEqual(mock.call_count, 1)
            self.assertFalse((self.path / "Notes").exists())

    def test_voice(self):
        with patch.object(
            models.Models,
            "generate_content",
            return_value=reply("Заметка Голос: купить молоко"),
        ) as mock:
            self.ask(t.Part.from_bytes(data=b"fake", mime_type="audio/wav"))
            self.assertEqual(mock.call_count, 1)
            self.assertFalse(mock.call_args.kwargs["config"].tools)
            self.assertEqual(
                (self.path / "Notes" / "Голос.txt").read_text("utf8"), "купить молоко"
            )
            self.assertFalse(self.bot.history)

    def test_local(self):
        self.assertEqual(
            len(d.local_plan("Джарвис, открой блокнот и калькулятор.", {})), 2
        )
        self.assertEqual(d.local_plan("Открой Блокнот и сделай что угодно", {}), [])
        self.assertIn("Сохранено", self.ask("Заметка Пример: привет", keys=[]))
        self.assertIn("существует", self.ask("Заметка Пример: замена", keys=[]))
        self.assertEqual(
            (self.path / "Notes" / "Пример.txt").read_text("utf8"), "привет"
        )

    def test_files(self):
        run = self.tools.run
        run("write_file", dict(path="Notes/A.txt", content="первый"))
        run(
            "transfer",
            dict(operation="copy", source="Notes/A.txt", destination="Notes/B.txt"),
        )
        self.assertEqual(
            len(run("search_files", dict(folder="Notes", pattern="*.txt"))["files"]), 2
        )
        self.assertEqual(run("read_text", dict(path="Notes/B.txt"))["data"], "первый")
        if os.name == "nt":
            run(
                "transfer",
                dict(operation="move", source="Notes/B.txt", destination="Notes/C.txt"),
            )
            self.assertFalse((self.path / "Notes" / "B.txt").exists())
        with self.assertRaises(d.StopTask):
            run("read_text", dict(path="Notes/B.txt"))

    def test_limits(self):
        for x in (
            "../x",
            "Downloads/../x",
            "Notes/.abc",
            "Notes/CON.txt",
            "Notes/a:b",
            "Notes/abc.",
            "Notes/x\\..\\a",
            "C:/Users/foo",
            "//computer/share",
        ):
            with self.assertRaises(d.Invalid):
                d.safe_path(x, self.path)
        for name, args in [
            ("open_url_or_app", dict(target="file:///test")),
            ("open_url_or_app", dict(target="https://user@example.org/")),
            ("write_file", dict(path="Notes/x.bat", content="test")),
            ("run_command", {}),
        ]:
            with self.assertRaises(d.StopTask):
                self.tools.run(name, args)

    def test_disable(self):
        self.cfg["tools"] = False
        with patch.object(
            models.Models,
            "generate_content",
            return_value=reply(call("write_file", path="Notes/A.txt", content="A")),
        ) as mock:
            self.assertIn("отключены", self.ask("Заметка A: A"))
            self.assertFalse(mock.call_args.kwargs["config"].tools)
            self.assertFalse((self.path / "Notes").exists())

    def test_cancel(self):
        def cancel(q):
            self.stop.set()
            return True

        self.assertEqual(self.ask("Заметка План: тест", cancel), "")
        self.assertFalse((self.path / "Notes").exists())

    def test_history(self):
        with patch.object(models.Models, "generate_content", return_value=reply("Ок")):
            for _ in range(11):
                self.assertEqual(self.ask("Вопрос"), "Ок")
            self.assertEqual(len(self.bot.history), 20)
            self.ask([t.Part.from_text(text="doc"), "поясни"])
            self.assertEqual(self.bot.history, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
