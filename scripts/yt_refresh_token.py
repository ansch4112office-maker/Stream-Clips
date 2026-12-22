"""Holt lokal einen YouTube-Refresh-Token (OAuth 2.0) fuer einen Kanal. Nur Standardbibliothek.

Aufruf:
  python scripts/yt_refresh_token.py --client-id DEINE_ID --client-secret DEIN_SECRET
  (oder Client-ID und Secret vorher als YT_CLIENT_ID / YT_CLIENT_SECRET in die Umgebung legen)

Ablauf:
  1. Das Skript startet einen kleinen HTTP-Server auf http://localhost:8080/.
  2. Es oeffnet die Google-Anmeldung im Browser (die URL wird auch angezeigt).
  3. Melde dich mit dem Google-Konto an, dem der gewuenschte YouTube-Kanal gehoert, und waehle
     dort ggf. das Marken-Konto/den Kanal aus. Nur dafuer gilt der Token.
  4. Google leitet auf http://localhost:8080/ zurueck. Das Skript tauscht den Code gegen einen
     Refresh-Token und zeigt ihn an. Der Token wird NICHT gespeichert.

Voraussetzung: Beim verwendeten OAuth-Client (Google Cloud Console -> Google Auth Platform ->
Clients) muss unter "Authorized redirect URIs" http://localhost:8080/ eingetragen sein. Der
Eintrag fuer den Playground (https://developers.google.com/oauthplayground) kann bleiben.

Der App-Name im Google-Zustimmungsbildschirm ist nur der Name der OAuth-App. Er bestimmt nicht
den YouTube-Kanal. Den Kanal bestimmst du beim Anmelden. Wenn "Google hat diese App nicht
ueberprueft" erscheint: Erweitert -> Weiter.
"""
import argparse
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE_STANDARD = "https://www.googleapis.com/auth/youtube.upload"
REDIRECT_PFAD = "/"
WARTE_SEKUNDEN = 300


def weiterleitung(pfad="/"):
    return f"http://localhost:{PORT}{pfad}"


class _Handler(BaseHTTPRequestHandler):
    """Nimmt die Rueckleitung von Google an und merkt sich code/state/error."""

    def do_GET(self):  # noqa: N802
        teile = urllib.parse.urlparse(self.path)
        if teile.path != REDIRECT_PFAD:
            self.send_response(404)
            self.end_headers()
            return
        params = urllib.parse.parse_qs(teile.query)
        self.server.google_antwort = {k: v[0] for k, v in params.items()}
        ok = "code" in self.server.google_antwort
        text = (
            "Fertig. Du kannst dieses Fenster schliessen und zum Terminal zurueckgehen."
            if ok else
            "Die Anmeldung hat nicht geklappt. Schau in das Terminal."
        )
        body = ("<!doctype html><meta charset='utf-8'><p>" + text + "</p>").encode("utf-8")
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keine Server-Logs im Terminal
        return


class _Server(HTTPServer):
    allow_reuse_address = True

    def __init__(self, addr, handler):
        super().__init__(addr, handler)
        self.google_antwort = None


def _tausche_code(code, client_id, client_secret):
    daten = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": weiterleitung(REDIRECT_PFAD),
        "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL, data=daten, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            text = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            text = ""
        raise SystemExit(f"Token-Austausch fehlgeschlagen: HTTP {e.code}: {text[:400]}")


def _zeige_kanal(refresh, client_id, client_secret):
    """Fragt mit dem Refresh-Token den Kanalnamen ab (braucht Scope youtube.readonly)."""
    daten = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL, data=daten, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            access = json.load(r).get("access_token", "")
    except urllib.error.HTTPError as e:
        print("Kanal-Pruefung: Access-Token fehlgeschlagen (HTTP %s)." % e.code)
        return
    if not access:
        print("Kanal-Pruefung: kein Access-Token erhalten.")
        return
    url = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + access})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            items = json.load(r).get("items", [])
    except urllib.error.HTTPError as e:
        if e.code == 403:
            print("Kanal-Pruefung: Scope fehlt. Skript mit --kanal und Scope youtube.readonly laufen lassen.")
        else:
            print("Kanal-Pruefung fehlgeschlagen: HTTP %s." % e.code)
        return
    if not items:
        print("Kanal-Pruefung: kein Kanal gefunden (Konto hat keinen YouTube-Kanal).")
        return
    for item in items:
        sn = item.get("snippet", {})
        print("Kanal laut Token: %s (ID: %s)" % (sn.get("title", "?"), item.get("id", "?")))


