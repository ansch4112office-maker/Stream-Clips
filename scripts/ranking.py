"""Taegliches Ranking-Short "Top 5" aus den besten Clips der letzten 4 Tage.

Aufruf: python scripts/ranking.py  (TESTLAUF=true: nur bauen und Vorschaubilder erzeugen)

Der Workflow startet frueh am Tag (zeitgleich mit daily.yml) und plant die Veroeffentlichung
fuer den 20:03-Slot am selben Tag.

Ablauf:
  1. Warten: Vor der Auswahl wartet der Job hoechstens 30 Minuten und bis 20 Minuten vor dem
     20:03-Slot darauf, dass laufende veroeffentlichen-Laeufe fertig sind. Erst danach wird der
     neueste Stand geholt, damit die Hauptteil-Artefakte da sind. Spaetestens 20 Minuten vor dem
     20:03-Slot bricht der Lauf ab (heute kein Ranking).
  2. Kandidaten: fertige Uploads der letzten 4 Tage mit peak_start, gesichertem Hauptteil-Artefakt
     und noch nicht in data/ranking.jsonl (oder data/ranking/*.json) verwendet. Aeltere Clips ohne
     peak_start werden ausgelassen, nichts wird geraten.
  3. Punktzahl: Rang-Mix aus signale.views (40 %), chat_factor (30 %) und Gemini-score (30 %),
     hoechstens 2 Clips pro Streamer. Weniger als 5 Kandidaten mit Video: heute kein Ranking.
  4. Video: Platz 2, 4, 5, 3, 1; pro Clip 3,5 s vor peak_start bis 5 s nach peak_start
     (insgesamt 8 bis 11 s), harte Schnitte mit kurzem Whoosh aus intro.py, Lautheit -14 LUFS.
  5. Design (ASS-Overlay): dunkler Hintergrund BG_FARBE, Titel "Top 5" oben links, darunter fuenf
     Zeilen mit Nummern und Platzhalter-Balken. Der Kurztitel erscheint beim Start des Clips
     (0,15 s Einblenden) und bleibt. Clip-Box 720x864 an x=180, y=700 mit eigenem Rahmen; die
     Untertitel stecken schon im 1000x1200-Box-Video. Nur dieses Format ist als Hauptteil gueltig.
  6. Upload ueber daily_publish.youtube_upload (gleiche Quota-, Token- und Slot-Logik), eigener Slot
     um 20:03 Europe/Berlin. Auf TikTok geht es nur, solange TIKTOK_MAX_PRO_TAG 0 ist; sonst
     sind die TikTok-Plaetze des Tages fuer die besten Clips reserviert (siehe tiktok_nach_youtube).
     Daten in data/ranking.jsonl, TikTok-Status in der Statusdatei. Zusaetzlich zwei Vorschaubilder (PNG).

Umgebungsvariablen: YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN (bzw. die Variablennamen des
Kanals aus kanaele.json), ZERNIO_API_KEY, ZERNIO_TIKTOK_ACCOUNT_ID(_2), GH_TOKEN (Artefakte holen),
GEMINI_API_KEY (optional, ein Textaufruf fuer die Kurztitel), KANAL, TESTLAUF, MAX_UPLOADS
(Standard 10), PRIVACY (Standard public).
"""
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

import daily_publish
import kanaele
import layout
import stand
import tiktok
import titel as titel_regeln

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = layout.FONTS_DIR
FONT_FILE = layout.FONT_FILE

# ---------- Auswahl ----------
RANKING_VIEW_GEWICHT = 0.40   # Gewicht signale.views (Twitch-Clip-Views)
RANKING_CHAT_GEWICHT = 0.30   # Gewicht chat_factor
RANKING_SCORE_GEWICHT = 0.30  # Gewicht Gemini-score
# Signal -> Quelle in data_quality. Fehlt eine Quelle (nicht "ok"), wird ihr Gewicht herausgenommen
# und die uebrigen Gewichte werden pro Kandidat neu normiert. Alte Zeilen ohne data_quality gelten
# wie bisher als vollstaendig.
RANKING_QUELLEN = (
    ("views", "viewer_clips", RANKING_VIEW_GEWICHT, "Zuschauer-Clips"),
    ("chat_factor", "chat", RANKING_CHAT_GEWICHT, "Chat"),
    ("score", "vision", RANKING_SCORE_GEWICHT, "Gemini-Score"),
)
RANKING_TAGE = 4              # Kandidaten der letzten so vielen Tage
RANKING_MAX_PRO_STREAMER = 2  # hoechstens so viele Clips pro Streamer
RANKING_MIN_CLIPS = 5         # weniger Kandidaten: kein Ranking
RANKING_REIHENFOLGE = (2, 4, 5, 3, 1)  # Reihenfolge im Video (Platz 1 am Ende)

# ---------- Schnitt ----------
RANKING_VORLAUF_S = 3.5       # peak_start minus so viele Sekunden
RANKING_NACHLAUF_S = 5.0      # peak_start plus so viele Sekunden (Nachlauf)
RANKING_MIN_S = 8.0           # so lang muss jeder Clip im Ranking sein
RANKING_MAX_S = 11.0          # so lang darf jeder Clip hoechstens sein
RANKING_GESAMT_MAX_S = 60.0   # Gesamtlaenge hoechstens so lang

# ---------- Upload ----------
RANKING_SLOT_STUNDE = 20      # eigener Slot um 20:03 Europe/Berlin (letzter Upload des Tages)
RANKING_SLOT_MINUTE = 3
RANKING_WARTE_MAX_MIN = 30    # so lange hoechstens auf laufende veroeffentlichen-Laeufe warten
RANKING_SLOT_VORLAUF_MIN = 20 # so viele Minuten vor dem 20:03-Slot muss das Warten enden
RANKING_WARTE_POLL_S = 15     # Abfrageabstand beim Warten in Sekunden
RANKING_KIND = "ranking"
RANKING_VARIANTE = "ranking-top5"
RANKING_JSONL = stand.RANKING_JSONL
AUSGABE_ORDNER = "ranking_out"

# ---------- Design (hier nachjustieren) ----------
RANKING_HINTERGRUND = layout.BG_FARBE
RANKING_TITEL_TEXT = "Top 5"
RANKING_FARBE_GELB = "#FFC700"
RANKING_FARBE_GRAU = "#9A9A9A"
RANKING_FARBE_PLATZHALTER = "#2B2B2B"
RANKING_FARBE_WEISS = "#FFFFFF"
RANKING_FARBE_SCHWARZ = "#000000"
RANKING_SCHRIFT = "Montserrat ExtraBold"
RANKING_TITEL_PX = 96
RANKING_TITEL_BORD = 0
RANKING_TITEL_X = 56
RANKING_TITEL_Y = 150
RANKING_ZAHL_PX = 60
RANKING_ZAHL_BORD = 0
RANKING_KURZTITEL_PX = 52
RANKING_KURZTITEL_BORD = 0
RANKING_LISTE_X = 56
RANKING_KURZTITEL_X = 146
RANKING_LISTE_Y = 290
RANKING_ZEILEN_ABSTAND = 78
RANKING_KURZTITEL_Y_VERSATZ = (RANKING_ZAHL_PX - RANKING_KURZTITEL_PX) // 2
RANKING_KURZTITEL_Y_VERSATZ_ZWEI = 7
RANKING_KURZTITEL_MAX_BREITE = 894
RANKING_FADE_MS = 150
RANKING_PLATZHALTER_H = 28
RANKING_PLATZHALTER_RADIUS = 8
RANKING_PLATZHALTER_BREITEN = {1: 380, 2: 320, 3: 330, 4: 250, 5: 300}
RANKING_PLATZHALTER_Y_VERSATZ = (RANKING_ZAHL_PX - RANKING_PLATZHALTER_H) // 2
# Clip-Box: 1000x1200-Box-Video mit Faktor 0,72 -> 720x864, an x=180, y=700.
RANKING_BOX_W = 720
RANKING_BOX_H = 864
RANKING_BOX_X = 180
RANKING_BOX_Y = 700
RANKING_BOX_RADIUS = 32
RANKING_BOX_ENDE_Y = RANKING_BOX_Y + RANKING_BOX_H  # 1564; darunter bleibt alles frei

