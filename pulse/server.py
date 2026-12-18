import base64
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from .config import ROOT
from .exchange import pack


def page(data=None):
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    initial = pack(data).decode().replace("<", r"\u003c") if data else "null"
    return (html.replace("/*THEME*/", (web / "style.css").read_text(encoding="utf-8"))
            .replace("/*SCRIPT*/", (web / "app.js").read_text(encoding="utf-8"))
            .replace("/*INITIAL*/null", initial)).encode("utf-8")


def serve(port, password, snapshot):
    auth = b"Basic " + base64.b64encode(("pulse:" + password).encode())
    html = page()

    class Dashboard(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), auth):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="Pulse"')
                self.end_headers()
                return
            if self.path == "/":
                output, mime = html, "text/html"
            elif self.path == "/state":
                output, mime = pack(snapshot()), "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(output)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; img-src data:; "
                             "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(output)

    server = ThreadingHTTPServer(("127.0.0.1", port), Dashboard)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
