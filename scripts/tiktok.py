"""TikTok-Upload ueber Zernio (nur Standardbibliothek, urllib).

Doku (https://docs.zernio.com):
  - Plattform TikTok / TikTok Posts: privacy_level (PUBLIC_TO_EVERYONE, MUTUAL_FOLLOW_FRIENDS,
    SELF_ONLY), allow_comment, allow_duet, allow_stitch, content_preview_confirmed,
    express_consent_given als tiktokSettings; Videocaption hoechstens 2.200 Zeichen,
    ein Video, MP4, 3 Sekunden bis 10 Minuten, hoechstens 4 GB.
  - Media uploads: POST /v1/media/presign {filename, contentType} -> uploadUrl + publicUrl,
    PUT auf uploadUrl ohne Authorization-Header mit Content-Type, dann publicUrl in mediaItems.
  - Timezones & scheduling: scheduledFor als ISO 8601 mit "Z" (UTC) oder ohne Zone plus
    timezone (IANA-Name, hier "UTC"); publishNow: true fuer sofort.
  - Error handling / Rate limits: 401/403 auth, 429 oder Tageslimit quota, 400/422 abgelehnt.

Base URL https://zernio.com/api, Auth per Header "Authorization: Bearer $ZERNIO_API_KEY".
Die Account-ID wird per GET /v1/accounts geholt; bei mehreren TikTok-Accounts gilt
ZERNIO_TIKTOK_ACCOUNT_ID, sonst Abbruch mit klarer Meldung. Keine ID fest im Repo.
"""
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime

import stand

API_BASE = "https://zernio.com/api"
API_TIMEOUT = 30       # Sekunden fuer JSON-Aufrufe (Accounts, presign)
UPLOAD_TIMEOUT = 300   # Sekunden fuer PUT der Videodatei
POST_TIMEOUT = 180     # Sekunden fuer POST /v1/posts (Timeout danach = unklar, nie wiederholen)
VERSUCHE_VOR_POST = 2  # presign/PUT duerfen wiederholt werden, POST /v1/posts nie

TIKTOK_CAPTION_MAX = 2200  # Zeichen, Videocaption laut docs.zernio.com/platforms/tiktok
TIKTOK_VIDEO_MAX_BYTES = 4 * 1024 * 1024 * 1024  # 4 GB laut derselben Seite
TIKTOK_FESTE_HASHTAGS = ("#Clip", "#Twitch")
# Hoechstens so viele TikTok-Posts pro Kanal und Tag (Europe/Berlin). Ueber TIKTOK_MAX_PRO_TAG
# aenderbar; 0 schaltet die TikTok-Posts der Clips ab (wie TIKTOK_AKTIV=false).
TIKTOK_MAX_PRO_TAG_STANDARD = 2
# Feste TikTok-Uhrzeiten (Europe/Berlin, HH:MM) fuer die TikTok-Posts eines Tages, in Reihenfolge:
# der 1. TikTok-Clip des Tages geht um die 1. Uhrzeit raus, der 2. um die 2. usw. Ueber
# TIKTOK_ZEITEN aenderbar (kommagetrennt). Ist die Liste kuerzer als die Zahl der TikTok-Clips,
# gilt fuer die uebrigen Clips die YouTube-Slot-Zeit (bisheriges Verhalten).
TIKTOK_ZEITEN_STANDARD = "14:07,18:37"

# Werte, die die Zernio-Doku fuer privacy_level auf TikTok nennt.
PRIVACY_LEVELS = {
    "": "PUBLIC_TO_EVERYONE",
    "public": "PUBLIC_TO_EVERYONE",
    "oeffentlich": "PUBLIC_TO_EVERYONE",
    "öffentlich": "PUBLIC_TO_EVERYONE",
    "public_to_everyone": "PUBLIC_TO_EVERYONE",
    "privat": "SELF_ONLY",
    "private": "SELF_ONLY",
    "self_only": "SELF_ONLY",
    "freunde": "MUTUAL_FOLLOW_FRIENDS",
    "mutual_follow_friends": "MUTUAL_FOLLOW_FRIENDS",
}

# Texte aus denen ein Tageslimit bzw. Rate-Limit hervorgeht (TikTok/Zernio).
# Geprueft wird immer der volle Antworttext, nicht eine gekuerzte Fassung.
QUOTA_MARKER = (
    "too many posts",
    "daily active user quota",
    "reached_active_user_cap",
    "daily limit",
    "daily posting",
    "rate limit",
    "ratelimit",
    "rate_limit",
    "quota",
)