W, H = layout.W, layout.H
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"
SR = 48000


# ---------- kleine Helfer ----------
def _zahl(wert):
    try:
        x = float(wert)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def _clip_id(d):
    run_id, clip = d.get("run_id"), d.get("clip")
    if run_id in (None, "") or not clip:
        return ""
    return f"{run_id}/{clip}"


def anzeigename_von(d):
    """Anzeigename des Clips; fehlt er, der Streamer-Login (nichts raten)."""
    return str(d.get("anzeigename") or d.get("streamer") or "").strip()


def clip_fenster(peak, laenge):
    """(start, dauer) fuer den Hoehepunkt-Schnitt eines Clips, oder None.

    Fenster: peak_start minus RANKING_VORLAUF_S bis peak_start plus RANKING_NACHLAUF_S, auf die
    Cliplaenge begrenzt, insgesamt RANKING_MIN_S bis RANKING_MAX_S Sekunden.
    """
    try:
        p = float(peak)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(p) or p < 0:
        return None
    l = None
    if laenge is not None:
        try:
            l = float(laenge)
        except (TypeError, ValueError):
            l = None
        if l is not None and (not math.isfinite(l) or l <= 0):
            return None
    start = max(0.0, p - RANKING_VORLAUF_S)
    ende = p + RANKING_NACHLAUF_S
    if l is not None:
        ende = min(ende, l)
    if ende - start < RANKING_MIN_S:
        ende = min(l, start + RANKING_MIN_S) if l is not None else start + RANKING_MIN_S
        if ende - start < RANKING_MIN_S:
            start = max(0.0, ende - RANKING_MIN_S)
    if ende - start < RANKING_MIN_S - 1e-6:
        return None
    if ende - start > RANKING_MAX_S:
        ende = start + RANKING_MAX_S
    return round(start, 3), round(ende - start, 3)


def _raenge(werte):
    """Rang 0..n-1 (aufsteigend, gleiche Werte bekommen den mittleren Rang)."""
    order = sorted(range(len(werte)), key=lambda i: werte[i])
    r = [0.0] * len(werte)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and werte[order[j + 1]] == werte[order[i]]:
            j += 1
        mittel = (i + j) / 2
        for k in range(i, j + 1):
            r[order[k]] = mittel
        i = j + 1
    return r


def quelle_status(c, quelle):
    """Status einer Quelle aus data_quality oder None, wenn die Zeile alt/ohne Angabe ist."""
    dq = c.get("data_quality")
    if not isinstance(dq, dict) or quelle not in dq:
        return None
    return str(dq.get(quelle) or "").strip().lower()


def signal_verfuegbar(c, quelle):
    """True, wenn das Signal ranken darf: Quelle "ok" oder alte Zeile ohne data_quality."""
    status = quelle_status(c, quelle)
    return status is None or status == "ok"


def rang_mix(cands):
    """Rang-Mix aus views (40 %), chat_factor (30 %) und score (30 %). Gibt Kopien mit 'punkte'.

    Fehlt bei einem Kandidaten eine Quelle (data_quality nicht "ok"), wird dieses Signal fuer ihn
    herausgenommen und die Gewichte seiner uebrigen Signale werden neu normiert. Fehlende Daten
    werden so weder als 0 noch als schlechter Wert gewertet.
    """
    n = len(cands)
    if not n:
        return []
    scores = [0.0] * n
    gewichte = [0.0] * n
    for feld, quelle, gewicht, _name in RANKING_QUELLEN:
        idx = [i for i, c in enumerate(cands) if signal_verfuegbar(c, quelle)]
        if not idx:
            continue
        werte = [_zahl(cands[i].get(feld)) for i in idx]
        raenge = _raenge(werte)
        m = len(idx)
        for k, i in enumerate(idx):
            norm = raenge[k] / (m - 1) if m > 1 else 0.0
            scores[i] += gewicht * norm
            gewichte[i] += gewicht
    out = []
    for c, s, g in zip(cands, scores, gewichte):
        kopie = dict(c)
        kopie["punkte"] = round(s / g, 6) if g > 0 else 0.0
        out.append(kopie)
    return out


def fehlende_quellen(cands):
    """Quellen, die nicht bei allen Kandidaten "ok" sind: {quelle: {name, anzahl, gesamt}}."""
    out = {}
    for _feld, quelle, _gewicht, name in RANKING_QUELLEN:
        anzahl = sum(1 for c in cands if not signal_verfuegbar(c, quelle))
        if anzahl:
            out[quelle] = {"name": name, "anzahl": anzahl, "gesamt": len(cands)}
    return out


def quellen_warnung(cands):
    """Deutlicher Warntext fuer Log und Bericht, leer wenn alle Quellen ok sind."""
    fehlt = fehlende_quellen(cands)
    if not fehlt:
        return ""
    teile = [f"{d['name']} fehlt bei {d['anzahl']} von {d['gesamt']} Kandidaten"
             for d in fehlt.values()]
    return ("Ranking mit fehlenden Datenquellen berechnet, Gewichte der uebrigen Signale neu "
            "normiert: " + "; ".join(teile) + ".")


def _kanal_sicher(kanal):
    return "".join(ch for ch in str(kanal) if ch.isalnum() or ch in ("-", "_")) or "kanal"


def _status_pfad(datum, kanal):
    """Statusdatei: Hauptkanal data/ranking/<datum>.json, weitere <datum>_<kanal>.json."""
    if kanal == kanaele.standard():
        return os.path.join(stand.RANKING_DIR, f"{datum}.json")
    return os.path.join(stand.RANKING_DIR, f"{datum}_{_kanal_sicher(kanal)}.json")


def verwendete_clip_ids(zeilen=None, kanal=None):
    """Clip-IDs, die schon in einem frueheren Ranking dieses Kanals (oder Versuch) steckten."""
    kanal = kanal or kanaele.standard()
    ids = set()
    for z in (stand.ranking_rows() if zeilen is None else zeilen):
        if kanaele.kanal_fuer_eintrag(z) != kanal:
            continue
        for c in z.get("clips") or []:
            if isinstance(c, dict):
                cid = c.get("clip_id") or _clip_id(c)
                if cid:
                    ids.add(str(cid))
        for cid in z.get("clip_ids") or []:
            if cid:
                ids.add(str(cid))
    for datei in stand.ranking_files():
        if kanaele.kanal_fuer_eintrag(datei) != kanal:
            continue
        for c in datei.get("clips") or []:
            if isinstance(c, dict):
                cid = c.get("clip_id") or _clip_id(c)
                if cid:
                    ids.add(str(cid))
    return ids


