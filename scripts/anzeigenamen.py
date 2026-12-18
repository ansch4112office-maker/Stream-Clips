"""Anzeigenamen der Streamer (fuer Titel, Hashtags und Beschreibung) und Twitch-VOD-Daten.

Quellen in dieser Reihenfolge:
1. data/anzeigenamen.json: Login -> Anzeigename (oder Objekt mit "name"/"hashtag"). Von Hand
   pflegbar, damit Namen wie "Montana Black" oder "Hugo" stimmen.
2. Twitch-API (Helix /users?login=..., display_name), nur wenn TWITCH_CLIENT_ID und
   TWITCH_CLIENT_SECRET gesetzt sind.
3. Fallback: der Login selbst.

Dazu liefert vod_info(vod_id) Titel und Kategorie eines VODs aus Helix /videos (fuer die
Titelerkennung von Spiel und Event). Jeder Netzwerk- oder API-Fehler wird still abgefangen:
das Skript bricht nie ab und gibt immer einen brauchbaren Namen zurueck.

Aufruf als Skript: python scripts/anzeigenamen.py <login>   (gibt den Anzeigenamen aus)
"""
import json
import os
import sys
import urllib.parse
import urllib.request

DATEI = "data/anzeigenamen.json"
TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
HELIX = "https://api.twitch.tv/helix/"
TIMEOUT = 10

_token = None


def _pfad(pfad=None):
    return pfad or DATEI


def laden(pfad=None):
    """Inhalt der Ueberschreib-Datei als dict (Login klein -> Eintrag). Fehlt sie: {}."""
    try:
        with open(_pfad(pfad), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    return {str(k).strip().lower(): v for k, v in d.items()
            if not str(k).startswith("_")}


def eintrag(login, pfad=None):
    """Eintrag fuer einen Login (case-insensitiv) oder None."""
    return laden(pfad).get(str(login or "").strip().lower())


def _aus_eintrag(wert):
    """(name, hashtag) aus einem Eintrag: String oder Objekt mit name/hashtag/titel."""
    if isinstance(wert, dict):
        name = str(wert.get("name") or wert.get("titel") or wert.get("title") or "").strip()
        tag = str(wert.get("hashtag") or "").strip()
        return name, tag
    return str(wert or "").strip(), ""


def override(login, pfad=None):
    """(Name, Hashtag) aus data/anzeigenamen.json; leere Strings, wenn nichts eingetragen ist."""
    name, tag = _aus_eintrag(eintrag(login, pfad))
    return name, tag


def _twitch_token():
    """App-Access-Token (client_credentials), gecacht; None wenn Zugangsdaten fehlen/Fehler."""
    global _token
    if _token:
        return _token
    cid = os.environ.get("TWITCH_CLIENT_ID", "").strip()
    secret = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
    if not (cid and secret):
        return None
    body = urllib.parse.urlencode(
        {"client_id": cid, "client_secret": secret, "grant_type": "client_credentials"}
    ).encode()
    try:
        req = urllib.request.Request(TWITCH_TOKEN_URL, data=body, method="POST")
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            _token = json.load(r).get("access_token")
    except Exception:  # noqa: BLE001 - darf nie abbrechen
        return None
    return _token


def helix(pfad, **params):
    """GET auf Helix. Gibt die JSON-Antwort oder None bei jedem Fehler."""
    token = _twitch_token()
    cid = os.environ.get("TWITCH_CLIENT_ID", "").strip()
    if not (token and cid):
        return None
    url = HELIX + pfad + "?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}", "Client-Id": cid,
        })
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.load(r)
    except Exception:  # noqa: BLE001 - darf nie abbrechen
        return None


def twitch_anzeigename(login):
    """display_name aus Helix /users oder "" wenn nicht ermittelbar."""
    login = str(login or "").strip().lower()
    if not login:
        return ""
    d = helix("users", login=login)
    data = (d or {}).get("data") or []
    if data and isinstance(data[0], dict):
        return str(data[0].get("display_name") or "").strip()
    return ""


def anzeigename(login, pfad=None, mit_api=True):
    """Anzeigename fuer einen Login: Ueberschreib-Datei, Twitch-API, sonst der Login."""
    login = str(login or "").strip()
    if not login:
        return ""
    name, _tag = override(login, pfad)
    if name:
        return name
    if mit_api:
        name = twitch_anzeigename(login)
        if name:
            return name
    return login


def hashtag_name(login, pfad=None, mit_api=True):
    """Name fuer den Hashtag: eigener Hashtag aus der Datei, sonst der Anzeigename."""
    login = str(login or "").strip()
    if not login:
        return ""
    _name, tag = override(login, pfad)
    return tag or anzeigename(login, pfad=pfad, mit_api=mit_api)


def vod_id_aus_url(url):
    """VOD-ID aus https://www.twitch.tv/videos/12345 ziehen (oder "" wenn keine drin ist)."""
    text = str(url or "")
    for teil in text.replace("?", "/").replace("&", "/").split("/"):
        if teil.isdigit():
            return teil
    return ""


def vod_info(vod_id=None, vod_url=""):
    """Titel und Kategorie eines VODs aus Helix /videos: {"titel": ..., "kategorie": ...}.

    Fehlt die VOD-ID oder sind keine Twitch-Zugangsdaten da, kommt {} zurueck.
    """
    vid = str(vod_id or "").strip() or vod_id_aus_url(vod_url)
    if not vid:
        return {}
    d = helix("videos", id=vid)
    data = (d or {}).get("data") or []
    if not data or not isinstance(data[0], dict):
        return {}
    v = data[0]
    return {
        "titel": str(v.get("title") or "").strip(),
        "kategorie": str(v.get("game_name") or "").strip(),
    }


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    pfad = None
    for arg in argv:
        if arg.startswith("--datei="):
            pfad = arg.split("=", 1)[1]
    login = next((a for a in argv if not a.startswith("--")), "")
    print(anzeigename(login, pfad=pfad) or login)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