def main(argv=None):
    global PORT
    ap = argparse.ArgumentParser(description="YouTube-Refresh-Token lokal holen.")
    ap.add_argument("--client-id", default=os.environ.get("YT_CLIENT_ID", ""))
    ap.add_argument("--client-secret", default=os.environ.get("YT_CLIENT_SECRET", ""))
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--scope", default=SCOPE_STANDARD)
    ap.add_argument("--kanal", action="store_true",
                    help="Nach dem Anmelden den Kanalnamen anzeigen (braucht zusaetzlich "
                         "den Scope youtube.readonly)")
    args = ap.parse_args(argv)
    if not args.client_id or not args.client_secret:
        print("Client-ID und Client-Secret fehlen. Als --client-id/--client-secret oder in "
              "YT_CLIENT_ID/YT_CLIENT_SECRET angeben.")
        return 2
    PORT = args.port
    scope = args.scope
    if args.kanal and scope == SCOPE_STANDARD:
        scope = SCOPE_STANDARD + " https://www.googleapis.com/auth/youtube.readonly"

    server = _Server(("127.0.0.1", PORT), _Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    state = secrets.token_urlsafe(24)
    query = urllib.parse.urlencode({
        "client_id": args.client_id,
        "redirect_uri": weiterleitung(REDIRECT_PFAD),
        "response_type": "code",
        "scope": scope,
        "access_type": "offline",
        "prompt": "consent",  # erzwingt einen neuen Refresh-Token
        "state": state,
    })
    url = AUTH_URL + "?" + query
    print("Oeffne die Google-Anmeldung im Browser ...")
    print("Falls sich nichts oeffnet, diese URL im Browser aufrufen:")
    print(url)
    print()
    print("Wichtig: Melde dich mit dem Konto des gewuenschten Kanals an und waehle dort ggf. das")
    print("richtige Marken-Konto aus. Warte auf die Rueckleitung auf http://localhost:%d/ ..." % PORT)
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        pass

    import time
    ende = time.time() + WARTE_SEKUNDEN
    while server.google_antwort is None and time.time() < ende:
        time.sleep(0.2)
    server.google_antwort = server.google_antwort or {}
    antwort = server.google_antwort
    server.shutdown()
    server.server_close()

    if not antwort:
        print("Zeit abgelaufen: keine Rueckleitung von Google. Nochmal versuchen.")
        return 1
    if antwort.get("error"):
        print("Google hat abgelehnt:", antwort.get("error"), antwort.get("error_description", ""))
        return 1
    if antwort.get("state") != state:
        print("State passt nicht (abgebrochen oder falsche Rueckleitung).")
        return 1
    if not antwort.get("code"):
        print("Kein Code in der Rueckleitung.")
        return 1

    token = _tausche_code(antwort["code"], args.client_id, args.client_secret)
    refresh = token.get("refresh_token")
    if not refresh:
        print("Kein Refresh-Token erhalten. Antwort ohne Token:", sorted(token.keys()))
        print("Nochmal versuchen. Es muss ein Konto/Kanal sein, das/das noch nicht zugestimmt hat.")
        return 1
    if args.kanal:
        _zeige_kanal(refresh, args.client_id, args.client_secret)
    print()
    print("Refresh-Token fuer diesen Kanal (nicht weitergeben, nicht ins Repo):")
    print()
    print(refresh)
    print()
    print("Fuer Kanal 2 in GitHub als Secret YT2_REFRESH_TOKEN eintragen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