def lade_kandidaten(jetzt=None, uploads=None, verwendet=None, kanal=None):
    """Alle Kandidaten der letzten RANKING_TAGE Tage mit Video-Artefakt und peak_start.

    kanal waehlt den Kanal (Standard: Hauptkanal). Jeder Kanal hat sein eigenes Ranking aus
    seinen eigenen Clips.
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    ziel_kanal = kanal or kanaele.standard()
    grenze = jetzt - timedelta(days=RANKING_TAGE)
    uploads = stand.upload_files() if uploads is None else uploads
    verwendet = verwendete_clip_ids(kanal=ziel_kanal) if verwendet is None else set(verwendet)
    out = []
    for d in uploads:
        if d.get("status") != stand.STATUS_FERTIG or not d.get("video_id"):
            continue
        # Jeder Kanal hat sein eigenes Ranking: nur Clips dieses Kanals.
        if kanaele.kanal_fuer_eintrag(d) != ziel_kanal:
            continue
        wann = stand.parse_iso(d.get("uploaded_at"))
        if not wann or wann < grenze or wann > jetzt + timedelta(minutes=10):
            continue
        if d.get("peak_start") is None:
            continue  # aeltere Clips ohne peak_start: auslassen, nicht raten
        peak = _zahl(d.get("peak_start"))
        if peak < 0 or d.get("peak_start") in ("", None):
            continue
        cid = _clip_id(d)
        if not cid or cid in verwendet:
            continue
        # Ohne gesicherten Hauptteil (Artefakt) ist das Video fuer das Ranking nicht da.
        if not d.get("haupt_artefakt") or not d.get("render_run_id"):
            continue
        laenge = d.get("laenge")
        if clip_fenster(peak, laenge) is None:
            continue
        signale = d.get("signale") if isinstance(d.get("signale"), dict) else {}
        out.append({
            "clip_id": cid,
            "run_id": str(d.get("run_id")),
            "clip": str(d.get("clip")),
            "streamer": str(d.get("streamer") or "").strip(),
            "anzeigename": anzeigename_von(d),
            "video_id": str(d.get("video_id")),
            "vod_url": str(d.get("vod_url") or "").strip(),
            "vod_id": str(d.get("vod_id") or "").strip(),
            "start_abs": d.get("start_abs"),
            "uploaded_at": wann.isoformat(timespec="seconds"),
            "peak_start": peak,
            "laenge": _zahl(laenge) if laenge is not None else None,
            "hook_text": str(d.get("hook_text") or "").strip(),
            "title": str(d.get("title") or "").strip(),
            "titel_roh": str(d.get("titel_roh") or "").strip(),
            "spiel": str(d.get("spiel") or "").strip(),
            "event": str(d.get("event") or "").strip(),
            "score": _zahl(d.get("score")),
            "views": _zahl(signale.get("views")),
            "chat_factor": _zahl(signale.get("chat_factor")),
            "data_quality": d.get("data_quality") if isinstance(d.get("data_quality"), dict) else None,
            "haupt_artefakt": str(d.get("haupt_artefakt")),
            "render_run_id": str(d.get("render_run_id")),
        })
    return out


def waehle_top5(cands, video_pruefen=None):
    """Beste 5 Clips nach Rang-Mix, hoechstens 2 pro Streamer, nur mit brauchbarem Video.

    video_pruefen(clip) gibt True/False zurueck (z. B. Hauptteil-Artefakt ladbar) und darf
    clip["_video_pfad"] setzen. Rueckgabe in Platz-Reihenfolge (Platz 1 zuerst), je mit
    "platz", "schnitt_von", "schnitt_dauer". Weniger als 5 -> [].
    """
    bewertet = rang_mix(cands)
    bewertet.sort(key=lambda c: (-c["punkte"], -c.get("views", 0.0), -c.get("chat_factor", 0.0),
                                 -c.get("score", 0.0), c.get("clip_id", "")))
    gewaehlt, pro_streamer = [], {}
    for c in bewertet:
        if len(gewaehlt) >= RANKING_MIN_CLIPS:
            break
        wer = str(c.get("streamer") or "").strip().lower()
        if pro_streamer.get(wer, 0) >= RANKING_MAX_PRO_STREAMER:
            continue
        fenster = clip_fenster(c.get("peak_start"), c.get("laenge"))
        if not fenster:
            continue
        if video_pruefen is not None:
            try:
                if not video_pruefen(c):
                    continue
            except Exception as e:  # noqa: BLE001
                print("Video nicht pruefbar:", c.get("clip_id"), str(e)[:200])
                continue
        pro_streamer[wer] = pro_streamer.get(wer, 0) + 1
        kopie = dict(c)
        kopie["platz"] = len(gewaehlt) + 1
        kopie["schnitt_von"], kopie["schnitt_dauer"] = fenster
        gewaehlt.append(kopie)
    if len(gewaehlt) < RANKING_MIN_CLIPS:
        return []
    return gewaehlt


# ---------- Texte ----------
def _vier_woerter(text):
    text = titel_regeln.ohne_hashtags(str(text or ""))
    text = re.sub(r"^\s*\d+[\.\)]\s*", "", text)
    text = " ".join(text.split()).strip("\"'“”„")
    return " ".join(text.split()[:4])


def kurztitel_lokal(clip):
    """Kurztitel aus hook_text (hoechstens 4 Woerter), mit Anzeigename, wenn es in 4 Woerter passt."""
    name = anzeigename_von(clip)
    hook = _vier_woerter(clip.get("hook_text") or "")
    if not hook:
        roh = clip.get("titel_roh") or clip.get("title") or ""
        rest = titel_regeln.situation_aus_titel(titel_regeln.ohne_hashtags(roh), name,
                                               clip.get("streamer") or "")
        hook = _vier_woerter(rest or roh)
    if name and hook:
        if len(name.split()) + len(hook.split()) <= 4:
            return f"{name}: {hook}"
        return hook
    return hook or name or "Clip"


def _frage_gemini_kurztitel(prompt):
    from gemini import ask

    schema = {
        "type": "OBJECT",
        "properties": {"titel": {"type": "ARRAY", "items": {"type": "STRING"}}},
        "required": ["titel"],
    }
    return ask([{"text": prompt}], schema, temperature=0.2, attempts=2)


def kurztitel_bestimmen(clips, ask_fn=None):
    """Kurztitel fuer alle 5 Clips in der Reihenfolge von clips (Platz 1..5).

    Wenn moeglich, EIN Gemini-Textaufruf fuer alle 5 (nur Text, kein Video). Danach werden alle
    Titel auf hoechstens 4 Woerter gekuerzt; faellt Gemini aus, gilt der lokale Kurztitel aus
    hook_text.
    """
    lokal = [kurztitel_lokal(c) for c in clips]
    if ask_fn is None and os.environ.get("GEMINI_API_KEY", "").strip():
        ask_fn = _frage_gemini_kurztitel
    gemini_titel = [""] * len(clips)
    if ask_fn is not None:
        zeilen = "\n".join(
            f"{i + 1}. Anzeigename: {anzeigename_von(c)} | hook_text: {c.get('hook_text') or ''} "
            f"| Titel: {c.get('title') or c.get('titel_roh') or ''}"
            for i, c in enumerate(clips)
        )
        prompt = (
            "Gib fuer diese 5 Twitch-Clips je einen sehr kurzen Kurztitel fuer ein Ranking-Video.\n"
            "Regeln: deutsch, hoechstens 4 Woerter pro Titel, keine Hashtags, keine Anfuehrungszeichen, "
            "keine Nummerierung. Nimm den Anzeigenamen mit auf, wenn er in die 4 Woerter passt. "
            "Der Titel muss zum hook_text passen und darf nichts versprechen, was nicht im Clip ist.\n"
            + titel_regeln.UMLAUTE_HINWEIS + "\n"
            "Gib ein JSON-Objekt mit dem Feld \"titel\" zurueck: eine Liste mit genau 5 Texten in "
            "derselben Reihenfolge wie unten.\n\n" + zeilen
        )
        try:
            antwort = ask_fn(prompt)
            liste = None
            if isinstance(antwort, dict):
                liste = antwort.get("titel") or antwort.get("titles") or antwort.get("kurztitel")
            if isinstance(liste, list):
                for i in range(min(len(clips), len(liste))):
                    bereinigt = _vier_woerter(liste[i])
                    if bereinigt:
                        gemini_titel[i] = bereinigt
        except (Exception, SystemExit) as e:  # noqa: BLE001
            print("Kurztitel von Gemini fehlgeschlagen, nehme hook_text:", stand.kurz(e, 200))
    ergebnis = []
    for i in range(len(clips)):
        wert = gemini_titel[i] or lokal[i]
        ergebnis.append(_vier_woerter(wert) or lokal[i] or "Clip")
    return ergebnis


def ranking_titel_text(clips):
    """'Top 5 Twitch Clips der Woche: <Anzeigename 1>, <Anzeigename 2>, <Anzeigename 3>' (max. 100)."""
    sortiert = sorted(clips, key=lambda c: int(c.get("platz", 99)))
    namen = [anzeigename_von(c) for c in sortiert[:3] if anzeigename_von(c)]
    kopf = "Top 5 Twitch Clips der Woche: "
    text = kopf + ", ".join(namen)
    while len(text) > titel_regeln.TITEL_GESAMT_MAX and len(namen) > 1:
        namen = namen[:-1]
        text = kopf + ", ".join(namen)
    if len(text) > titel_regeln.TITEL_GESAMT_MAX:
        text = titel_regeln.kuerzen(text, titel_regeln.TITEL_GESAMT_MAX)
    return text.strip()


def ranking_hashtags(clips):
    """Alle Anzeigenamen als Hashtags, plus Spiel/Event, wenn es bei mehreren Clips dasselbe ist."""
    tags = []
    for c in sorted(clips, key=lambda c: int(c.get("platz", 99))):
        tag = titel_regeln.hashtag(anzeigename_von(c))
        if tag and not titel_regeln.ist_generisch(tag) and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    zaehler = {}
    for c in clips:
        wert = str(c.get("spiel") or c.get("event") or "").strip()
        if wert:
            zaehler[wert] = zaehler.get(wert, 0) + 1
    mehrfach = sorted((w for w, n in zaehler.items() if n >= 2), key=lambda w: (-zaehler[w], w))
    for wert in mehrfach:
        tag = titel_regeln.hashtag(wert)
        if tag and not titel_regeln.ist_generisch(tag) and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    return tags


def ranking_titel_voll(titel_text, hashtags):
    """Fertiger Titel ohne Hashtags (hoechstens 100 Zeichen).

    hashtags bleibt fuer bestehende Aufrufer in der Signatur; die Hashtags stehen nur in der
    Beschreibung, nicht im Titel.
    """
    return str(titel_text or "").strip()[:titel_regeln.TITEL_GESAMT_MAX]


def ranking_api_tags(hashtags):
    tags = []
    for tag in hashtags or []:
        text = str(tag or "").lstrip("#")
        if text and text.lower() not in {t.lower() for t in tags}:
            tags.append(text)
    for extra in ("Twitch", "Clip"):
        if extra.lower() not in {t.lower() for t in tags}:
            tags.append(extra)
    return tags


def ranking_beschreibung(clips, hashtags):
    """Je Platz eine Zeile mit Kurztitel und 'Ganzer Stream' samt Zeitmarke, danach die Hashtags."""
    zeilen = []
    for c in sorted(clips, key=lambda c: int(c.get("platz", 99))):
        zeile = f"{int(c['platz'])}. {anzeigename_von(c)}: {c.get('kurztitel') or ''}".rstrip()
        url = str(c.get("vod_url") or "").strip()
        if url:
            marke = daily_publish.zeitmarke(c.get("start_abs"))
            zeile += f" – Ganzer Stream: {url}" + (f"?t={marke}" if marke else "")
        zeilen.append(zeile)
    bloecke = ["\n".join(zeilen)]
    if hashtags:
        bloecke.append(" ".join(hashtags))
    return "\n\n".join(bloecke)


def slot_frist(jetzt=None):
    """Spaetester Zeitpunkt fuer Warten und Auswahl, damit der Upload vor 20:03 passiert."""
    jetzt = jetzt or datetime.now(timezone.utc)
    tag = jetzt.astimezone(stand.BERLIN).date()
    slot = datetime(tag.year, tag.month, tag.day, RANKING_SLOT_STUNDE, RANKING_SLOT_MINUTE,
                    tzinfo=stand.BERLIN)
    return slot - timedelta(minutes=RANKING_SLOT_VORLAUF_MIN)


def warte_auf_veroeffentlichen(deadline, active_fn=None, state_fn=None,
                               sleep_fn=None, now_fn=None, poll_s=None):
    """Wartet, bis alle jetzt aktiven veroeffentlichen-Laeufe fertig sind.

    So sind die Hauptteil-Artefakte da, bevor Kandidaten geladen werden. Neue Laeufe, die erst
    waehrend des Wartens starten, verlaengern die Wartezeit nicht. Gibt True zurueck, wenn alle
    erfassten Laeufe fertig sind, und False, wenn die Frist ablaeuft.
    """
    active_fn = active_fn or (lambda: stand.active_runs("veroeffentlichen.yml"))
    state_fn = state_fn or stand.run_state
    sleep_fn = sleep_fn or time.sleep
    now_fn = now_fn or (lambda: datetime.now(timezone.utc))
    poll_s = RANKING_WARTE_POLL_S if poll_s is None else poll_s
    laeufe = active_fn()
    if laeufe is None:
        print("Abfrage der veroeffentlichen-Laeufe fehlgeschlagen, warte nicht.")
        return True
    offen = {}
    for r in laeufe:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("databaseId") or r.get("id") or "").strip()
        if rid:
            offen[rid] = str(r.get("displayTitle") or rid)
    if not offen:
        return True
    print(f"{len(offen)} veroeffentlichen-Lauf/Laeufe noch aktiv, warte auf die Hauptteile: "
          + ", ".join(offen.values()))
    while offen:
        for rid in list(offen):
            zustand = state_fn(rid)
            if isinstance(zustand, dict) and str(zustand.get("status") or "").lower() == "completed":
                print(f"veroeffentlichen-Lauf {rid} ist fertig.")
                offen.pop(rid, None)
        if not offen:
            return True
        jetzt = now_fn()
        if jetzt >= deadline:
            print("Frist erreicht, noch nicht fertig: " + ", ".join(offen.values()))
            return False
        warten = min(poll_s, max(0.0, (deadline - jetzt).total_seconds()))
        if warten > 0:
            sleep_fn(warten)
    return True


def heute_belegt(jetzt=None, kanal=None):
    """Anzahl Uploads des Kanals am heutigen Tag (Europe/Berlin) laut data/uploads/.

    Fuer den Lauf am Morgen zaehlt das Tageskontingent des Kalendertags, nicht die letzten
    24 Stunden: sonst wuerden die Uploads des Vortags den Platz fuer das Ranking blockieren.
    Jede Upload-Datei zaehlt einmal (Schluessel aus stand.upload_key).
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    ziel_kanal = kanal or kanaele.standard()
    heute = jetzt.astimezone(stand.BERLIN).date().isoformat()
    gesehen = set()
    for d in stand.upload_files():
        if str(d.get("datum") or "") != heute:
            continue
        if kanaele.kanal_fuer_eintrag(d) != ziel_kanal:
            continue
        gesehen.add(stand.upload_key(d))
    return len(gesehen)


