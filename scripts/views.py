"""Holt die YouTube-Zahlen aller oeffentlichen Videos der Kanaele und wertet sie aus.

Aufruf: python scripts/views.py

Schreibt data/views.jsonl (eine Zeile pro Video und Abruftag, neue Zeilen mit "abgerufen_at")
und drei taegliche Berichte: data/viewsberichte_de.md fuer den Hauptkanal (Deutsche Streamer,
Standardkanal "haupt"), data/viewsberichte_na.md fuer A-Streamer ("astreamer") und
data/viewsberichte_alle.md als Gesamtbericht ueber alle in kanaele.json verbundenen Kanaele.
Jeder Kanalbericht wertet nur die Videos seines Kanals aus (Clips, Ranking, Longform); der
Gesamtbericht fuehrt alle Kanaele zusammen (mit Kanal-Tabelle und allen TikTok-Konten).
Alte Eintraege ohne Feld "kanal" gehoeren zum Hauptkanal. Zusaetzlich schreibt es data/views_fenster.jsonl: pro Video und festem
Zeitfenster (24h, 72h, 7d, jeweils mit Toleranz von einem Tag bis zum naechsten taeglichen Abruf)
eine Zeile mit video_id, fenster, alter_h, abgerufen_at, views, likes und kommentare. Die Zeilen
sind ueber video_id mit data/uploads.jsonl verknuepfbar; alte Dateien/Zeilen bleiben gueltig.
YouTube Analytics (Retention, angesehen vs. weggewischt) ist bewusst NICHT eingebaut.
Zusaetzlich holt der Lauf pro Kanal die TikTok-Zahlen ueber Zernio (GET /v1/metrics/posts,
Account-ID aus kanaele.json) und haengt sie als Abschnitt "TikTok" an den Bericht des Kanals.
Ausgewertet werden nur TikTok-Videos, die das Tool selbst hochgeladen hat (Zernio-Post-ID
aus data/uploads/*.json oder data/ranking/*.json); andere Videos des Kontos werden nur
gezaehlt. Dafuer noetig: Secret ZERNIO_API_KEY und die Account-IDs; fehlt etwas oder fehlt
das Analytics-Add-on in Zernio, steht nur der Grund im TikTok-Abschnitt, der Rest laeuft weiter.
Aendert KEINE Gewichtung, der Bericht ist nur zum Anschauen. Der Bericht gruppiert getrennt
nach intro_gebaut (mit/ohne Intro, alte Uploads als "unbekannt (alt)"), nach intro_modus
(loop/klassisch/kein, alte Uploads als "unbekannt (alt)") und nach Laenge. Die taeglichen
Ranking-Shorts aus data/ranking.jsonl und die woechentlichen Longform-Videos (variante
"longform" in data/uploads.jsonl) werden getrennt in "Ranking" und "Longform" ausgewertet.
Ausgewertet werden nur Videos mit Eintrag in data/uploads.jsonl, data/ranking.jsonl oder
data/longform.jsonl. Kanal-Videos ohne Zuordnung werden im Bericht nur gezaehlt.

Als Veroeffentlichungszeit gilt publish_at aus data/uploads.jsonl, sonst snippet.publishedAt.
Laut YouTube-Doku ist publishedAt die Zeit, zu der das Video veroeffentlicht wurde; bei einem
privat hochgeladenen Video liefert sie dem Kanalinhaber aber die Upload-Zeit (etwa waehrend der
Wartezeit auf einen geplanten Termin). Deshalb rechnen MIN_ALTER_STUNDEN und die Uhrzeit-Gruppe
mit der geplanten Slot-Zeit, damit "Uhrzeit" und "Alter" die Veroeffentlichung meinen und nicht
den Upload.

Secret: YT_API_KEY (API-Key mit aktivierter "YouTube Data API v3").
Optional: MIN_ALTER_STUNDEN (Standard 72): juengere Videos (seit der Veroeffentlichung) zaehlen in
der Auswertung noch nicht.
"""
import glob
import json
import os
import statistics
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import kanaele
import stand
import tiktok