def aktiv():
    """False, wenn TIKTOK_AKTIV ausdruecklich aus ist (Standard: an)."""
    wert = os.environ.get("TIKTOK_AKTIV", "true").strip().lower()
    return wert not in ("false", "0", "no", "nein", "aus")


def _uhrzeiten_lesen(text):
    """Liste (Stunde, Minute) aus kommagetrenntem "HH:MM"; unbrauchbare Werte fallen mit Warnung weg."""
    out = []
    for teil in str(text or "").split(","):
        s = teil.strip()
        if not s:
            continue
        stunde_s, _, minute_s = s.partition(":")
        try:
            stunde, minute = int(stunde_s), int(minute_s)
        except ValueError:
            stunde, minute = -1, -1
        if not (0 <= stunde <= 23 and 0 <= minute <= 59):
            print(f"WARNUNG: TIKTOK_ZEITEN-Wert {s!r} ist keine Uhrzeit HH:MM, wird ignoriert.")
            continue
        if (stunde, minute) not in out:
            out.append((stunde, minute))
    return out


def tiktok_zeiten():
    """Feste TikTok-Uhrzeiten (Europe/Berlin) als Liste (Stunde, Minute), in Reihenfolge.

    Aus TIKTOK_ZEITEN (Standard "14:07,18:37"). Unbrauchbare Werte fallen mit Warnung weg;
    bleibt nichts uebrig, gilt der Standard.
    """
    roh = os.environ.get("TIKTOK_ZEITEN")
    if roh is None:  # nicht gesetzt: Standard
        return _uhrzeiten_lesen(TIKTOK_ZEITEN_STANDARD)
    zeiten = _uhrzeiten_lesen(roh)
    if not zeiten:
        return _uhrzeiten_lesen(TIKTOK_ZEITEN_STANDARD)
    return zeiten


def zeiten_text():
    """Die TikTok-Uhrzeiten als Text "14:07, 18:37" fuer Log und Zusammenfassung."""
    return ", ".join(f"{h:02d}:{m:02d}" for h, m in tiktok_zeiten())


def tiktok_zeit_fuer(tag_wert, index):
    """UTC-ISO-Zeit der index-ten TikTok-Uhrzeit (0 = erste) am Tag (YYYY-MM-DD, Berlin).

    Gibt "" zurueck, wenn es fuer den Index keine feste Uhrzeit gibt oder der Tag unbrauchbar
    ist. Dann gilt die Slot-Zeit des Clips (bisheriges Verhalten).
    """
    try:
        index = int(index)
    except (TypeError, ValueError):
        return ""
    zeiten = tiktok_zeiten()
    if index < 0 or index >= len(zeiten):
        return ""
    try:
        tag_datum = date.fromisoformat(str(tag_wert or ""))
    except ValueError:
        return ""
    stunde, minute = zeiten[index]
    zeit = datetime(tag_datum.year, tag_datum.month, tag_datum.day, stunde, minute,
                    tzinfo=stand.BERLIN)
    return stand.iso_utc(zeit)


def max_pro_tag():
    """Hoechstens so viele TikTok-Posts pro Kanal und Tag (Europe/Berlin).

    Wert aus TIKTOK_MAX_PRO_TAG, Standard 2. Unbrauchbare Werte (keine ganze Zahl, kleiner
    als 0) bekommen den Standard mit einer Warnung, damit nie etwas Grosses rausgeht.
    """
    roh = os.environ.get("TIKTOK_MAX_PRO_TAG", str(TIKTOK_MAX_PRO_TAG_STANDARD)).strip()
    try:
        wert = int(roh)
    except ValueError:
        wert = -1
    if wert < 0:
        print(f"WARNUNG: TIKTOK_MAX_PRO_TAG-Wert {roh!r} ist keine ganze Zahl ab 0, "
              f"nehme {TIKTOK_MAX_PRO_TAG_STANDARD}.")
        return TIKTOK_MAX_PRO_TAG_STANDARD
    return wert


def privacy_level():
    """privacy_level fuer tiktokSettings aus TIKTOK_PRIVACY (Standard oeffentlich).

    "privat" wird zu SELF_ONLY (Wert aus der Zernio-Doku). Unbekannte Werte fallen mit
    Warnung auf PUBLIC_TO_EVERYONE zurueck, damit kein ungueltiger Wert rausgeht.
    """
    roh = os.environ.get("TIKTOK_PRIVACY", "").strip()
    wert = PRIVACY_LEVELS.get(roh.lower())
    if not wert:
        print(f"WARNUNG: unbekannter TIKTOK_PRIVACY-Wert {roh!r}, nehme PUBLIC_TO_EVERYONE.")
        wert = "PUBLIC_TO_EVERYONE"
    return wert


