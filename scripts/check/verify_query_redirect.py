"""Exercise the production fetch redirect policy in Qt against loopback only."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

requests = []


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        requests.append(("GET", self.path))
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b'<link rel="icon" href="data:,">')

    def do_POST(self):
        requests.append(("POST", self.path))
        self.send_response(302)
        self.send_header("Location", "/login?fixture=private")
        self.end_headers()


def wait(predicate):
    limit = time.monotonic() + 8
    while not predicate():
        app.processEvents()
        if time.monotonic() > limit:
            raise TimeoutError(requests)
        time.sleep(.01)


app = QApplication([])
profile = QWebEngineProfile()
page = QWebEnginePage(profile)
loaded = []
page.loadFinished.connect(loaded.append)
source = Path("src/sjtu_course_watch/resources/extension/query-transport.js").read_text()
with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page.load(QUrl(f"http://127.0.0.1:{server.server_port}/"))
        wait(lambda: loaded)
        assert loaded == [True]
        page.runJavaScript(source + """
            SJTUQueryTransport.request('list',{}).then(
                () => document.title='unexpected',
                e => document.title=e.kind+':'+e.message);
        """)
        wait(lambda: page.title().startswith('auth:') or page.title() == 'unexpected')
        assert page.title().startswith("auth:") and "private" not in page.title()
        assert requests == [("GET", "/"), ("POST", "/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html?gnmkdm=N253512")], requests
        print("PASS Qt intercepted 302, no login navigation or request replay")
    finally:
        server.shutdown()
        del page
        del profile