API = "https://www.googleapis.com/youtube/v3/"
VIEWS_JSONL = "data/views.jsonl"
FENSTER_JSONL = "data/views_fenster.jsonl"
BERICHT_DE = "data/viewsberichte_de.md"
BERICHT_NA = "data/viewsberichte_na.md"
BERICHT_ALLE = "data/viewsberichte_alle.md"
# Feste Zeitfenster nach Veroeffentlichung (Name, Stunden). Ein taeglicher Lauf trifft ein Fenster,
# wenn das Video zwischen Zielalter und Zielalter + Toleranz alt ist; aeltere Videos werden nicht
# nachtraeglich mit erfundenen Zeitfenstern aufgefuellt.
FENSTER = (("24h", 24.0), ("72h", 72.0), ("7d", 168.0))
FENSTER_TOLERANZ_H = 24.0
# So lange bleiben Videos im taeglichen Bericht. Aeltere Videos bleiben in den Daten
# (views.jsonl, uploads.jsonl usw.), werden aber nicht mehr ausgewertet und nicht mehr angezeigt.
BERICHT_TAGE = 45          # normale Clips
BERICHT_TAGE_RANKING = 60  # taegliche Ranking-Shorts
BERICHT_TAGE_LONGFORM = 60  # woechentliche Longform-Videos
# TikTok ueber Zernio: Zeitraum und Seitenschutz fuer die Post-Liste (Cursor-Paging).
TIKTOK_TAGE = 45
TIKTOK_SEITEN_MAX = 40
MIN_ALTER = float(os.environ.get("MIN_ALTER_STUNDEN") or "72")
MIN_GRUPPE = 5     # kleinere Gruppen werden nicht gezeigt
MIN_GESAMT = 50    # darunter ist alles nur ein erster Eindruck
OHNE_VARIANTE = "ohne (alt)"  # Uploads von vor dem Feld "variante"
OHNE_INTRO_ANGABE = "unbekannt (alt)"  # Uploads von vor dem Feld "intro_gebaut"
LONGFORM_VARIANTE = "longform"
LONGFORM_KIND = "longform"


def api(pfad, **params):
    params["key"] = os.environ["YT_API_KEY"]
    url = API + pfad + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        # Nie die URL ausgeben: darin steht der Key, und die Logs sind oeffentlich.
        text = e.read().decode("utf-8", "replace").replace(params["key"], "***")
        raise SystemExit(f"YouTube-API {pfad}: HTTP {e.code}: {text[:400]}")


def stapel(liste, n=50):
    for i in range(0, len(liste), n):
        yield liste[i:i + n]


def video_infos(ids):
    out = {}
    for teil in stapel(ids):
        for v in api("videos", part="snippet,statistics", id=",".join(teil)).get("items", []):
            s = v.get("statistics", {})
            out[v["id"]] = {
                "video_id": v["id"],
                "kanal": v["snippet"]["channelId"],
                "titel": v["snippet"]["title"],
                "veroeffentlicht": v["snippet"]["publishedAt"],
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "kommentare": int(s.get("commentCount", 0)),
            }
    return out


def kanal_videos(kanal):
    """Alle oeffentlichen Video-IDs des Kanals, auch die, die nicht in uploads.jsonl stehen."""
    items = api("channels", part="contentDetails", id=kanal).get("items", [])
    if not items:
        return []
    liste = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, seite = [], ""
    while True:
        d = api("playlistItems", part="contentDetails", playlistId=liste, maxResults=50, pageToken=seite)
        ids += [x["contentDetails"]["videoId"] for x in d.get("items", [])]
        seite = d.get("nextPageToken", "")
        if not seite:
            return ids


