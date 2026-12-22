"""Kanaele: Zuordnung Streamer -> YouTube-/TikTok-Kanal.

Die Konfiguration steht in kanaele.json in der Repo-Wurzel (Pfad ueber KANAELE_DATEI
aenderbar). Aufbau:

  {
    "standard": "haupt",
    "kanaele": {
      "haupt": {
        "name": "Deutsche Streamer",
        "youtube": {
          "client_id": "YT_CLIENT_ID",
          "client_secret": "YT_CLIENT_SECRET",
          "refresh_token": "YT_REFRESH_TOKEN"
        },
        "tiktok_account_id": "ZERNIO_TIKTOK_ACCOUNT_ID"
      },
      "astreamer": {
        "name": "A-Streamer",
        "youtube": {
          "client_id": "YT2_CLIENT_ID",
          "client_secret": "YT2_CLIENT_SECRET",
          "refresh_token": "YT2_REFRESH_TOKEN"
        },
        "tiktok_account_id": "ZERNIO_TIKTOK_ACCOUNT_ID_2"
      }
    },
    "streamer": {
      "trymacs": "astreamer"
    }
  }

Wichtig: "youtube" und "tiktok_account_id" nennen die NAMEN der Umgebungsvariablen, nicht
die Werte. Die Secrets stehen nur in GitHub (Secrets/Variables), nie im Repo.

- "streamer" ordnet Streamer-Logins (klein geschrieben) einem Kanal zu. Fehlt ein Streamer
  in der Zuordnung, gilt der Kanal "standard".
- Fehlt kanaele.json oder ist sie unlesbar, gibt es nur den Kanal "haupt" mit den bisherigen
  Variablennamen YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN und ZERNIO_TIKTOK_ACCOUNT_ID.
  Alles verhaelt sich dann wie vorher.
- Ein zweiter Kanal hat absichtlich keine Rueckfall-Werte auf YT_*: fehlen seine Variablen,
  meldet der Upload "auth" und stoppt, statt versehentlich auf dem Hauptkanal zu landen.
"""
import copy
import json
import os

DATEI = "kanaele.json"
STANDARD_KEY = "haupt"
_YT_FELDER = ("client_id", "client_secret", "refresh_token")
_STANDARD_YT_ENV = {
    "client_id": "YT_CLIENT_ID",
    "client_secret": "YT_CLIENT_SECRET",
    "refresh_token": "YT_REFRESH_TOKEN",
}
_STANDARD_KANAL = {
    "name": "Deutsche Streamer",
    "youtube": dict(_STANDARD_YT_ENV),
    "tiktok_account_id": "ZERNIO_TIKTOK_ACCOUNT_ID",
}


def _config():
    """Liest kanaele.json. Gibt {"standard": key, "kanaele": {...}, "streamer": {...}} zurueck.

    Fehlende oder kaputte Datei: nur der Kanal "haupt" wie bisher. "standard" muss in
    "kanaele" stehen, sonst gilt "haupt" (das immer ergaenzt wird).
    """
    pfad = os.environ.get("KANAELE_DATEI", "").strip() or DATEI
    roh = {}
    try:
        with open(pfad, encoding="utf-8") as f:
            roh = json.load(f)
    except (OSError, ValueError):
        roh = {}
    if not isinstance(roh, dict):
        roh = {}
    kanaele = roh.get("kanaele") if isinstance(roh.get("kanaele"), dict) else {}
    kanaele = {str(k): v for k, v in kanaele.items() if str(k).strip()}
    if not kanaele:
        kanaele = {STANDARD_KEY: copy.deepcopy(_STANDARD_KANAL)}
    if STANDARD_KEY not in kanaele:
        kanaele[STANDARD_KEY] = copy.deepcopy(_STANDARD_KANAL)
    standard = str(roh.get("standard") or "").strip()
    if standard not in kanaele:
        standard = STANDARD_KEY
    streamer_roh = roh.get("streamer") if isinstance(roh.get("streamer"), dict) else {}
    streamer = {}
    for login, kanal in streamer_roh.items():
        login = str(login or "").strip().lower()
        kanal = str(kanal or "").strip()
        if login and kanal in kanaele:
            streamer[login] = kanal
    return {"standard": standard, "kanaele": kanaele, "streamer": streamer}