def ranking_slot(jetzt=None):
    """Naechster 20:03-Slot (Europe/Berlin) als UTC-ISO-Text (mindestens 10 Minuten voraus)."""
    jetzt = jetzt or datetime.now(timezone.utc)
    tag = jetzt.astimezone(stand.BERLIN).date()
    for i in range(0, 4):
        d = tag + timedelta(days=i)
        zeit = datetime(d.year, d.month, d.day, RANKING_SLOT_STUNDE, RANKING_SLOT_MINUTE,
                        tzinfo=stand.BERLIN)
        if zeit - jetzt >= timedelta(minutes=daily_publish.PUBLISH_VORLAUF_MIN):
            return stand.iso_utc(zeit)
    return stand.iso_utc(datetime(tag.year, tag.month, tag.day, 0, 0, tzinfo=stand.BERLIN)
                         + timedelta(days=1))


# ---------- Design (ASS-Overlay) ----------
def _ts(sec):
    sec = max(0.0, float(sec))
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _ass_farbe(hexfarbe):
    h = str(hexfarbe or RANKING_FARBE_WEISS).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6:
        h = "FFFFFF"
    # ASS nutzt BGR statt RGB
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&"


def _ass_escape(text):
    return str(text or "").replace("{", "(").replace("}", ")").replace("\r", " ").replace("\n", " ").strip()


def _text_breite(text, groesse):
    try:
        from PIL import ImageFont

        return ImageFont.truetype(FONT_FILE, groesse).getlength(text)
    except Exception:  # noqa: BLE001 - grobe Schaetzung, wenn Pillow fehlt
        return len(text) * groesse * 0.62


def kurztitel_layout(text):
    """(Schriftgroesse, ASS-Text) fuer einen Kurztitel; bei Bedarf zwei Zeilen oder kleiner."""
    text = str(text or "").strip()
    if not text:
        return RANKING_KURZTITEL_PX, ""
    woerter = text.split()
    max_breite = RANKING_KURZTITEL_MAX_BREITE
    max_hoehe = RANKING_ZEILEN_ABSTAND - 12
    for groesse in range(RANKING_KURZTITEL_PX, 27, -2):
        if _text_breite(text, groesse) <= max_breite:
            return groesse, _ass_escape(text)
        if len(woerter) > 1:
            beste = None
            for k in range(1, len(woerter)):
                links, rechts = " ".join(woerter[:k]), " ".join(woerter[k:])
                b = max(_text_breite(links, groesse), _text_breite(rechts, groesse))
                if beste is None or b < beste[0]:
                    beste = (b, links, rechts)
            if beste and beste[0] <= max_breite and groesse * 2 * 1.15 <= max_hoehe:
                return groesse, _ass_escape(beste[1]) + "\\N" + _ass_escape(beste[2])
    return 28, _ass_escape(text)