def _hashtag(wert):
    text = "".join(ch for ch in str(wert or "") if ch.isalnum())
    return f"#{text}" if text else ""


def tiktok_caption(titel, streamer="", spiel="", max_len=TIKTOK_CAPTION_MAX):
    """Caption fuer TikTok: wie youtube_titel, aber mit TikTok-Grenze und festen Hashtags.

    Vorhandene Hashtags fliegen raus, #<streamer> und #<spiel> kommen dazu (wenn vorhanden),
    dahinter immer #Clip #Twitch. Der ganze Text bleibt hoechstens max_len
    Zeichen; gekuerzt wird nur der Text vor den Hashtags an einer Wortgrenze, die Hashtags
    bleiben vollstaendig.
    """
    text = re.sub(r"(?:^|\s)#\S+", " ", str(titel or ""))
    text = re.sub(r"\s+", " ", text).strip()
    tags = []
    for tag in (_hashtag(streamer), _hashtag(spiel)) + TIKTOK_FESTE_HASHTAGS:
        if tag and tag not in tags:
            tags.append(tag)
    hinten = (" " + " ".join(tags)) if tags else ""
    frei = max(0, max_len - len(hinten))
    if len(text) > frei:
        schnitt = text.rfind(" ", 0, frei + 1)
        text = (text[:schnitt] if schnitt > 0 else text[:frei]).rstrip(" ,;:-")
    if not text:
        return hinten.strip()
    return text + hinten