def standard():
    """Schluessel des Hauptkanals (Standard "haupt")."""
    return _config()["standard"]


def kanaele():
    """Alle Kanalschluessel: der Standardkanal zuerst, dann die uebrigen in Dateireihenfolge."""
    cfg = _config()
    return [cfg["standard"]] + [k for k in cfg["kanaele"] if k != cfg["standard"]]


def name(kanal=None):
    """Anzeigename eines Kanals (fuer Logs und Zusammenfassungen)."""
    cfg = _config()
    key = kanal or cfg["standard"]
    eintrag = cfg["kanaele"].get(key)
    if isinstance(eintrag, dict) and str(eintrag.get("name") or "").strip():
        return str(eintrag["name"]).strip()
    return str(key)


def kanal_fuer(streamer):
    """Kanalschluessel fuer einen Streamer-Login. Unbekannte Streamer gehen an den Standardkanal."""
    cfg = _config()
    login = str(streamer or "").strip().lower()
    return cfg["streamer"].get(login, cfg["standard"])


def kanal_fuer_eintrag(eintrag):
    """Kanalschluessel aus einer Upload-Datei oder Zeile (Feld "kanal"), sonst Standardkanal.

    Alte Dateien und Zeilen ohne "kanal" gehoeren zum Standardkanal.
    """
    cfg = _config()
    if isinstance(eintrag, dict):
        wert = str(eintrag.get("kanal") or "").strip()
        if wert in cfg["kanaele"]:
            return wert
    return cfg["standard"]


def youtube_env(kanal=None):
    """Namen der Umgebungsvariablen fuer YouTube-Zugang: {client_id, client_secret, refresh_token}.

    Der Standardkanal faellt auf YT_CLIENT_ID/YT_CLIENT_SECRET/YT_REFRESH_TOKEN zurueck.
    Andere Kanaele haben keinen Rueckfall: fehlt ein Name in kanaele.json, bleibt er leer.
    """
    cfg = _config()
    key = kanal or cfg["standard"]
    eintrag = cfg["kanaele"].get(key)
    if not isinstance(eintrag, dict):
        eintrag = {}
    yt = eintrag.get("youtube") if isinstance(eintrag.get("youtube"), dict) else {}
    if key == cfg["standard"]:
        rueckfall = _STANDARD_YT_ENV
    else:
        rueckfall = {feld: "" for feld in _YT_FELDER}
    return {feld: str(yt.get(feld) or rueckfall[feld]).strip() for feld in _YT_FELDER}


def youtube_fehlt(kanal=None):
    """Liste der fehlenden YouTube-Zugangsdaten (Variablennamen) fuer einen Kanal."""
    env = youtube_env(kanal)
    fehlend = []
    for feld in _YT_FELDER:
        var = env[feld]
        if not var or not os.environ.get(var):
            fehlend.append(var or f"{feld} (Kanal {kanal or standard()} nicht konfiguriert)")
    return fehlend


def tiktok_env_name(kanal=None):
    """Name der Umgebungsvariablen mit der Zernio-TikTok-Account-ID eines Kanals, oder ""."""
    cfg = _config()
    key = kanal or cfg["standard"]
    eintrag = cfg["kanaele"].get(key)
    if isinstance(eintrag, dict):
        wert = str(eintrag.get("tiktok_account_id") or "").strip()
        if wert:
            return wert
    if key == cfg["standard"]:
        return "ZERNIO_TIKTOK_ACCOUNT_ID"
    return ""


def tiktok_account_id(kanal=None):
    """Wert der TikTok-Account-ID-Variablen eines Kanals, oder ""."""
    var = tiktok_env_name(kanal)
    return os.environ.get(var, "").strip() if var else ""