def _ass_runde_ecken(w, h, r):
    """ASS-Zeichenanweisung fuer ein Rechteck w x h mit Eckenradius r (Ursprung links oben)."""
    r = max(0.0, min(r, w / 2, h / 2))
    return (
        f"m {r:.1f} 0 l {w - r:.1f} 0 b {w:.1f} 0 {w:.1f} 0 {w:.1f} {r:.1f} "
        f"l {w:.1f} {h - r:.1f} b {w:.1f} {h:.1f} {w:.1f} {h:.1f} {w - r:.1f} {h:.1f} "
        f"l {r:.1f} {h:.1f} b 0 {h:.1f} 0 {h:.1f} 0 {h - r:.1f} "
        f"l 0 {r:.1f} b 0 0 0 0 {r:.1f} 0"
    )


def ranking_ass(clips, gesamt_dauer, startzeiten):
    """ASS-Overlay: Titel oben links, Zahlen mit Platzhaltern, Kurztitel beim Clipstart."""
    stil = (f"Style: Ranking,{RANKING_SCHRIFT},{RANKING_ZAHL_PX},&H00FFFFFF,&H00FFFFFF,"
            f"&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{RANKING_ZAHL_BORD},0,7,0,0,0,1")
    zeilen = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {W}",
        f"PlayResY: {H}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        stil,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    ende = _ts(gesamt_dauer)
    # Titel "Top 5" links oben, weiss, ohne Gelb-Aufteilung.
    zeilen.append(
        f"Dialogue: 0,{_ts(0)},{ende},Ranking,,0,0,0,,"
        f"{{\\an7\\pos({RANKING_TITEL_X},{RANKING_TITEL_Y})\\fs{RANKING_TITEL_PX}"
        f"\\bord{RANKING_TITEL_BORD}\\shad0\\c{_ass_farbe(RANKING_FARBE_WEISS)}}}"
        f"{_ass_escape(RANKING_TITEL_TEXT)}"
    )
    for c in sorted(clips, key=lambda c: int(c.get("platz", 99))):
        platz = int(c["platz"])
        y = RANKING_LISTE_Y + (platz - 1) * RANKING_ZEILEN_ABSTAND
        farbe = RANKING_FARBE_GELB if platz == 1 else RANKING_FARBE_GRAU
        # Zahl mit Punkt steht von Anfang an da; nur Platz 1 ist gold, 2-5 sind grau.
        zeilen.append(
            f"Dialogue: 0,{_ts(0)},{ende},Ranking,,0,0,0,,"
            f"{{\\an7\\pos({RANKING_LISTE_X},{y})\\fs{RANKING_ZAHL_PX}\\bord{RANKING_ZAHL_BORD}"
            f"\\shad0\\c{_ass_farbe(farbe)}}}{platz}."
        )
        start = float(startzeiten.get(platz, 0.0) or 0.0)
        # Bis der Clip beginnt, steht an der Stelle des Kurztitels ein grauer Platzhalter-Balken.
        if start > 0.001:
            breite = RANKING_PLATZHALTER_BREITEN.get(platz, 300)
            form = _ass_runde_ecken(breite, RANKING_PLATZHALTER_H, RANKING_PLATZHALTER_RADIUS)
            zeilen.append(
                f"Dialogue: 0,{_ts(0)},{_ts(start)},Ranking,,0,0,0,,"
                f"{{\\an7\\pos({RANKING_KURZTITEL_X},"
                f"{y + RANKING_PLATZHALTER_Y_VERSATZ})\\fs1\\bord0\\shad0"
                f"\\c{_ass_farbe(RANKING_FARBE_PLATZHALTER)}\\p1}}{form}{{\\p0}}"
            )
        # Kurztitel erscheint beim Start des Clips (0,15 s einblenden) und bleibt bis zum Ende.
        groesse, text_ass = kurztitel_layout(c.get("kurztitel") or "")
        if not text_ass:
            continue
        y_text = y + (RANKING_KURZTITEL_Y_VERSATZ_ZWEI if "\\N" in text_ass
                      else RANKING_KURZTITEL_Y_VERSATZ)
        zeilen.append(
            f"Dialogue: 0,{_ts(start)},{ende},Ranking,,0,0,0,,"
            f"{{\\an7\\pos({RANKING_KURZTITEL_X},{y_text})\\fs{groesse}"
            f"\\bord{RANKING_KURZTITEL_BORD}\\shad0\\c{_ass_farbe(RANKING_FARBE_WEISS)}"
            f"\\fad({RANKING_FADE_MS},0)}}{text_ass}"
        )
    return "\n".join(zeilen) + "\n"


