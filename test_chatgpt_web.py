"""ChatGPT (веб): вход с постоянным профилем и потоковый ответ — на поддельной локальной
странице с теми же селекторами, что у chatgpt.com. Сеть и аккаунт OpenAI не нужны.

Требуется: pip install playwright && python -m playwright install chromium
"""

import http.server
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import chatgpt_web


class DefaultBrowserTest:
    def run(self):
        # Verify the OS URL handler gets the normalized target, without launching
        # an actual browser in the test environment.
        class FakeShellExecute:
            def __init__(self, result):
                self.result = result
                self.calls = []
            def __call__(self, *args):
                self.calls.append(args)
                return self.result

        assert chatgpt_web.ChatGPTWeb(Path("."), browser="auto")._channels() == ["chromium", "msedge", "chrome"]
        assert chatgpt_web.ChatGPTWeb(Path("."), browser="chrome")._channels() == ["chrome", "chromium", "msedge"]

        fake_shell = FakeShellExecute(42)
        with patch.object(chatgpt_web.sys, "platform", "win32"):
            with patch.object(chatgpt_web.ctypes, "windll", create=True) as windll:
                windll.shell32.ShellExecuteW = fake_shell
                assert chatgpt_web.open_in_default_browser("chatgpt.com") is True
        assert fake_shell.calls[0][2] == "https://chatgpt.com"

        fake_shell.result = 31
        with patch.object(chatgpt_web.sys, "platform", "win32"):
            with patch.object(chatgpt_web.ctypes, "windll", create=True) as windll:
                windll.shell32.ShellExecuteW = fake_shell
                try:
                    chatgpt_web.open_in_default_browser("chatgpt.com")
                except chatgpt_web.ChatGPTError as exc:
                    assert "код 31" in str(exc)
                else:
                    raise AssertionError("Windows ShellExecute failure must not report success")

        with patch.object(chatgpt_web.sys, "platform", "linux"):
            with patch.object(chatgpt_web.webbrowser, "open", return_value=True) as opener:
                assert chatgpt_web.open_in_default_browser("https://chatgpt.com/") is True
                opener.assert_called_once_with("https://chatgpt.com", new=2, autoraise=True)


PAGE = """<!doctype html><html><body>
<div id="nav"></div><div id="log"></div>
<div id="prompt-textarea" contenteditable="true" style="border:1px solid #888;min-height:30px"></div>
<button data-testid="send-button" onclick="send()">send</button>
<script>
const logged = document.cookie.includes('auth=1');
if (!logged) {
  const b = document.createElement('button'); b.dataset.testid = 'login-button'; b.textContent = 'Log in';
  document.getElementById('nav').appendChild(b);
  // «пользователь» входит через 1.5 с
  setTimeout(() => { document.cookie = 'auth=1; max-age=86400; path=/'; location.reload(); }, 1500);
} else {
  const p = document.createElement('div'); p.dataset.testid = 'profile-button'; p.textContent = 'me';
  document.getElementById('nav').appendChild(p);
}
function send() {
  const box = document.getElementById('prompt-textarea');
  const q = box.innerText.trim(); box.innerText = '';
  const u = document.createElement('div'); u.dataset.messageAuthorRole = 'user'; u.innerText = q;
  document.getElementById('log').appendChild(u);
  const stop = document.createElement('button'); stop.dataset.testid = 'stop-button'; stop.textContent='stop';
  document.body.appendChild(stop);
  const a = document.createElement('div'); a.dataset.messageAuthorRole = 'assistant';
  document.getElementById('log').appendChild(a);
  const words = ('Ответ на: ' + q.split('\\n').pop()).split(' ');
  let i = 0;
  const t = setInterval(() => { a.innerText += (i ? ' ' : '') + words[i++]; if (i >= words.length) { clearInterval(t); stop.remove(); } }, 150);
}
document.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
</script></body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


DefaultBrowserTest().run()

server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}"

with tempfile.TemporaryDirectory() as tmp:
    web = chatgpt_web.ChatGPTWeb(Path(tmp), url, browser="chromium", show=False)
    assert web.status() is False, "до входа должен быть не залогинен"
    statuses = []
    assert web.login(wait_seconds=30, on_status=statuses.append) is True, statuses
    deltas = []
    t = time.time()
    answer = web.ask("[Ты — JARVIS]\n\nпривет мир", on_delta=deltas.append)
    assert answer == "Ответ на: привет мир", answer
    assert "".join(deltas) == answer and len(deltas) > 1, deltas
    web.close()
    # Новый экземпляр (как после перезапуска приложения) — сессия сохранена в профиле.
    web2 = chatgpt_web.ChatGPTWeb(Path(tmp), url, browser="chromium", show=False)
    assert web2.status() is True, "сессия не сохранилась между запусками"
    # Regression: a user may close the visible window or Chromium may close the
    # page. A subsequent status/ask must reopen the persistent context, not reuse
    # Playwright's stale page and raise "Target page, context or browser has been closed".
    web2._call(lambda: web2._page.close())
    assert web2.status() is True, "закрытая страница не восстановилась с сохранённой сессией"
    # Also simulate a browser/context crash or external shutdown.
    web2._call(lambda: web2._ctx.close())
    assert web2.status() is True, "закрытый контекст не восстановился с сохранённой сессией"
    web2.close()
    print("chatgpt web OK:", answer, f"({len(deltas)} фрагментов, {time.time() - t:.1f} c)")
server.shutdown()