def zeit(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def veroeffentlichungszeit(published_at, row):
    """Zeitpunkt der Veroeffentlichung als ISO-Text (UTC).

    snippet.publishedAt ist laut YouTube-Doku die Zeit, zu der das Video veroeffentlicht wurde.
    Fuer privat hochgeladene Videos liefert sie dem Kanalinhaber aber die Upload-Zeit, und vor dem
    geplanten Termin ebenso. Steht in data/uploads.jsonl ein publish_at, gilt dieses: es ist die
    Zeit, zu der YouTube das Video veroeffentlicht.
    """
    geplant = stand.parse_iso((row or {}).get("publish_at"))
    return stand.iso_utc(geplant or zeit(published_at))


def raenge(werte):
    order = sorted(range(len(werte)), key=lambda i: werte[i])
    r = [0.0] * len(werte)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and werte[order[j + 1]] == werte[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(paare):
    if len(paare) < 10:
        return None
    a, b = raenge([p[0] for p in paare]), raenge([p[1] for p in paare])
    if len(set(a)) < 2 or len(set(b)) < 2:
        return None
    return statistics.correlation(a, b)


def im_bericht(veroeffentlicht, jetzt, tage):
    """True, wenn das Video hoechstens tage Tage alt ist und damit in den Bericht gehoert."""
    return (jetzt - zeit(veroeffentlicht)).total_seconds() <= tage * 86400


def faktoren(videos):
    """views im Vergleich zum Median desselben Upload-Tags (bei < 4 Videos: Gesamtmedian).
    So werden alte und neue Videos fair verglichen."""
    gesamt = statistics.median(v["views"] for v in videos)
    tage = {}
    for v in videos:
        tage.setdefault(stand.berlin_date(v["veroeffentlicht"]), []).append(v["views"])
    for v in videos:
        t = tage[stand.berlin_date(v["veroeffentlicht"])]
        basis = statistics.median(t) if len(t) >= 4 else gesamt
        v["faktor"] = (v["views"] + 1) / (basis + 1)


def intro_gruppe(x):
    """Gruppe nach intro_gebaut: "mit Intro", "ohne Intro" oder "unbekannt (alt)".

    Alte Zeilen haben das Feld nicht; dort wird nichts geraten. Massgeblich ist intro_gebaut
    (nicht variante), weil variante frueher auch bei gescheitertem Intro "v3-intro" hiess.
    """
    if isinstance(x, bool):
        return "mit Intro" if x else "ohne Intro"
    return OHNE_INTRO_ANGABE


def intro_modus_gruppe(x):
    """Gruppe nach intro_modus: loop, klassisch, kein oder unbekannt (alt)."""
    if x in ("loop", "klassisch", "kein"):
        return str(x)
    return OHNE_INTRO_ANGABE


def laenge_gruppe(x):
    if x is None:
        return None
    return "bis 20 s" if x <= 20 else "21-35 s" if x <= 35 else "36-60 s" if x <= 60 else "ueber 60 s"


def uhrzeit_gruppe(s):
    """Slot-Gruppe der Veroeffentlichung (Europe/Berlin), passend zu den Upload-Slots."""
    h = zeit(s).astimezone(stand.BERLIN).hour
    if h in (14, 15):
        return "14-15 Uhr"
    if h in (16, 17):
        return "16-17 Uhr"
    if h in (18, 19):
        return "18-19 Uhr"
    if h in (20, 21):
        return "20-21 Uhr"
    return "andere"


def gruppen_tabelle(titel, videos, schluessel):
    g = {}
    for v in videos:
        k = schluessel(v)
        if k is not None:
            g.setdefault(str(k), []).append(v)
    zeilen = [(statistics.median(x["faktor"] for x in l), statistics.median(x["views"] for x in l), k, len(l))
              for k, l in g.items() if len(l) >= MIN_GRUPPE]
    if not zeilen:
        return []
    out = ["", f"## {titel}", "", "| Gruppe | Videos | Median Views | Faktor |", "|---|---|---|---|"]
    out += [f"| {k} | {n} | {m:.0f} | {f:.2f} |" for f, m, k, n in sorted(zeilen, reverse=True)]
    return out


def ranking_bericht(videos, zu_jung=0):
    """Eigener Abschnitt fuer die taeglichen Ranking-Shorts, getrennt von den normalen Clips."""
    out = ["", "## Ranking", ""]
    if not videos:
        out.append("Noch keine Ranking-Videos ausgewertet"
                   + (f" ({zu_jung} juenger als {MIN_ALTER:.0f} h)." if zu_jung else "."))
        return out
    out.append(f"{len(videos)} Ranking-Videos ausgewertet, {zu_jung} sind juenger als "
               f"{MIN_ALTER:.0f} h und fehlen noch.")
    median = statistics.median(v["views"] for v in videos)
    out.append(f"Median: {median:.0f} Views.")
    mit_kanal = any(v.get("kanal_name") for v in videos)
    out += ["", "| Datum | Kanal | Video | Views | Likes | Kommentare |" if mit_kanal
            else "| Datum | Video | Views | Likes | Kommentare |",
            "|---|---|---|---|---|---|" if mit_kanal else "|---|---|---|---|---|"]
    for v in sorted(videos, key=lambda v: v.get("veroeffentlicht", ""), reverse=True):
        kanal_spalte = f"{v.get('kanal_name') or ''} | " if mit_kanal else ""
        out.append(f"| {v.get('ranking_datum') or ''} | {kanal_spalte}"
                   f"[{v['titel']}](https://youtu.be/{v['video_id']}) | {v['views']} | "
                   f"{v['likes']} | {v['kommentare']} |")
    return out


def longform_bericht(videos, zu_jung=0):
    """Eigener Abschnitt fuer die woechentlichen Longform-Videos, getrennt von den Shorts."""
    out = ["", "## Longform", ""]
    if not videos:
        out.append("Noch keine Longform-Videos ausgewertet"
                   + (f" ({zu_jung} juenger als {MIN_ALTER:.0f} h)." if zu_jung else "."))
        return out
    out.append(f"{len(videos)} Longform-Videos ausgewertet, {zu_jung} sind juenger als "
               f"{MIN_ALTER:.0f} h und fehlen noch.")
    median = statistics.median(v["views"] for v in videos)
    out.append(f"Median: {median:.0f} Views.")
    mit_kanal = any(v.get("kanal_name") for v in videos)
    out += ["", "| Datum | Kanal | Video | Views | Likes | Kommentare |" if mit_kanal
            else "| Datum | Video | Views | Likes | Kommentare |",
            "|---|---|---|---|---|---|" if mit_kanal else "|---|---|---|---|---|"]
    for v in sorted(videos, key=lambda v: v.get("veroeffentlicht", ""), reverse=True):
        kanal_spalte = f"{v.get('kanal_name') or ''} | " if mit_kanal else ""
        out.append(f"| {str(v.get('veroeffentlicht') or '')[:10]} | {kanal_spalte}"
                   f"[{v['titel']}](https://youtu.be/{v['video_id']}) | {v['views']} | "
                   f"{v['likes']} | {v['kommentare']} |")
    return out


def zahl(x):
    """Zahl aus einer Zernio-Antwort; null, Text oder Wahrheitswert zaehlen als 0."""
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0


def tiktok_tool_ids():
    """Zernio-Post-IDs der TikTok-Videos, die das Tool selbst hochgeladen hat.

    Quelle: tiktok_post_id in data/uploads/*.json und data/ranking/*.json sowie tiktok_id
    (Status fertig) in data/gruppen/*.json. Fehlende oder kaputte Dateien werden toleriert.
    """
    ids = set()
    for muster in (os.path.join("data", "uploads", "*.json"),
                   os.path.join("data", "ranking", "*.json")):
        for pfad in glob.glob(muster):
            try:
                with open(pfad, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(d, dict):
                wert = str(d.get("tiktok_post_id") or "").strip()
                if wert:
                    ids.add(wert)
    for pfad in glob.glob(os.path.join("data", "gruppen", "*.json")):
        try:
            with open(pfad, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        clips = d.get("clips") if isinstance(d, dict) else None
        for c in clips if isinstance(clips, list) else []:
            if not isinstance(c, dict) or c.get("tiktok_status") != "fertig":
                continue
            wert = str(c.get("tiktok_id") or "").strip()
            if wert:
                ids.add(wert)
    return ids


def tiktok_posts(kanal, jetzt=None, key=None, tage=TIKTOK_TAGE, tool_ids=None):
    """TikTok-Posts eines Kanals mit Zahlen holen (Zernio GET /v1/metrics/posts).

    Gibt {"posts": [...], "nicht_tool": n} oder {"fehler": "..."} zurueck. Nur Posts, deren
    Zernio-ID (postId) in tool_ids steht, werden ausgewertet; andere TikTok-Videos des Kontos
    werden nur gezaehlt (nicht_tool). Fehler brechen den Lauf nie ab: der TikTok-Abschnitt
    nennt dann nur den Grund, der YouTube-Bericht bleibt gleich.
    """
    key = (key if key is not None else os.environ.get("ZERNIO_API_KEY", "")).strip()
    if not key:
        return {"fehler": "ZERNIO_API_KEY fehlt"}
    env_name = kanaele.tiktok_env_name(kanal)
    wunsch_id = kanaele.tiktok_account_id(kanal)
    if kanal != kanaele.standard() and not wunsch_id:
        # Kein Rueckfall auf den Hauptkanal: sonst landen dessen TikTok-Zahlen im falschen Bericht.
        fehlt = env_name or f"tiktok_account_id fuer Kanal {kanal}"
        return {"fehler": f"{fehlt} fehlt"}
    account_id, status, grund = tiktok._account_id(
        key, wunsch_id, env_name or "ZERNIO_TIKTOK_ACCOUNT_ID",
    )
    if status:
        return {"fehler": grund or status}
    tool_ids = tiktok_tool_ids() if tool_ids is None else set(tool_ids)
    jetzt = jetzt or datetime.now(timezone.utc)
    heute = jetzt.astimezone(stand.BERLIN).date()
    von = (heute - timedelta(days=tage)).isoformat()
    posts, nicht_tool, cursor = [], 0, ""
    for _ in range(TIKTOK_SEITEN_MAX):
        params = {"accountId": account_id, "fromDate": von, "toDate": heute.isoformat(),
                  "limit": "100", "metrics": "views,likes,comments,shares",
                  "include": "post", "sort": "published-desc"}
        if cursor:
            params["cursor"] = cursor
        try:
            code, roh, _ = tiktok._api(key, "GET", "/v1/metrics/posts?" + urllib.parse.urlencode(params))
        except Exception as e:  # noqa: BLE001
            return {"fehler": "Zernio-Abfrage fehlgeschlagen: " + stand.kurz(repr(e), 200)}
        if code != 200:
            return {"fehler": f"Zernio antwortet mit HTTP {code}: {stand.kurz(roh, 240)}"}
        try:
            daten = json.loads(roh)
        except ValueError:
            return {"fehler": "Zernio-Antwort unlesbar: " + stand.kurz(roh, 200)}
        zeilen = daten.get("data") if isinstance(daten, dict) else None
        if not isinstance(zeilen, list):
            return {"fehler": "Zernio-Antwort ohne Liste: " + stand.kurz(roh, 200)}
        for z in zeilen:
            if not isinstance(z, dict) or z.get("platform") not in (None, "tiktok"):
                continue
            # postId ist die Zernio-ID (fehlt bei Posts, die nicht ueber das Tool kamen).
            if str(z.get("postId") or "").strip() not in tool_ids:
                nicht_tool += 1
                continue
            m = z.get("metrics") or {}
            titel = str((z.get("post") or {}).get("content") or "").replace("\n", " ").strip()
            posts.append({
                "post_id": z.get("platformPostId") or z.get("postId") or "",
                "titel": stand.kurz(titel, 90) or "(ohne Text)",
                "veroeffentlicht": z.get("publishedAt") or "",
                "url": z.get("platformPostUrl") or "",
                "views": zahl(m.get("views")), "likes": zahl(m.get("likes")),
                "kommentare": zahl(m.get("comments")), "shares": zahl(m.get("shares")),
            })
        seite = daten.get("pagination") or {}
        cursor = str(seite.get("nextCursor") or "")
        if not seite.get("hasMore") or not cursor:
            break
    return {"posts": posts, "nicht_tool": nicht_tool}


def tiktok_gesamt(daten_pro_kanal):
    """TikTok-Zahlen aller Kanaele fuer den Gesamtbericht zusammenfassen.

    Gibt {"posts": [...], "nicht_tool": n, "fehler": [...]} zurueck. Jeder Post traegt den
    Kanalnamen (kanal_name); Fehler einzelner Kanaele stehen gesammelt in "fehler".
    """
    posts, nicht_tool, fehler = [], 0, []
    for kanal, daten in (daten_pro_kanal or {}).items():
        if not daten:
            continue
        name = kanaele.name(kanal)
        if daten.get("fehler"):
            fehler.append(f"{name}: {daten['fehler']}")
            continue
        posts += [dict(p, kanal_name=name) for p in daten.get("posts") or []]
        nicht_tool += zahl(daten.get("nicht_tool"))
    return {"posts": posts, "nicht_tool": nicht_tool, "fehler": fehler}


def tiktok_bericht(daten):
    """Abschnitt "TikTok" fuer einen Kanalbericht (Zahlen oder Fehlergrund)."""
    out = ["", "## TikTok", ""]
    if not daten:
        out.append("Keine TikTok-Zahlen abgefragt.")
        return out
    fehler = daten.get("fehler")
    if isinstance(fehler, (list, tuple)):
        fehler = "; ".join(str(x) for x in fehler if x)
    fehler = fehler or ""
    posts = daten.get("posts") or []
    nicht_tool = zahl(daten.get("nicht_tool"))
    if fehler and not posts:
        out.append(f"Keine TikTok-Zahlen: {fehler}")
        return out
    if fehler:
        out.append(f"Ohne TikTok-Zahlen: {fehler}")
    if not posts:
        out.append(f"Noch keine TikTok-Videos der letzten {TIKTOK_TAGE} Tage mit Zahlen.")
        if nicht_tool:
            out.append(f"{nicht_tool} TikTok-Videos nicht aus dem Tool sind nicht gezaehlt.")
        return out
    median = statistics.median(p["views"] for p in posts)
    gesamt = sum(p["views"] for p in posts)
    out.append(f"{len(posts)} TikTok-Videos der letzten {TIKTOK_TAGE} Tage, gesamt {gesamt} Views, "
               f"Median: {median:.0f} Views.")
    if nicht_tool:
        out.append(f"{nicht_tool} TikTok-Videos nicht aus dem Tool sind nicht gezaehlt.")
    sortiert = sorted(posts, key=lambda p: p["views"], reverse=True)
    if len(sortiert) <= 12:
        bloecke = (("TikTok-Videos", sortiert),)
    else:
        bloecke = (("Beste TikTok-Videos", sortiert[:10]),
                   ("Schwaechste TikTok-Videos", sortiert[-10:][::-1]))
    for name, liste in bloecke:
        out += ["", f"### {name}", ""]
        for p in liste:
            datum = stand.berlin_date(p["veroeffentlicht"]) or ""
            kanal_txt = f" ({p['kanal_name']})" if p.get("kanal_name") else ""
            titel = f"[{p['titel']}]({p['url']})" if p["url"] else p["titel"]
            out.append(f"- {datum}{kanal_txt}: {titel} – {p['views']} Views, {p['likes']} Likes, "
                       f"{p['kommentare']} Kommentare, {p['shares']} Shares")
    return out


def jsonl_lesen(pfad):
    """Zeilen einer JSONL-Datei; kaputte Zeilen und fehlende Datei werden toleriert."""
    rows = []
    if not os.path.exists(pfad):
        return rows
    try:
        with open(pfad, encoding="utf-8") as f:
            for z in f:
                if not z.strip():
                    continue
                try:
                    row = json.loads(z)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def fenster_snapshots(infos, zeitpunkte, jetzt, heute, vorhanden):
    """Neue Zeitfenster-Zeilen fuer Videos, deren Alter in ein Fenster faellt.

    vorhanden ist die Menge (video_id, fenster) bereits gespeicherter Zeilen; sie wird erweitert.
    """
    now_iso = stand.iso_utc(jetzt)
    neu = []
    for vid, v in infos.items():
        pub = zeitpunkte.get(vid)
        if not pub:
            continue
        alter_h = (jetzt - zeit(pub)).total_seconds() / 3600.0
        for name, stunden in FENSTER:
            if (vid, name) in vorhanden:
                continue
            if stunden <= alter_h <= stunden + FENSTER_TOLERANZ_H:
                vorhanden.add((vid, name))
                neu.append({
                    "video_id": vid, "fenster": name, "alter_h": round(alter_h, 2),
                    "abgerufen_at": now_iso, "datum": heute,
                    "views": v["views"], "likes": v["likes"], "kommentare": v["kommentare"],
                })
    return neu


def bericht_ziele():
    """Die zwei taeglichen Berichte als (Kanalschluessel, Kuerzel, Pfad).

    DE ist der Standardkanal (haupt, Deutsche Streamer), NA der Kanal astreamer (A-Streamer).
    """
    standard = kanaele.standard()
    return ((standard, "DE", BERICHT_DE), ("astreamer", "NA", BERICHT_NA))


def bericht(videos, zu_jung, ranking_videos=None, ranking_zu_jung=0,
            longform_videos=None, longform_zu_jung=0, ohne_zuordnung=0,
            kanal=None, kuerzel=None, tiktok_daten=None, kanal_name=None,
            kanal_gruppe=False):
    kopf = "# Views-Auswertung"
    if kanal:
        kopf += f" {kuerzel or kanal} ({kanal_name or kanaele.name(kanal)})"
    out = [f"{kopf} vom {stand.berlin_today()}", "",
           f"{len(videos)} Videos ausgewertet, {zu_jung} sind juenger als {MIN_ALTER:.0f} h und fehlen noch."]
    if ohne_zuordnung:
        out.append(f"{ohne_zuordnung} Kanal-Videos ohne Eintrag in data/uploads.jsonl, "
                   "data/ranking.jsonl oder data/longform.jsonl sind nicht gezaehlt.")
    if not videos:
        out += ranking_bericht(ranking_videos or [], ranking_zu_jung)
        out += longform_bericht(longform_videos or [], longform_zu_jung)
        out += tiktok_bericht(tiktok_daten)
        return "\n".join(out) + "\n"
    faktoren(videos)
    if len(videos) < MIN_GESAMT:
        out.append(f"**Unter {MIN_GESAMT} Videos: nur ein erster Eindruck, noch nichts an der Gewichtung aendern.**")
    out += ["", f"Median: {statistics.median(v['views'] for v in videos):.0f} Views. "
            "Faktor 1.00 = normal fuer den Upload-Tag, 2.00 = doppelt so gut."]
    sortiert = sorted(videos, key=lambda v: v["views"], reverse=True)
    n = min(10, len(sortiert) // 2)
    for name, liste in (("Beste Videos", sortiert[:n]), ("Schwaechste Videos", sortiert[::-1][:n])):
        out += ["", f"## {name}", ""]
        out += [f"- {v['views']} Views, {v['likes']} Likes: [{v['titel']}](https://youtu.be/{v['video_id']})"
                f" ({v.get('streamer') or 'unbekannt'})" for v in liste]
    if kanal_gruppe:
        out += gruppen_tabelle("Kanal", videos, lambda v: v.get("kanal_name"))
    out += gruppen_tabelle("Streamer", videos, lambda v: v.get("streamer"))
    out += gruppen_tabelle("Art", videos, lambda v: v.get("kind"))
    # Getrennte Gruppen: erst nach intro_gebaut, dann nach Laenge (nicht vermischt).
    out += gruppen_tabelle("Intro", videos, lambda v: intro_gruppe(v.get("intro_gebaut")))
    out += gruppen_tabelle("Intro-Modus", videos, lambda v: intro_modus_gruppe(v.get("intro_modus")))
    out += gruppen_tabelle("Laenge", videos, lambda v: laenge_gruppe(v.get("laenge")))
    out += gruppen_tabelle("Veroeffentlicht um", videos, lambda v: uhrzeit_gruppe(v["veroeffentlicht"]))
    out += gruppen_tabelle("Variante", videos, lambda v: v.get("variante") or OHNE_VARIANTE)

    merkmale = {}
    for v in videos:
        werte = {"score": v.get("score")}
        werte.update({f"Note {k}": x for k, x in (v.get("einzelnoten") or {}).items()})
        s = v.get("signale") or {}
        for k in ("punkte", "punkte_text", "punkte_clip", "punkte_chat", "punkte_laut",
                  "clips", "views", "chat_factor", "loud_peak"):
            werte["Zuschauer-Clip-Views" if k == "views" else k] = s.get(k)
        for k, x in werte.items():
            if isinstance(x, (int, float)):
                merkmale.setdefault(k, []).append((x, v["faktor"]))
    korr = [(spearman(p), k, len(p)) for k, p in merkmale.items()]
    korr = sorted((x for x in korr if x[0] is not None), reverse=True)
    if korr:
        out += ["", "## Welche Bewertung sagt die Views voraus?", "",
                "Von -1 bis +1. Um 0 = kein Zusammenhang. Bei wenigen Videos schwankt das stark.", "",
                "| Merkmal | Zusammenhang | Videos |", "|---|---|---|"]
        out += [f"| {k} | {r:+.2f} | {n} |" for r, k, n in korr]
    out += ranking_bericht(ranking_videos or [], ranking_zu_jung)
    out += longform_bericht(longform_videos or [], longform_zu_jung)
    out += tiktok_bericht(tiktok_daten)
    return "\n".join(out) + "\n"


def main():
    if not os.environ.get("YT_API_KEY"):
        print("YT_API_KEY fehlt.")
        return 1
    rows = {r["video_id"]: r for r in stand.jsonl_rows() if r.get("video_id")}
    rank_rows = {str(z["video_id"]): z for z in stand.ranking_rows() if z.get("video_id")}
    lang_rows = {str(z.get("longform_video_id")): z for z in stand.longform_rows()
                 if z.get("longform_video_id")}
    alle_ids = list(rows) + [vid for vid in rank_rows if vid not in rows]
    alle_ids += [vid for vid in lang_rows if vid not in rows and vid not in rank_rows]
    if not alle_ids:
        print("Keine Uploads in data/uploads.jsonl und keine Ranking-Videos in data/ranking.jsonl.")
        return 0
    infos = video_infos(alle_ids)
    if not infos:
        print("YouTube kennt keines der Videos.")
        return 1
    # Alle Kanaele abfragen, auf denen laut uploads/ranking/longform Videos liegen (z. B.
    # Hauptkanal und ein zweiter Kanal). Ein API-Key reicht fuer alle oeffentlichen Kanaele.
    kanal_ids = sorted({v["kanal"] for v in infos.values() if v.get("kanal")})
    rest = [i for kid in kanal_ids for i in kanal_videos(kid) if i not in infos]
    infos.update(video_infos(rest))

    jetzt = datetime.now(timezone.utc)
    heute = stand.berlin_today()
    now_iso = stand.iso_utc(jetzt)
    alt = [z for z in jsonl_lesen(VIEWS_JSONL) if z.get("datum") != heute]
    neu = [{"datum": heute, "abgerufen_at": now_iso,
            **{k: v[k] for k in ("video_id", "views", "likes", "kommentare")}}
           for v in infos.values()]
    os.makedirs("data", exist_ok=True)
    with open(VIEWS_JSONL, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(z) + "\n" for z in alt + neu)

    # Feste Zeitfenster (24 h, 72 h, 7 Tage): einmal pro Video und Fenster, ueber video_id mit
    # data/uploads.jsonl verknuepfbar. Veroeffentlichungszeit wie in der Auswertung unten.
    zeitpunkte = {}
    for vid, v in infos.items():
        r = rows.get(vid) or rank_rows.get(vid) or {}
        zeitpunkte[vid] = veroeffentlichungszeit(v["veroeffentlicht"], r)
    alt_fenster = jsonl_lesen(FENSTER_JSONL)
    vorhanden = {(str(z.get("video_id")), str(z.get("fenster")))
                 for z in alt_fenster if z.get("video_id") and z.get("fenster")}
    neu_fenster = fenster_snapshots(infos, zeitpunkte, jetzt, heute, vorhanden)
    if neu_fenster or os.path.exists(FENSTER_JSONL):
        with open(FENSTER_JSONL, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(z) + "\n" for z in alt_fenster + neu_fenster)

    ziele = bericht_ziele()
    standard = kanaele.standard()
    # Gesamtbericht: alle in kanaele.json verbundenen Kanaele (plus die festen Berichtsziele).
    alle_kanaele = list(dict.fromkeys(kanaele.kanaele() + [k for k, _, _ in ziele]))

    def ziel_kanal(kanal):
        return kanal if kanal in staende else standard

    staende = {kanal: {"videos": [], "zu_jung": 0, "ranking": [], "ranking_zu_jung": 0,
                       "longform": [], "longform_zu_jung": 0, "ohne_zuordnung": 0}
              for kanal in alle_kanaele}
    # YouTube-Kanal-ID (Feld "kanal" in video_infos) -> Kanalschluessel aus kanaele.json,
    # abgeleitet aus den zugeordneten Videos. So landen Kanal-Videos ohne Eintrag in
    # uploads/ranking/longform im Bericht ihres Kanals.
    yt_kanal = {}
    for vid, v in infos.items():
        zuordnung = rows.get(vid) or rank_rows.get(vid) or lang_rows.get(vid)
        if zuordnung and v.get("kanal"):
            yt_kanal.setdefault(v["kanal"], set()).add(
                ziel_kanal(kanaele.kanal_fuer_eintrag(zuordnung)))
    for vid, v in infos.items():
        upload_row = rows.get(vid)
        rank_row = rank_rows.get(vid)
        lang_row = lang_rows.get(vid)
        zuordnung = upload_row or rank_row or lang_row
        if not zuordnung:
            # Kanal-Video ohne Eintrag in uploads/ranking/longform: keine Daten zur Zuordnung
            # (Streamer, Variante, Intro usw.), deshalb nur zaehlen und nicht auswerten.
            bekannt = yt_kanal.get(v.get("kanal")) or set()
            key = next(iter(bekannt)) if len(bekannt) == 1 else standard
            staende[ziel_kanal(key)]["ohne_zuordnung"] += 1
            continue
        # Kanal aus dem Eintrag: Feld "kanal", sonst Standardkanal (alte Zeilen).
        topf = staende[ziel_kanal(kanaele.kanal_fuer_eintrag(zuordnung))]
        r = upload_row or rank_row or {}
        ist_ranking = vid in rank_rows or r.get("kind") == "ranking"
        ist_longform = (not ist_ranking) and (
            vid in lang_rows or r.get("kind") == LONGFORM_KIND
            or r.get("variante") == LONGFORM_VARIANTE
        )
        # Bezieht sich auf die Veroeffentlichung, nicht auf den Upload (siehe
        # veroeffentlichungszeit): ein geplanter Clip ist erst ab seiner Slot-Zeit alt genug.
        veroeffentlicht = veroeffentlichungszeit(v["veroeffentlicht"], r)
        if ist_ranking:
            if not im_bericht(veroeffentlicht, jetzt, BERICHT_TAGE_RANKING):
                continue
        elif ist_longform:
            if not im_bericht(veroeffentlicht, jetzt, BERICHT_TAGE_LONGFORM):
                continue
        elif not im_bericht(veroeffentlicht, jetzt, BERICHT_TAGE):
            continue
        zu_jung_dieses = (jetzt - zeit(veroeffentlicht)).total_seconds() < MIN_ALTER * 3600
        if ist_ranking:
            if zu_jung_dieses:
                topf["ranking_zu_jung"] += 1
                continue
            topf["ranking"].append({
                **v,
                "veroeffentlicht": veroeffentlicht,
                "ist_ranking": True,
                "kind": "ranking",
                "variante": r.get("variante") or "ranking-top5",
                "streamer": "Ranking",
                "ranking_datum": r.get("datum"),
                "clips": r.get("clips") or [],
            })
            continue
        if ist_longform:
            if zu_jung_dieses:
                topf["longform_zu_jung"] += 1
                continue
            lang = lang_row or {}
            topf["longform"].append({
                **v,
                "veroeffentlicht": veroeffentlicht,
                "ist_longform": True,
                "kind": LONGFORM_KIND,
                "variante": r.get("variante") or LONGFORM_VARIANTE,
                "streamer": r.get("streamer") or "Longform",
                "laenge": r.get("laenge"),
                "longform_woche": lang.get("longform_woche") or lang.get("woche"),
                "clips": [lang] if lang else [],
            })
            continue
        if zu_jung_dieses:
            topf["zu_jung"] += 1
            continue
        topf["videos"].append({
            **v,
            "veroeffentlicht": veroeffentlicht,
            "variante": r.get("variante") or OHNE_VARIANTE,
            **{k: r.get(k) for k in ("streamer", "kind", "laenge", "score", "einzelnoten",
                                     "signale", "intro_gebaut", "intro_modus")},
        })
    # TikTok-Zahlen je Kanal einmal holen; der Gesamtbericht nutzt dieselben Antworten.
    tiktok_pro_kanal = {kanal: tiktok_posts(kanal) for kanal in alle_kanaele}
    pfade = [VIEWS_JSONL]
    texte = []
    for kanal, kuerzel, pfad in ziele:
        t = staende[kanal]
        text = bericht(t["videos"], t["zu_jung"], t["ranking"], t["ranking_zu_jung"],
                       t["longform"], t["longform_zu_jung"], t["ohne_zuordnung"],
                       kanal=kanal, kuerzel=kuerzel,
                       tiktok_daten=tiktok_pro_kanal.get(kanal))
        with open(pfad, "w", encoding="utf-8") as f:
            f.write(text)
        print(text)
        texte.append(text)
        pfade.append(pfad)
    # Gesamtbericht ueber alle Kanaele: Clips, Ranking, Longform und TikTok zusammen.
    gesamt = {"videos": [], "zu_jung": 0, "ranking": [], "ranking_zu_jung": 0,
              "longform": [], "longform_zu_jung": 0, "ohne_zuordnung": 0}
    for kanal in alle_kanaele:
        t = staende[kanal]
        name = kanaele.name(kanal)
        for feld in ("videos", "ranking", "longform"):
            gesamt[feld] += [dict(v, kanal_name=name) for v in t[feld]]
        for feld in ("zu_jung", "ranking_zu_jung", "longform_zu_jung", "ohne_zuordnung"):
            gesamt[feld] += t[feld]
    text = bericht(
        gesamt["videos"], gesamt["zu_jung"], gesamt["ranking"], gesamt["ranking_zu_jung"],
        gesamt["longform"], gesamt["longform_zu_jung"], gesamt["ohne_zuordnung"],
        kanal="alle", kuerzel="ALLE", kanal_name="alle Kanaele", kanal_gruppe=True,
        tiktok_daten=tiktok_gesamt({k: tiktok_pro_kanal[k] for k in alle_kanaele}))
    with open(BERICHT_ALLE, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    texte.append(text)
    pfade.append(BERICHT_ALLE)
    stand.summary("\n\n".join(t.rstrip() for t in texte))
    if os.path.exists(FENSTER_JSONL):
        pfade.append(FENSTER_JSONL)
    if os.environ.get("GITHUB_ACTIONS") and not stand.commit_push(pfade, "Views-Auswertung"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