# ---------- Medien ----------
def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def hat_audio(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    return bool(r.stdout.strip())


def video_masse(path):
    """(Breite, Hoehe) des ersten Videostreams per ffprobe."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    streams = json.loads(out).get("streams") or []
    if not streams:
        raise ValueError("kein Videobild")
    return int(streams[0]["width"]), int(streams[0]["height"])


def video_pruefen(clip, zielordner=None):
    """Laedt das Hauptteil-Artefakt und prueft per ffprobe, dass es 1000x1200 ist.

    Aeltere Hauptteile in 1080x1920 werden ausgelassen und geloggt. Setzt bei Erfolg
    clip["_video_pfad"].
    """
    if zielordner is None:
        zielordner = tempfile.mkdtemp(prefix="ranking_clips_")
    pfad = hole_video(clip, zielordner)
    if not pfad:
        return False
    try:
        w, h = video_masse(pfad)
    except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
        print(f"Hauptteil fuer {clip.get('clip_id')} nicht lesbar ({str(e)[:160]}), ausgelassen.")
        return False
    if (w, h) != (layout.BOX_W, layout.BOX_H):
        print(f"Hauptteil fuer {clip.get('clip_id')} hat {w}x{h} statt "
              f"{layout.BOX_W}x{layout.BOX_H} (altes Format), ausgelassen.")
        return False
    clip["_video_pfad"] = pfad
    return True


def _segment_schneiden(quelle, start, dauer, ziel):
    """Schneidet dauer Sekunden ab start aus dem Box-Video und skaliert auf 720x864."""
    audio = hat_audio(quelle)
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", quelle]
    if not audio:
        cmd += ["-f", "lavfi", "-t", f"{dauer:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
    cmd += [
        "-t", f"{dauer:.3f}",
        "-vf", (f"fps=30,scale={RANKING_BOX_W}:{RANKING_BOX_H}:flags=lanczos,"
                "setsar=1,format=yuv420p"),
        "-map", "0:v",
    ]
    if audio:
        cmd += ["-map", "0:a", "-c:a", "aac", "-b:a", "160k", "-ar", str(SR), "-ac", "2"]
    else:
        cmd += ["-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-ar", str(SR), "-ac", "2"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-movflags", "+faststart", ziel]
    subprocess.run(cmd, check=True)


def baue_video(clips, ausgabe, arbeitsordner=None, vorschau=True,
               vorschau_praefix=None):
    """Baut das Ranking-Video aus 5 Clips (mit 'platz', 'kurztitel', 'schnitt_von',
    'schnitt_dauer', 'haupt_datei' oder '_video_pfad'). Erzeugt zwei Vorschaubilder (PNG).

    Rueckgabe: dict mit dauer, startzeiten, vorschau (Liste der PNG-Pfade), ass.
    """
    if len(clips) != RANKING_MIN_CLIPS:
        raise ValueError(f"fuer das Ranking werden genau {RANKING_MIN_CLIPS} Clips gebraucht")
    by_platz = {int(c["platz"]): c for c in clips}
    if set(by_platz) != {1, 2, 3, 4, 5}:
        raise ValueError("Plaetze 1 bis 5 muessen genau einmal vorkommen")
    tmp = arbeitsordner or tempfile.mkdtemp(prefix="ranking_")
    os.makedirs(tmp, exist_ok=True)

    segmente, dauer_je_platz = {}, {}
    for platz in RANKING_REIHENFOLGE:
        c = by_platz[platz]
        quelle = c.get("haupt_datei") or c.get("_video_pfad")
        if not quelle or not os.path.exists(quelle):
            raise RuntimeError(f"Clip {c.get('clip_id', platz)}: Hauptteil-Datei fehlt")
        if c.get("schnitt_von") is not None and c.get("schnitt_dauer") is not None:
            start, dauer = float(c["schnitt_von"]), float(c["schnitt_dauer"])
        else:
            start, dauer = clip_fenster(c.get("peak_start"), c.get("laenge")) or (None, None)
        if start is None or dauer is None:
            raise RuntimeError(f"Clip {c.get('clip_id', platz)}: kein gueltiges Zeitfenster")
        ziel = os.path.join(tmp, f"teil_{platz}.mp4")
        _segment_schneiden(quelle, start, dauer, ziel)
        segmente[platz] = ziel
        dauer_je_platz[platz] = probe_duration(ziel)

    startzeiten, t = {}, 0.0
    for platz in RANKING_REIHENFOLGE:
        startzeiten[platz] = round(t, 3)
        t += dauer_je_platz[platz]
    gesamt = round(t, 3)
    if gesamt > RANKING_GESAMT_MAX_S + 0.1:
        raise RuntimeError(f"Ranking-Video zu lang ({gesamt:.1f} s > {RANKING_GESAMT_MAX_S:.0f} s)")

    ass_pfad = os.path.join(tmp, "ranking.ass")
    with open(ass_pfad, "w", encoding="utf-8") as f:
        f.write(ranking_ass(clips, gesamt, startzeiten))

    # Eigener Ranking-Rahmen (1080x1920, BG_FARBE, transparentes 720x864-Fenster, Radius 32).
    import karte as karte_modul  # noqa: E402 - erst hier, damit Import ohne Pillow geht

    rahmen_pfad = os.path.join(tmp, "ranking_rahmen.png")
    karte_modul.rahmen_png(rahmen_pfad, RANKING_BOX_X, RANKING_BOX_Y, RANKING_BOX_W,
                           RANKING_BOX_H, RANKING_BOX_RADIUS, RANKING_HINTERGRUND)

    # Whoosh aus intro.py fuer die harten Schnitte zwischen den Clips
    import intro as intro_modul  # noqa: E402 - erst hier, damit Import ohne Pillow geht

    whoosh_pfad = os.path.join(tmp, "whoosh.wav")
    whoosh_laenge = float(getattr(intro_modul, "WHOOSH_LEN", 0.3) or 0.3)
    intro_modul.whoosh(whoosh_pfad, whoosh_laenge)
    naehte = list(RANKING_REIHENFOLGE[1:])  # je Clip nach dem ersten beginnt ein Schnitt

    teile = []
    for platz in RANKING_REIHENFOLGE:
        teile += ["-i", segmente[platz]]
    for _ in naehte:
        teile += ["-i", whoosh_pfad]
    whoosh_idx = len(RANKING_REIHENFOLGE)
    rahmen_idx = whoosh_idx + len(naehte)
    teile += ["-i", rahmen_pfad]

    fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    farbe = layout.hex_ffmpeg(RANKING_HINTERGRUND)
    f = []
    for i in range(len(RANKING_REIHENFOLGE)):
        f.append(f"[{i}:v]setsar=1,fps=30,format=yuv420p[v{i}]")
    f.append("".join(f"[v{i}]" for i in range(len(RANKING_REIHENFOLGE)))
             + f"concat=n={len(RANKING_REIHENFOLGE)}:v=1:a=0[vcat]")
    f.append(f"[vcat]pad={W}:{H}:{RANKING_BOX_X}:{RANKING_BOX_Y}:color={farbe}[vpad]")
    f.append(f"[{rahmen_idx}:v]format=rgba[rahmen]")
    f.append("[vpad][rahmen]overlay=0:0:format=auto[vframe]")
    f.append(f"[vframe]ass={ass_pfad}:fontsdir={FONTS_DIR}[vout]")
    for i in range(len(RANKING_REIHENFOLGE)):
        f.append(f"[{i}:a]{fmt}[a{i}]")
    f.append("".join(f"[a{i}]" for i in range(len(RANKING_REIHENFOLGE)))
             + f"concat=n={len(RANKING_REIHENFOLGE)}:v=0:a=1[acat]")
    misch = ["[acat]"]
    for j, platz in enumerate(naehte):
        delay = max(0, int((startzeiten[platz] - 0.15) * 1000))
        f.append(f"[{whoosh_idx + j}:a]{fmt},adelay={delay}|{delay}[w{j}]")
        misch.append(f"[w{j}]")
    f.append(f"{''.join(misch)}amix=inputs={len(misch)}:duration=first:normalize=0[amix]")
    f.append(f"[amix]{LOUDNORM},aresample={SR}[aton]")

    os.makedirs(os.path.dirname(ausgabe) or ".", exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + teile +
        ["-filter_complex", ";".join(f), "-map", "[vout]", "-map", "[aton]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", "-ar", str(SR), "-movflags", "+faststart", ausgabe],
        check=True,
    )

    vorschau_pfade = []
    if vorschau:
        praefix = vorschau_praefix or os.path.join(
            os.path.dirname(ausgabe) or ".", "vorschau"
        )
        for nr, anteil in enumerate((0.35, 0.80), 1):
            png = f"{praefix}_{nr}.png"
            zeitpunkt = max(0.0, min(gesamt - 0.1, gesamt * anteil))
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", f"{zeitpunkt:.3f}", "-i", ausgabe,
                 "-frames:v", "1", png],
                check=True,
            )
            vorschau_pfade.append(png)
    return {"dauer": gesamt, "startzeiten": startzeiten, "vorschau": vorschau_pfade,
            "ass": ass_pfad, "segmente": segmente}


def hole_video(clip, zielordner):
    """Holt das gesicherte Hauptteil-Artefakt (<run_id>_<clip>_haupt.mp4) vom Actions-Speicher.

    Gibt den lokalen Pfad zurueck oder None, wenn das Artefakt fehlt/abgelaufen ist.
    """
    artefakt = str(clip.get("haupt_artefakt") or "").strip()
    run_id = str(clip.get("render_run_id") or "").strip()
    run_clip = f"{clip.get('run_id')}_{clip.get('clip')}"
    if not artefakt or not run_id:
        return None
    dateiname = f"{run_clip}_haupt.mp4"
    ziel = os.path.join(zielordner, run_clip)
    os.makedirs(ziel, exist_ok=True)
    vorhanden = os.path.join(ziel, dateiname)
    if os.path.exists(vorhanden):
        return vorhanden
    r = stand.gh(["run", "download", run_id, "-n", artefakt, "-D", ziel], timeout=600)
    if r.returncode != 0:
        print(f"Hauptteil-Artefakt fuer {clip.get('clip_id')} nicht ladbar:",
              stand.kurz(r.stderr or r.stdout, 200))
        return None
    for root, _dirs, dateien in os.walk(ziel):
        if dateiname in dateien:
            return os.path.join(root, dateiname)
    print(f"Hauptteil {dateiname} im Artefakt {artefakt} nicht gefunden")
    return None


# ---------- Ablauf ----------
def _clip_eintrag(c):
    return {
        "platz": int(c["platz"]),
        "clip_id": c["clip_id"],
        "run_id": int(c["run_id"]),
        "clip": c["clip"],
        "streamer": c.get("streamer") or "",
        "anzeigename": anzeigename_von(c),
        "kurztitel": c.get("kurztitel") or "",
        "clip_video_id": c.get("video_id"),
        "score": round(_zahl(c.get("punkte")), 4),
    }


def _summary(text):
    stand.summary(text)
    print(text)


def tiktok_nach_youtube(rank_pfad, zustand, datei, titel, slot, kanal, datum=""):
    """TikTok-Schritt direkt nach dem erfolgreichen YouTube-Upload des Rankings.

    Plant dasselbe Video auf demselben 20:03-Slot auf dem TikTok-Konto des Kanals.     Schreibt vor
    dem Post "tiktok_status": "laeuft" in die Statusdatei und pusht sie; klappt der Push nicht,
    wird nicht gepostet. Steht schon "laeuft" oder "fertig" drin, wird nie erneut gepostet.
    Solange TIKTOK_MAX_PRO_TAG groesser als 0 ist (Standard 2), wird das Ranking-Short nicht auf
    TikTok gepostet: die TikTok-Plaetze des Tages gehoeren den besten Clips. Mit
    TIKTOK_MAX_PRO_TAG=0 gilt wieder der bisherige Weg.
    Gibt ein dict mit tiktok_status, tiktok_id, grund und datei_geaendert zurueck. Der Aufrufer
    committet die geaenderte Statusdatei. Fehler hier aendern den YouTube-Status nie.
    """
    out = {"tiktok_status": "uebersprungen", "tiktok_id": None, "grund": "",
           "datei_geaendert": False}
    if stand.testlauf():
        print("wuerde zu TikTok hochladen (Testlauf)")
        out["grund"] = "Testlauf"
        return out
    tpause = stand.tiktok_pause_grund(None) or stand.tiktok_pause_grund(slot)
    if tpause:
        print("TikTok uebersprungen:", tpause)
        out["grund"] = tpause
        return out
    if not tiktok.aktiv():
        print("TikTok uebersprungen: TIKTOK_AKTIV=false")
        out["grund"] = "TIKTOK_AKTIV=false"
        return out
    if not os.environ.get("ZERNIO_API_KEY", "").strip():
        print("TikTok uebersprungen: ZERNIO_API_KEY fehlt")
        out["grund"] = "ZERNIO_API_KEY fehlt"
        return out

    d = stand.read_json(rank_pfad, None)
    if not isinstance(d, dict):
        d = dict(zustand or {})
    vorhanden = str(d.get("tiktok_status") or "")
    if vorhanden == "fertig":
        print(f"TikTok schon fertig ({d.get('tiktok_post_id')}), wird nicht erneut gepostet")
        out.update(tiktok_status="fertig", tiktok_id=d.get("tiktok_post_id"))
        return out
    if vorhanden:
        print(f"TikTok hat schon Status {vorhanden}, wird nicht erneut gepostet")
        out.update(tiktok_status=vorhanden, tiktok_id=d.get("tiktok_post_id"))
        return out
    if tiktok.max_pro_tag() > 0:
        # Die TikTok-Plaetze des Tages gehoeren den besten Clips (TIKTOK_MAX_PRO_TAG). Das Ranking
        # laeuft morgens, bevor die Clips ausgewaehlt sind, und wuerde sonst einen Clip-Platz
        # belegen. Mit TIKTOK_MAX_PRO_TAG=0 (Clips aus) gilt wieder der bisherige Weg.
        grund = ("TikTok ist fuer die besten Clips des Tages reserviert "
                 f"(TIKTOK_MAX_PRO_TAG={tiktok.max_pro_tag()})")
        print("TikTok uebersprungen:", grund)
        out["grund"] = grund
        return out

    d["tiktok_status"] = "laeuft"
    stand.write_json(rank_pfad, d)
    if not stand.commit_push([rank_pfad],
                             f"Ranking TikTok vormerken: {datum or d.get('datum', '?')}"):
        print("Stand (TikTok laeuft) konnte nicht gepusht werden, kein TikTok-Post.")
        d.pop("tiktok_status", None)
        stand.write_json(rank_pfad, d)
        out.update(tiktok_status="fehler",
                   grund="Stand (laeuft) konnte nicht gepusht werden, kein TikTok-Post")
        return out

    status, post_id, fehler = daily_publish.tiktok_upload(
        datei, titel, "", slot, spiel="", kanal=kanal)
    if status == stand.STATUS_HOCHGELADEN:
        d["tiktok_status"] = "fertig"
        d["tiktok_post_id"] = post_id
        stand.write_json(rank_pfad, d)
        print("TikTok hochgeladen:", titel, post_id)
        out.update(tiktok_status="fertig", tiktok_id=post_id, datei_geaendert=True)
    elif status == "unklar":
        # Ausgang unklar: "laeuft" bleibt stehen, kein zweiter Versuch.
        print("TikTok unklar, laeuft bleibt stehen, kein zweiter Versuch:", fehler)
        out.update(tiktok_status="unklar", grund=fehler)
    else:
        d["tiktok_status"] = status
        stand.write_json(rank_pfad, d)
        print(f"TikTok {status}: {titel} {fehler}")
        out.update(tiktok_status=status, grund=fehler, datei_geaendert=True)
    return out


def main():
    testlauf = stand.testlauf()
    kanal = os.environ.get("KANAL", "").strip() or kanaele.standard()
    if kanal not in kanaele.kanaele():
        print(f"Unbekannter Kanal {kanal!r}. Erlaubt: {', '.join(kanaele.kanaele())}")
        return 2
    jetzt = datetime.now(timezone.utc)
    datum = jetzt.astimezone(stand.BERLIN).date().isoformat()
    pause = stand.pause_grund(datum)
    if pause:
        print("Upload-Pause, kein Ranking:", pause)
        _summary(f"## Ranking {datum}\n\nKein Ranking: {pause}.")
        return 0
    zeilen = stand.ranking_rows()
    if any(str(z.get("datum")) == datum and kanaele.kanal_fuer_eintrag(z) == kanal
           for z in zeilen):
        print(f"Ranking fuer {datum} ({kanal}) ist schon in {RANKING_JSONL}, nichts zu tun.")
        _summary(f"## Ranking {datum}\n\nFuer heute steht schon ein Ranking in `{RANKING_JSONL}`.")
        return 0

    # Statusdatei von heute: fertig oder laeuft (unklarer Upload) -> kein zweiter Versuch.
    rank_pfad = _status_pfad(datum, kanal)
    alt_zustand = stand.read_json(rank_pfad, None)
    if isinstance(alt_zustand, dict) and alt_zustand.get("status") in (
            stand.STATUS_LAEUFT, stand.STATUS_FERTIG):
        grund = ("steht auf laeuft: Ausgang unklar, kein zweiter Versuch"
                 if alt_zustand.get("status") == stand.STATUS_LAEUFT else "ist schon fertig")
        print(f"Ranking fuer {datum} {grund}.")
        _summary(f"## Ranking {datum}\n\nRanking {grund}.")
        return 0

    if not testlauf:
        if not stand.git_pull():
            print("git pull fehlgeschlagen, Ranking laeuft mit dem lokalen Stand weiter.")
        gesperrt = stand.upload_limit_grund(jetzt, kanal)
        if gesperrt:
            print("Upload-Limit aktiv, kein Ranking:", gesperrt)
            _summary(f"## Ranking {datum}\n\nKein Ranking: {gesperrt}.")
            return 0
        jetzt = datetime.now(timezone.utc)
        deadline = min(jetzt + timedelta(minutes=RANKING_WARTE_MAX_MIN), slot_frist(jetzt))
        if jetzt >= deadline:
            print("Zu spaet vor dem 20:03-Slot, heute kein Ranking.")
            _summary(f"## Ranking {datum}\n\nKein Ranking: zu spaet vor dem 20:03-Slot.")
            return 0
        if not warte_auf_veroeffentlichen(deadline):
            print("veroeffentlichen-Laeufe nicht rechtzeitig fertig, heute kein Ranking.")
            _summary(f"## Ranking {datum}\n\nKein Ranking: die Hauptteil-Artefakte waren "
                     "vor der Frist nicht fertig.")
            return 0
        # Nach dem Warten den neuesten Stand holen: neue Uploads und ein moegliches Upload-Limit.
        if not stand.git_pull():
            print("git pull fehlgeschlagen, Ranking laeuft mit dem lokalen Stand weiter.")
        jetzt = datetime.now(timezone.utc)
        gesperrt = stand.upload_limit_grund(jetzt, kanal)
        if gesperrt:
            print("Upload-Limit aktiv, kein Ranking:", gesperrt)
            _summary(f"## Ranking {datum}\n\nKein Ranking: {gesperrt}.")
            return 0
        belegt = heute_belegt(jetzt, kanal)
        if belegt >= daily_publish.MAX_UPLOADS:
            print("Tageskontingent voll, kein Ranking:", belegt, "von", daily_publish.MAX_UPLOADS)
            _summary(f"## Ranking {datum}\n\nKein Ranking: Tageskontingent voll "
                     f"({belegt} von {daily_publish.MAX_UPLOADS} Uploads heute).")
            return 0

    cands = lade_kandidaten(jetzt, verwendet=verwendete_clip_ids(zeilen, kanal), kanal=kanal)
    print(f"Ranking {datum} ({kanal}): {len(cands)} Kandidaten der letzten {RANKING_TAGE} Tage.")
    warnung = quellen_warnung(cands)
    if warnung:
        print("WARNUNG:", warnung)

    dl_dir = tempfile.mkdtemp(prefix="ranking_clips_")

    def kandidat_pruefen(c):
        return video_pruefen(c, dl_dir)

    top = waehle_top5(cands, video_pruefen=kandidat_pruefen)
    if len(top) < RANKING_MIN_CLIPS:
        print(f"Weniger als {RANKING_MIN_CLIPS} brauchbare Kandidaten, heute kein Ranking.")
        _summary(f"## Ranking {datum}\n\nHeute kein Ranking: weniger als {RANKING_MIN_CLIPS} "
                 "Kandidaten mit Video und peak_start in den letzten "
                 f"{RANKING_TAGE} Tagen.")
        return 0

    for c, kurz in zip(top, kurztitel_bestimmen(top)):
        c["kurztitel"] = kurz

    titel_text = ranking_titel_text(top)
    hashtags = ranking_hashtags(top)
    titel_voll = ranking_titel_voll(titel_text, hashtags)
    beschreibung = ranking_beschreibung(top, hashtags)
    api_tags = ranking_api_tags(hashtags)

    datei_teil = f"ranking_{datum}" if kanal == kanaele.standard() else (
        f"ranking_{datum}_{_kanal_sicher(kanal)}")
    ausgabe = os.path.join(AUSGABE_ORDNER, datei_teil + ".mp4")
    print("Baue Ranking-Video:", titel_voll)
    try:
        medien = baue_video(top, ausgabe, arbeitsordner=dl_dir, vorschau=True)
    except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
        print("Ranking-Video fehlgeschlagen:", stand.kurz(e, 300))
        _summary(f"## Ranking {datum}\n\nRanking-Video fehlgeschlagen: {stand.kurz(e, 300)}")
        return 1

    summ = [f"## Ranking {datum}", "", f"- Video: `{ausgabe}` ({medien['dauer']:.1f} s)",
            f"- Titel: {titel_voll}"]
    if warnung:
        summ.append(f"- **Warnung:** {warnung}")
    for c in top:
        summ.append(f"- {c['platz']}. {anzeigename_von(c)}: {c['kurztitel']} ({c['clip_id']}, "
                    f"Score {c['punkte']:.2f})")
    if medien["vorschau"]:
        summ.append("- Vorschaubilder: " + ", ".join(f"`{p}`" for p in medien["vorschau"]))

    if testlauf:
        _summary("\n".join(summ + ["", "Testlauf: nichts hochgeladen, nichts am Stand geaendert."]))
        return 0

    slot = ranking_slot(jetzt)
    top_nach_platz = sorted(top, key=lambda c: int(c["platz"]))
    eintraege = [_clip_eintrag(c) for c in top_nach_platz]
    zustand = {
        "datum": datum,
        "kanal": kanal,
        "status": stand.STATUS_LAEUFT,
        "kind": RANKING_KIND,
        "variante": RANKING_VARIANTE,
        "publish_at": slot,
        "titel": titel_voll,
        "clips": eintraege,
        "workflow_run": os.environ.get("GITHUB_RUN_ID", ""),
    }
    stand.write_json(rank_pfad, zustand)
    if not stand.commit_push([rank_pfad], f"Ranking vormerken: {datum}"):
        print("Stand (Ranking laeuft) konnte nicht gepusht werden, es wird nicht hochgeladen.")
        _summary("\n".join(summ + ["", "Ranking nicht hochgeladen: Stand nicht pushbar."]))
        return 0

    status, video_id, fehler = daily_publish.youtube_upload(
        ausgabe, titel_text, "", publish_at=slot,
        titel_voll=titel_voll, beschreibung_text=beschreibung, tags_liste=api_tags,
        kanal=kanal,
    )
    if status == stand.STATUS_HOCHGELADEN:
        zustand.update({"status": stand.STATUS_FERTIG, "video_id": video_id,
                        "uploaded_at": stand.iso_now()})
        stand.write_json(rank_pfad, zustand)
        zeile = {
            "datum": datum,
            "video_id": video_id,
            "kanal": kanal,
            "kind": RANKING_KIND,
            "variante": RANKING_VARIANTE,
            "publish_at": slot,
            "titel": titel_voll,
            "clip_ids": [e["clip_id"] for e in eintraege],
            "clips": eintraege,
        }
        stand.append_ranking_row(zeile)
        if not stand.commit_push([rank_pfad, RANKING_JSONL],
                                 f"Ranking hochgeladen: {datum} (YouTube {video_id})"):
            print("WARNUNG: Ranking-Status konnte nicht gepusht werden.")
        summ.append(f"- Hochgeladen: https://youtu.be/{video_id} (geplant {slot})")
        # TikTok direkt nach erfolgreichem YouTube-Upload: gleiches Video, gleicher 20:03-Slot,
        # TikTok-Konto des Kanals. Fehler hier aendern den YouTube-Status nie.
        try:
            tr = tiktok_nach_youtube(rank_pfad, zustand, ausgabe, titel_voll, slot, kanal, datum)
            if tr.get("datei_geaendert"):
                if not stand.commit_push(
                        [rank_pfad], f"Ranking TikTok {tr.get('tiktok_status')}: {datum}"):
                    print("WARNUNG: TikTok-Status konnte nicht gepusht werden.")
            tiktok_text = str(tr.get("tiktok_status") or "uebersprungen")
            if tr.get("tiktok_id"):
                tiktok_text += f" ({tr['tiktok_id']})"
            elif tr.get("grund"):
                tiktok_text += f" ({tr['grund']})"
            summ.append(f"- TikTok: {tiktok_text} (geplant {slot})")
        except Exception as e:  # noqa: BLE001 - TikTok darf das Ranking nie stoeren
            print("TikTok fehlgeschlagen (YouTube unberuehrt):", stand.kurz(e, 300))
            summ.append("- TikTok: unklar (Ausnahme)")
        _summary("\n".join(summ))
        return 0
    if status == stand.STATUS_ABGELEHNT:
        print("Ranking-Upload abgelehnt:", fehler)
        if os.path.exists(rank_pfad):
            os.remove(rank_pfad)
        stand.commit_push([rank_pfad], f"Ranking abgelehnt: {datum}")
        _summary("\n".join(summ + ["", f"Ranking-Upload abgelehnt: {stand.kurz(fehler, 300)}"]))
        return 0
    if status in ("quota", "auth", "pause"):
        print("Ranking-Upload nicht moeglich, Gruppe hoert auf:", status, fehler)
        if os.path.exists(rank_pfad):
            os.remove(rank_pfad)
        pfade = [rank_pfad]
        if status == "quota" and str(fehler).lower().startswith("uploadlimitexceeded"):
            pfade.append(stand.upload_limit_setzen(f"Ranking {datum}: {fehler}"))
        stand.commit_push(pfade, f"Ranking gestoppt: {datum}")
        _summary("\n".join(summ + ["", f"Ranking nicht hochgeladen ({status}): "
                                          f"{stand.kurz(fehler, 300)}"]))
        return 0
    print("Ranking-Upload unklar, laeuft bleibt stehen, kein zweiter Versuch:", fehler)
    stand.commit_push([rank_pfad], f"Ranking unklar: {datum}")
    _summary("\n".join(summ + ["", f"Ranking-Upload unklar, laeuft bleibt stehen: "
                                      f"{stand.kurz(fehler, 300)}"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
