"""Authorize the homeowner's SolarEdge site without logging tokens or access codes."""
from getpass import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
from secrets import compare_digest, token_urlsafe
from urllib.parse import parse_qs, urlencode, urlparse
import os
import re
import time
import webbrowser

from solaredge_v2 import call, save_token_state, secret_args

REDIRECT = "http://localhost:8080/oauth/callback"


def main():
    secret_args()
    client_id = os.getenv("SOLAREDGE_V2_CLIENT_ID") or input("SolarEdge application Client ID: ").strip()
    client_secret = os.getenv("SOLAREDGE_V2_CLIENT_SECRET") or getpass("SolarEdge application Client Secret: ").strip()
    if not client_id or not client_secret:
        raise RuntimeError("SolarEdge application credentials are required.")
    state = token_urlsafe(32)
    response = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path != "/oauth/callback":
                self.send_error(404)
                return
            args = parse_qs(parsed.query)
            received_state = args.get("state", [""])[0]
            code = args.get("code", [""])[0]
            site = args.get("site_id", [""])[0]
            if not compare_digest(state, received_state) or not code or not re.fullmatch("[0-9]+", site):
                self.send_error(400, "Authorization was not accepted. No credentials were stored.")
                return
            response.update(code=code, site_id=site)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"SolarEdge consent received. Return to the terminal to confirm it was saved.")

    url = "https://connect.solaredge.com/authorize?" + urlencode({
        "client_id": client_id, "scope": "SITE_DATA DEVICE_DATA",
        "redirect_uri": REDIRECT, "state": state,
    })
    with HTTPServer(("127.0.0.1", 8080), Callback) as server:
        server.timeout = 1
        if not webbrowser.open(url):
            print(url)  # Only the public client ID and random state, never a credential or received code.
        print("Choose your home site and approve read-only access in SolarEdge.")
        finish = time.monotonic() + 360
        while not response and time.monotonic() < finish:
            server.handle_request()
    if not response:
        raise RuntimeError("SolarEdge did not return a valid approval.")
    tokens = call("POST", "/oauth2/token", json={
        "grant_type": "authorization_code", "code": response["code"],
        "client_id": client_id, "client_secret": client_secret, "redirect_uri": REDIRECT,
    })
    if not tokens.get("refresh_token"):
        raise RuntimeError("SolarEdge did not issue a refresh token.")
    save_token_state({"site_id": response["site_id"], "refresh_token": tokens["refresh_token"]})
    print("Saved the authorization in private Secret Manager. No token was printed or committed.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except (ValueError, OSError, KeyError) as exc:
        raise SystemExit(f"SolarEdge setup failed ({type(exc).__name__}).") from None
