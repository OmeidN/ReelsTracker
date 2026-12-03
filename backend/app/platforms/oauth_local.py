"""Run an OAuth authorization-code flow from the terminal: open the browser, catch the
redirect on a local port, return the code."""
from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def catch_code(auth_url: str, params: dict, port: int, path: str = "/callback", timeout: int = 300) -> dict:
    """Open auth_url?params in the browser and wait for ?code=&state= on 127.0.0.1:port/path."""
    state = secrets.token_urlsafe(24)
    params = {**params, "state": state}
    result: dict = {}
    done = threading.Event()

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            if u.path != path:
                self.send_response(404)
                self.end_headers()
                return
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            result.update(q)
            ok = q.get("state") == state and ("code" in q or "auth_code" in q)
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            msg = "Connected. You can close this tab and go back to the terminal." if ok else \
                f"Authorization failed: {q.get('error_description') or q.get('error') or 'state mismatch'}"
            self.wfile.write(f"<html><body style='font-family:sans-serif'>{msg}</body></html>".encode())
            done.set()

        def log_message(self, *a):  # silence
            pass

    srv = HTTPServer(("127.0.0.1", port), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    url = f"{auth_url}?{urlencode(params)}"
    print(f"\nOpening your browser to authorize. If it doesn't open, visit:\n\n  {url}\n")
    webbrowser.open(url)
    if not done.wait(timeout):
        srv.shutdown()
        raise TimeoutError("No authorization received within 5 minutes")
    srv.shutdown()
    if result.get("state") != state:
        raise RuntimeError("OAuth state mismatch; try again")
    if "code" not in result and "auth_code" not in result:
        raise RuntimeError(f"Authorization failed: {result}")
    return result