def _request(method, url, headers=None, data=None, timeout=API_TIMEOUT):
    """Ein HTTP-Aufruf. Gibt (status, body_text, headers) zurueck, auch bei HTTP-Fehlern.

    Netzwerkfehler und Timeouts werden nicht gefangen: der Aufrufer entscheidet, ob das
    ein klarer Status oder ein unklarer Ausgang ist. Der Authorization-Header wird nur
    mitgegeben, wenn er in headers steht (beim PUT auf die Storage-URL nie).
    """
    hdrs = dict(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            if isinstance(body, bytes):
                body = body.decode("utf-8", "replace")
            return r.status, body, dict(getattr(r, "headers", {}) or {})
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
            body = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        except Exception:  # noqa: BLE001
            body = ""
        return e.code, body, dict(getattr(e, "headers", {}) or {})


def _klassifiziere(code, roh):
    """Fehler einordnen: auth | quota | abgelehnt | unklar.

    Der volle Antworttext wird ausgewertet, damit z. B. TikToks Tageslimit auch dann als
    quota erkannt wird, wenn es in einem 400/422 oder einem langen Fehlertext steckt.
    """
    klein = str(roh or "").lower()
    if code in (401, 403):
        return "auth"
    if code == 429 or any(m in klein for m in QUOTA_MARKER):
        return "quota"
    if code in (400, 422):
        return "abgelehnt"
    return "unklar"


def _grund(code, roh):
    text = f"HTTP {code}: {roh}" if roh else f"HTTP {code}"
    return stand.kurz(text, 300)


def _api(key, method, path, body=None, timeout=API_TIMEOUT):
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return _request(method, API_BASE + path, headers=headers, data=data, timeout=timeout)


def _account_id(key, wunsch_id="", wunsch_env="ZERNIO_TIKTOK_ACCOUNT_ID"):
    """TikTok-Account-ID holen. Gibt (account_id, status, grund) zurueck.

    wunsch_id ist die Account-ID des gewaehlten Kanals (aus kanaele.py). Ist sie gesetzt, muss
    sie zu einem verbundenen TikTok-Account passen; sonst Abbruch. Ohne wunsch_id gilt wie
    bisher: ein Account wird genommen, bei mehreren entscheidet ZERNIO_TIKTOK_ACCOUNT_ID.
    """
    try:
        code, roh, _ = _api(key, "GET", "/v1/accounts?platform=tiktok")
    except Exception as e:  # noqa: BLE001
        return None, "unklar", "Accounts-Abfrage fehlgeschlagen: " + stand.kurz(repr(e), 200)
    if code != 200:
        return None, _klassifiziere(code, roh), _grund(code, roh)
    try:
        daten = json.loads(roh)
    except ValueError:
        return None, "unklar", "Accounts-Antwort unlesbar: " + stand.kurz(roh, 200)
    konten = daten.get("accounts") if isinstance(daten, dict) else None
    if not isinstance(konten, list):
        return None, "unklar", "Accounts-Antwort ohne Liste: " + stand.kurz(roh, 200)
    ids = []
    for k in konten:
        if not isinstance(k, dict) or k.get("platform") != "tiktok":
            continue
        kennung = k.get("accountId") or k.get("_id") or k.get("id")
        if kennung and str(kennung) not in ids:
            ids.append(str(kennung))
    if not ids:
        return None, "auth", "Kein TikTok-Account in Zernio verbunden."
    if wunsch_id:
        if wunsch_id in ids:
            return wunsch_id, "", ""
        return None, "auth", (
            f"{wunsch_env or 'TikTok-Account-ID'} ({wunsch_id}) passt zu keinem der "
            "verbundenen TikTok-Accounts."
        )
    if len(ids) == 1:
        return ids[0], "", ""
    env_id = os.environ.get("ZERNIO_TIKTOK_ACCOUNT_ID", "").strip()
    if not env_id:
        return None, "auth", (
            f"Mehrere TikTok-Accounts in Zernio ({len(ids)}), "
            "ZERNIO_TIKTOK_ACCOUNT_ID ist nicht gesetzt."
        )
    if env_id not in ids:
        return None, "auth", (
            "ZERNIO_TIKTOK_ACCOUNT_ID passt zu keinem der verbundenen TikTok-Accounts."
        )
    return env_id, "", ""


def _presign_und_upload(datei, key, daten):
    """Schritt 1 und 2: presign + PUT. Gibt (public_url, status, grund) zurueck.

    Nur diese Schritte werden wiederholt (VERSUCHE_VOR_POST), nie der Post selbst.
    """
    fehler = ""
    for _ in range(VERSUCHE_VOR_POST):
        body = {"filename": os.path.basename(datei), "contentType": "video/mp4",
                "size": len(daten)}
        try:
            code, roh, _ = _api(key, "POST", "/v1/media/presign", body=body)
        except Exception as e:  # noqa: BLE001
            fehler = "presign fehlgeschlagen: " + stand.kurz(repr(e), 200)
            continue
        if code not in (200, 201):
            status = _klassifiziere(code, roh)
            if status != "unklar":
                return None, status, _grund(code, roh)
            fehler = _grund(code, roh)
            continue
        try:
            antwort = json.loads(roh)
            upload_url = antwort["uploadUrl"]
            public_url = antwort["publicUrl"]
        except (ValueError, KeyError, TypeError) as e:
            fehler = "presign-Antwort unbrauchbar: " + stand.kurz(repr(e), 200)
            continue
        # PUT auf die Storage-URL: ohne Authorization-Header, gleicher Content-Type.
        try:
            pcode, proh, _ = _request(
                "PUT", upload_url, headers={"Content-Type": "video/mp4"},
                data=daten, timeout=UPLOAD_TIMEOUT,
            )
        except Exception as e:  # noqa: BLE001
            fehler = "PUT fehlgeschlagen: " + stand.kurz(repr(e), 200)
            continue
        if pcode in (200, 201, 204):
            return public_url, "", ""
        status = _klassifiziere(pcode, proh)
        if status != "unklar":
            return None, status, _grund(pcode, proh)
        fehler = _grund(pcode, proh)
    return None, "unklar", fehler or "presign/PUT fehlgeschlagen"


def _post_auswerten(code, roh):
    """Antwort von POST /v1/posts auswerten. Gibt (status, post_id, grund) zurueck."""
    if code in (200, 201, 202, 207):
        try:
            daten = json.loads(roh)
        except ValueError:
            daten = None
        post = daten.get("post") if isinstance(daten, dict) else None
        post_id = None
        if isinstance(post, dict):
            post_id = post.get("_id") or post.get("id") or post.get("postId")
        if not post_id and isinstance(daten, dict):
            post_id = daten.get("postId")
        if isinstance(post, dict):
            post_status = str(post.get("status") or "").lower()
            plattformen = [p for p in (post.get("platforms") or [])
                           if isinstance(p, dict) and p.get("platform") == "tiktok"]
            fehlgeschlagen = [p for p in plattformen
                              if str(p.get("status") or "").lower() in ("failed", "cancelled")]
            if post_status == "failed" or (post_status == "partial" and (fehlgeschlagen or plattformen)):
                text = str(daten.get("error") or "")
                for p in fehlgeschlagen:
                    text += " " + str(p.get("errorMessage") or "")
                if not text.strip():
                    text = roh
                return _klassifiziere(None, text), None, stand.kurz(text, 300)
            if fehlgeschlagen:
                text = " ".join(str(p.get("errorMessage") or "") for p in fehlgeschlagen)
                status = _klassifiziere(None, text or roh)
                return status, None, stand.kurz(text or roh, 300)
            if post_id:
                return stand.STATUS_HOCHGELADEN, str(post_id), ""
        if post_id:
            return stand.STATUS_HOCHGELADEN, str(post_id), ""
        return "unklar", None, "Antwort ohne Post-ID: " + stand.kurz(roh, 300)
    return _klassifiziere(code, roh), None, _grund(code, roh)


def _scheduled_utc(geplant):
    """scheduledFor als UTC-ISO-Zeit mit Z (Format laut Zernio-Doku), oder ""."""
    s = str(geplant or "").strip()
    if not s:
        return ""
    dt = stand.parse_iso(s)
    if not dt:
        return ""
    return stand.iso_utc(dt)


def upload(datei, titel, streamer="", spiel="", geplant="", account_id="", account_env=""):
    """Laedt die Endfassung zu TikTok hoch. Gibt (status, post_id, grund) zurueck:
       hochgeladen | abgelehnt | quota | auth | unklar | pause

    Nur "hochgeladen" ist ein Erfolg. Der Ablauf laut Doku:
      1. GET /v1/accounts -> TikTok-Account-ID
      2. POST /v1/media/presign -> uploadUrl + publicUrl
      3. PUT der Datei auf uploadUrl (ohne Authorization)
      4. POST /v1/posts mit mediaItems, platforms und tiktokSettings
    geplant ist die Slot-Zeit (UTC) oder leer fuer sofortiges Veroeffentlichen.
    account_id ist die TikTok-Account-ID des Kanals (aus kanaele.py), sonst "": dann gilt die
    bisherige Auswahl (ein Account, oder ZERNIO_TIKTOK_ACCOUNT_ID bei mehreren).
    "pause" heisst Upload-Pause (data/upload_pause.txt) oder TikTok-Pause (data/tiktok_pause.txt)
    an heute oder am geplanten Tag.
    """
    pause = stand.pause_grund(None) or stand.pause_grund(geplant)
    if pause:
        return "pause", None, pause
    tpause = stand.tiktok_pause_grund(None) or stand.tiktok_pause_grund(geplant)
    if tpause:
        return "pause", None, tpause
    key = os.environ.get("ZERNIO_API_KEY", "").strip()
    if not key:
        return "auth", None, "ZERNIO_API_KEY fehlt"

    account_id, status, grund = _account_id(
        key, account_id, account_env or "ZERNIO_TIKTOK_ACCOUNT_ID"
    )
    if status:
        return status, None, grund

    if not os.path.exists(datei):
        return "unklar", None, f"Datei fehlt: {datei}"
    try:
        with open(datei, "rb") as f:
            daten = f.read()
    except OSError as e:
        return "unklar", None, "Datei nicht lesbar: " + stand.kurz(repr(e), 200)
    if len(daten) > TIKTOK_VIDEO_MAX_BYTES:
        return "abgelehnt", None, f"Videodatei groesser als 4 GB ({len(daten)} Bytes)"

    public_url, status, grund = _presign_und_upload(datei, key, daten)
    if status:
        return status, None, grund

    settings = {
        "privacy_level": privacy_level(),
        "allow_comment": True,
        "allow_duet": True,
        "allow_stitch": True,
        "content_preview_confirmed": True,
        "express_consent_given": True,
    }
    post = {
        "content": tiktok_caption(titel, streamer, spiel),
        "mediaItems": [{"url": public_url, "type": "video"}],
        "platforms": [{"platform": "tiktok", "accountId": account_id}],
        "tiktokSettings": settings,
    }
    slot = _scheduled_utc(geplant)
    if slot:
        post["scheduledFor"] = slot
        post["timezone"] = "UTC"
    else:
        post["publishNow"] = True

    try:
        code, roh, _ = _api(key, "POST", "/v1/posts", body=post, timeout=POST_TIMEOUT)
    except Exception as e:  # noqa: BLE001 - nach dem POST ist alles unklar, nie wiederholen
        return "unklar", None, "POST /v1/posts unklar: " + stand.kurz(repr(e), 300)
    return _post_auswerten(code, roh)
