"""Woechentliches Longform-Video: die besten Twitch-Clips der letzten 3 Kalenderwochen.

Aufruf: python scripts/longform.py  (TESTLAUF=true: nur auswaehlen, bauen und Vorschaubilder)

Ablauf:
  1. Pool: fertige Uploads der letzten 3 Kalenderwochen (Montag bis Sonntag, bis gestern) mit
     haupt_artefakt und render_run_id. Die neueste Woche zaehlt x1,0, die Woche davor x0,85 und
     die vorletzte x0,7. Clips, die schon in data/longform.jsonl stehen, zaehlen zusaetzlich x0,8
     und duerfen zusammen hoechstens 150 s (2:30) des Videos ausmachen.
  2. Rang: alles zusammen nach ranking.rang_mix (signale.views, chat_factor, Gemini-score),
     multipliziert mit Wochen- und Wiederholungsfaktor.
  3. Auswahl: Ziel 8:00 bis 8:30 inklusive der 2,5-s-Einblendungen, moeglichst nah an 8:00.
     8:30 bis 9:00 nur, wenn sich sonst keine Auswahl im Zielbereich bauen laesst. Unter 8:00
     wird nichts hochgeladen. Aus der neuesten Woche sollen mindestens 4:00 kommen, wenn es
     genug Clips gibt. Fehlt ein Hauptteil-Artefakt, wird der Clip uebersprungen und der
     naechste gewaehlt.
  4. Reihenfolge: bester Clip zuerst, zweitbester zuletzt, dazwischen nach Datum gemischt;
     nie zwei Clips desselben Streamers direkt hintereinander, wenn vermeidbar.
  5. Video 1920x1080 (16:9): vor jedem Clip eine schwarze Einblendung (2,5 s) mit weissem Kasten
     wie im Intro (Montserrat ExtraBold) und einem kurzen Satz von Gemini (ohne Streamername).
     Der Satz wird per edge-tts vorgelesen; klappt die Stimme nicht, bleibt die Einblendung
     stumm und der Lauf geht weiter. Danach der 9:16-Clip mittig in voller Hoehe, Hintergrund
     derselbe Clip gross und unscharf. Ton am Ende loudnorm -14 LUFS.
  6. Titel (Gemini): "Die besten Twitch Clips der Woche" plus 2-3 Streamernamen der staerksten
     Clips und Kalenderwoche; Beschreibung mit Kapiteln (Zeitstempel, Streamername, Original-
     VOD-Link je Clip) und Hashtags; API-Tags wie bei den anderen Clips.
  7. Upload ueber daily_publish.youtube_upload, geplant auf Montag 14:00 Europe/Berlin
     (publishAt, Sommer-/Winterzeit ueber zoneinfo). Kein TikTok. Statusdatei
     data/longform/<datum>.json wie beim Ranking: laeuft/fertig/unklar/fehler; nie doppelt
     hochladen. Ergebnis pro Clip in data/longform.jsonl (woche, clip_id, video_id,
     wiederholung) und eine Zeile in data/uploads.jsonl mit variante "longform".

Umgebungsvariablen: GH_TOKEN (Artefakte), GEMINI_API_KEY (Sätze/Titel, optional), YT_CLIENT_ID,
YT_CLIENT_SECRET, YT_REFRESH_TOKEN, TESTLAUF, PRIVACY (Standard public), MAX_UPLOADS (Standard 10),
LONGFORM_STIMME (edge-tts-Stimme, Standard de-DE-ConradNeural).
"""
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import daily_publish
import kanaele
import ranking
import stand
import titel as titel_regeln

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = os.path.normpath(os.path.join(HERE, "..", "assets", "fonts"))
FONT_FILE = os.path.join(FONTS_DIR, "Montserrat-ExtraBold.ttf")

# ---------- Auswahl ----------
LONGFORM_WOCHEN = 3
LONGFORM_WOCHE_GEWICHTE = (1.0, 0.85, 0.7)  # neueste Woche, Woche davor, vorletzte Woche
LONGFORM_WIEDERHOLUNG_FAKTOR = 0.8
LONGFORM_WIEDERHOLUNG_MAX_S = 150.0        # Wiederholungen zusammen hoechstens ca. 2:30
LONGFORM_AKTUELLE_WOCHE_MIN_S = 240.0      # mindestens 4:00 aus der neuesten Woche
LONGFORM_MIN_S = 480.0                     # 8:00
LONGFORM_ZIEL_MAX_S = 510.0                # 8:30 (Zielbereich)
LONGFORM_HART_MAX_S = 540.0                # 9:00 (nur im Notfall)
LONGFORM_MAX_KANDIDATEN = 60               # hoechstens so viele nach Punkten pruefen
LONGFORM_DP_BEHAELT = 6                    # Zustände je Gesamtlaenge im Auswahl-DP
LONGFORM_KARTE_S = 2.5                     # black card vor jedem Clip
LONGFORM_KARTE_MIN_S = 2.4
LONGFORM_KIND = "longform"
LONGFORM_VARIANTE = "longform"
LONGFORM_TITEL_BASIS = "Die besten Twitch Clips der Woche"
LONGFORM_STIMME = os.environ.get("LONGFORM_STIMME", "de-DE-ConradNeural")
LONGFORM_JSONL = stand.LONGFORM_JSONL
LONGFORM_DIR = stand.LONGFORM_DIR
AUSGABE_ORDNER = "longform_out"

# ---------- Video ----------
W, H = 1920, 1080
FPS = 30
SR = 48000
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"


# ---------- kleine Helfer ----------
def _zahl(wert):
    try:
        x = float(wert)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def clip_id_von(d):
    run_id, clip = d.get("run_id"), d.get("clip")
    if run_id in (None, "") or not clip:
        return ""
    return f"{run_id}/{clip}"


def anzeigename_von(d):
    return str(d.get("anzeigename") or d.get("streamer") or "").strip()


def woche_key(datum):
    """ISO-Woche als \"2026-W51\"."""
    iso = datum.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def wochen_fenster(jetzt=None):
    """(gestern, montage): neueste Woche = Kalenderwoche, in der gestern liegt.

    montage[0] ist der Montag dieser neuesten Woche, montage[1] die Woche davor,
    montage[2] die vorletzte Woche. Der Pool reicht bis gestern (heute zaehlt nicht).
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    heute = jetzt.astimezone(stand.BERLIN).date()
    gestern = heute - timedelta(days=1)
    montag0 = gestern - timedelta(days=gestern.weekday())
    montage = [montag0 - timedelta(days=7 * i) for i in range(LONGFORM_WOCHEN)]
    return gestern, montage


def wochen_index(datum, montage):
    for i, montag in enumerate(montage):
        if montag <= datum <= montag + timedelta(days=6):
            return i
    return None


def _kanal_sicher(kanal):
    return "".join(ch for ch in str(kanal) if ch.isalnum() or ch in ("-", "_")) or "kanal"


def _status_pfad(slot_datum, kanal):
    """Statusdatei: Hauptkanal data/longform/<datum>.json, weitere <datum>_<kanal>.json."""
    if kanal == kanaele.standard():
        return os.path.join(LONGFORM_DIR, f"{slot_datum}.json")
    return os.path.join(LONGFORM_DIR, f"{slot_datum}_{_kanal_sicher(kanal)}.json")


def verwendete_clip_ids(zeilen=None, kanal=None):
    """Clip-IDs, die schon in einem frueheren Longform dieses Kanals (data/longform.jsonl) waren."""
    kanal = kanal or kanaele.standard()
    ids = set()
    for z in (stand.longform_rows() if zeilen is None else zeilen):
        if not isinstance(z, dict):
            continue
        if kanaele.kanal_fuer_eintrag(z) != kanal:
            continue
        for feld in ("clip_id", "clip_ids"):
            wert = z.get(feld)
            if isinstance(wert, str) and wert:
                ids.add(wert)
            elif isinstance(wert, list):
                for x in wert:
                    if x:
                        ids.add(str(x))
        for c in z.get("clips") or []:
            if isinstance(c, dict):
                cid = c.get("clip_id") or clip_id_von(c)
                if cid:
                    ids.add(str(cid))
    return ids


def lade_kandidaten(jetzt=None, uploads=None, longform_zeilen=None, kanal=None):
    """Alle fertigen Uploads der letzten 3 Kalenderwochen (bis gestern) mit Hauptteil-Artefakt.

    kanal waehlt den Kanal (Standard: Hauptkanal). Jeder Kanal hat sein eigenes Longform aus
    seinen eigenen Clips.
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    ziel_kanal = kanal or kanaele.standard()
    gestern, montage = wochen_fenster(jetzt)
    aeltester_montag = montage[-1]
    uploads = stand.upload_files() if uploads is None else uploads
    verwendet = verwendete_clip_ids(longform_zeilen, ziel_kanal)
    out = []
    for d in uploads:
        if not isinstance(d, dict):
            continue
        if d.get("status") != stand.STATUS_FERTIG or not d.get("video_id"):
            continue
        # Jeder Kanal hat sein eigenes Longform: nur Clips dieses Kanals.
        if kanaele.kanal_fuer_eintrag(d) != ziel_kanal:
            continue
        if d.get("kind") in (LONGFORM_KIND, "ranking") or d.get("variante") in (
                LONGFORM_VARIANTE, "ranking-top5"):
            continue
        wann = stand.parse_iso(d.get("uploaded_at"))
        if not wann or wann > jetzt + timedelta(minutes=10):
            continue
        datum = wann.astimezone(stand.BERLIN).date()
        if datum > gestern or datum < aeltester_montag:
            continue
        wi = wochen_index(datum, montage)
        if wi is None:
            continue
        # Ohne gesicherten Hauptteil ist der Clip fuer das Longform nicht da.
        if not d.get("haupt_artefakt") or not d.get("render_run_id"):
            continue
        cid = clip_id_von(d)
        if not cid:
            continue
        laenge = d.get("laenge_nach_schnitt")
        if laenge is None:
            laenge = d.get("laenge")
        clip_dauer = _zahl(laenge)
        if clip_dauer <= 0:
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
            "upload_datum": datum.isoformat(),
            "woche": woche_key(datum),
            "wochen_index": wi,
            "wochen_faktor": LONGFORM_WOCHE_GEWICHTE[wi],
            "wiederholung": cid in verwendet,
            "clip_dauer": round(clip_dauer, 3),
            "karte_dauer": LONGFORM_KARTE_S,
            "dauer": round(clip_dauer + LONGFORM_KARTE_S, 3),
            "hook_text": str(d.get("hook_text") or "").strip(),
            "title": str(d.get("title") or "").strip(),
            "titel_roh": str(d.get("titel_roh") or "").strip(),
            "spiel": str(d.get("spiel") or "").strip(),
            "event": str(d.get("event") or "").strip(),
            "score": _zahl(d.get("score")),
            "views": _zahl(signale.get("views")),
            "chat_factor": _zahl(signale.get("chat_factor")),
            "haupt_artefakt": str(d.get("haupt_artefakt")),
            "render_run_id": str(d.get("render_run_id")),
        })
    return out


def punkte_berechnen(cands):
    """Rang-Mix (ranking.rang_mix) mal Wochenfaktor mal Wiederholungsfaktor (0,8)."""
    bewertet = ranking.rang_mix([c for c in cands if isinstance(c, dict)])
    for c in bewertet:
        basis = _zahl(c.get("punkte"))
        c["rang_mix"] = round(basis, 6)
        c["wochen_faktor"] = LONGFORM_WOCHE_GEWICHTE[c.get("wochen_index", 0)] \
            if c.get("wochen_index") in (0, 1, 2) else 1.0
        faktor = c["wochen_faktor"] * (LONGFORM_WIEDERHOLUNG_FAKTOR if c.get("wiederholung") else 1.0)
        c["punkte"] = round(basis * faktor, 6)
    return bewertet


def _punkte_sortierschluessel(c):
    return (-_zahl(c.get("punkte")), -_zahl(c.get("rang_mix")), -_zahl(c.get("views")),
            -_zahl(c.get("chat_factor")), -_zahl(c.get("score")), str(c.get("clip_id", "")))


def _tenths(sekunden):
    return int(round(float(sekunden) * 10))


def _prune_states(states, k):
    """Zustaende fuer eine Gesamtlaenge: hoechster Score, wenig Wiederholung, viel aktuelle Woche."""
    beste = {}
    for s in states:
        key = (s[2], s[3])
        if key not in beste or s[0] > beste[key][0]:
            beste[key] = s
    liste = sorted(beste.values(), key=lambda s: (-s[0], s[2], -s[3]))
    out = []
    for s in liste:
        if any(o[0] >= s[0] and o[2] <= s[2] and o[3] >= s[3] for o in out):
            continue
        out.append(s)
        if len(out) >= k:
            break
    return out


def _optimiere(pool):
    """Beste Teilmenge nach Laenge/Score/Constraints; gibt (liste, info) zurueck."""
    if not pool:
        return [], {}
    bewertet = punkte_berechnen(pool)
    bewertet.sort(key=_punkte_sortierschluessel)
    cands = bewertet[:LONGFORM_MAX_KANDIDATEN]
    durs = [_tenths(c.get("dauer", _zahl(c.get("clip_dauer")) + LONGFORM_KARTE_S)) for c in cands]
    max_t = _tenths(LONGFORM_HART_MAX_S)
    rep_cap_t = _tenths(LONGFORM_WIEDERHOLUNG_MAX_S)
    min_cur_t = _tenths(LONGFORM_AKTUELLE_WOCHE_MIN_S)
    # Zustand: (score, auswahl_maske, wiederholung_tenths, aktuelle_woche_tenths, gedeckelt)
    states_by_total = {0: [(0.0, 0, 0, 0)]}
    for i, c in enumerate(cands):
        d = durs[i]
        if d <= 0 or d > max_t:
            continue
        ist_wdh = bool(c.get("wiederholung"))
        ist_aktuell = c.get("wochen_index") == 0
        snapshot = list(states_by_total.items())
        additions = {}
        for total, states in snapshot:
            nt = total + d
            if nt > max_t:
                continue
            for score, maske, rep, cur in states:
                nrep = rep + (d if ist_wdh else 0)
                if nrep > rep_cap_t:
                    continue
                ncur = min(min_cur_t, cur + (d if ist_aktuell else 0))
                additions.setdefault(nt, []).append(
                    (score + _zahl(c.get("punkte")), maske | (1 << i), nrep, ncur)
                )
        for nt, neu in additions.items():
            zusammen = states_by_total.get(nt, []) + neu
            states_by_total[nt] = _prune_states(zusammen, LONGFORM_DP_BEHAELT)

    def sammle(lo_t, hi_t, mit_min):
        out = []
        for total_t, states in states_by_total.items():
            if not (lo_t <= total_t <= hi_t):
                continue
            for score, maske, rep, cur in states:
                if mit_min and cur < min_cur_t:
                    continue
                out.append((total_t, score, maske, rep, cur))
        return out

    ziel_lo, ziel_hi = _tenths(LONGFORM_MIN_S), _tenths(LONGFORM_ZIEL_MAX_S)
    notfall_lo, notfall_hi = ziel_hi + 1, _tenths(LONGFORM_HART_MAX_S)
    genug_aktuell = sum(d for i, d in enumerate(durs) if cands[i].get("wochen_index") == 0) \
        >= min_cur_t

    def waehle_aus(liste):
        if not liste:
            return None
        # Innerhalb des Fensters: moeglichst nah an 8:00 (kleinste Laenge), dann hoechster Score.
        return min(liste, key=lambda x: (x[0], -x[1], x[2]))

    gewaehlt = None
    if genug_aktuell:
        gewaehlt = waehle_aus(sammle(ziel_lo, ziel_hi, True))
        if gewaehlt is None:
            gewaehlt = waehle_aus(sammle(notfall_lo, notfall_hi, True))
    if gewaehlt is None:
        gewaehlt = waehle_aus(sammle(ziel_lo, ziel_hi, False))
    if gewaehlt is None:
        gewaehlt = waehle_aus(sammle(notfall_lo, notfall_hi, False))
    if gewaehlt is None:
        return [], {"grund": "keine Auswahl im Bereich 8:00 bis 9:00"}

    total_t, score, maske, rep_t, cur_t = gewaehlt
    auswahl = []
    for i in range(len(cands)):
        if maske & (1 << i):
            kopie = dict(cands[i])
            kopie["plan_dauer"] = round(durs[i] / 10.0, 1)
            auswahl.append(kopie)
    info = {
        "gesamt_s": round(total_t / 10.0, 1),
        "zielbereich": "ziel" if total_t <= ziel_hi else "notfall",
        "wiederholung_s": round(rep_t / 10.0, 1),
        "aktuelle_woche_s": round(cur_t / 10.0, 1),
        "score": round(score, 6),
        "genug_aktuell": genug_aktuell,
    }
    return auswahl, info


def _haupt_dauer(pfad):
    """Tatsaechliche Dauer des Hauptteil-Artefakts in Sekunden; None, wenn nicht messbar.

    Die Laengen in den Upload-Daten stammen aus review.json und sind auf 0,1 s gerundet;
    finalize.py kann beim Pausenkuerzen zusaetzlich Laenge wegnehmen. Fuer die Auswahl zaehlt
    die echte Datei, sonst liegt das fertige Video neben dem Plan (z. B. 7:59 statt 8:00).
    """
    if not pfad or not os.path.exists(pfad):
        return None
    try:
        dauer = probe_duration(pfad)
    except (Exception, subprocess.SubprocessError, OSError, ValueError, KeyError) as e:  # noqa: BLE001
        print("Dauer des Hauptteils nicht messbar:", stand.kurz(e, 200))
        return None
    return dauer if dauer and math.isfinite(dauer) and dauer > 0 else None


def waehle_clips(cands, video_pruefen=None):
    """Auswahl mit Laengenfenster und Constraints; fehlende Artefakte werden uebersprungen.

    video_pruefen(clip) gibt True/False zurueck und darf clip[\"_video_pfad\"] setzen.
    Ist das Artefakt da, wird seine echte Dauer gemessen und die Auswahl damit neu gerechnet.
    """
    pool = [dict(c) for c in (cands or []) if isinstance(c, dict)]
    if not pool:
        return []
    if video_pruefen is None:
        auswahl, _info = _optimiere(pool)
        return auswahl
    gefunden = {}
    fehlend = set()
    echt = {}
    while pool:
        auswahl, info = _optimiere(pool)
        if not auswahl:
            print("Keine passende Auswahl:", info.get("grund", ""))
            return []
        neues_fehlteil = False
        neue_dauer = False
        for c in auswahl:
            cid = c.get("clip_id") or clip_id_von(c)
            if cid in gefunden:
                c["_video_pfad"] = gefunden[cid]
            else:
                ok, pfad = False, None
                try:
                    ok = bool(video_pruefen(c))
                    pfad = c.get("_video_pfad")
                except Exception as e:  # noqa: BLE001
                    print("Artefakt nicht pruefbar:", cid, stand.kurz(e, 200))
                if ok:
                    gefunden[cid] = pfad
                    c["_video_pfad"] = pfad
                else:
                    fehlend.add(cid)
                    neues_fehlteil = True
                    continue
            if cid not in echt:
                dauer = _haupt_dauer(gefunden.get(cid))
                if dauer is not None:
                    echt[cid] = dauer
                    neue_dauer = True
        for c in pool:
            cid = c.get("clip_id") or clip_id_von(c)
            if cid in echt:
                c["clip_dauer"] = round(echt[cid], 3)
                c["dauer"] = round(echt[cid] + LONGFORM_KARTE_S, 3)
        if neues_fehlteil:
            pool = [c for c in pool if (c.get("clip_id") or clip_id_von(c)) not in fehlend]
            continue
        if neue_dauer:
            # Mit den echten Dauern weitersuchen, bis die Auswahl zur Laenge passt.
            continue
        return auswahl
    return []


# ---------- Reihenfolge ----------
def _streamer_key(c):
    return str(c.get("streamer") or c.get("anzeigename") or "").strip().lower()


def _gleicher_streamer(a, b):
    ka, kb = _streamer_key(a), _streamer_key(b)
    return bool(ka) and ka == kb


def ordne_clips(auswahl):
    """Bester Clip zuerst, zweitbester zuletzt, dazwischen nach Datum gemischt.

    Nie zwei Clips desselben Streamers direkt hintereinander, wenn vermeidbar.
    """
    clips = sorted((dict(c) for c in auswahl), key=_punkte_sortierschluessel)
    if len(clips) <= 2:
        return clips
    best, zweit = clips[0], clips[1]
    mitte = clips[2:]
    nach_datum = sorted(mitte, key=lambda c: (str(c.get("uploaded_at") or ""),
                                              str(c.get("clip_id") or "")))
    gemischt = []
    links, rechts = 0, len(nach_datum) - 1
    while links <= rechts:
        gemischt.append(nach_datum[rechts])
        rechts -= 1
        if links <= rechts:
            gemischt.append(nach_datum[links])
            links += 1

    rest = list(gemischt)
    reihe = [best]
    while rest:
        wahl = None
        for i, c in enumerate(rest):
            if _gleicher_streamer(reihe[-1], c):
                continue
            danach = rest[:i] + rest[i + 1:]
            if not danach and _gleicher_streamer(c, zweit):
                continue
            # Der letzte Clip im Mittelfeld darf nicht denselben Streamer haben wie der
            # feste letzte Clip (zweitbester).
            if len(danach) == 1 and _gleicher_streamer(danach[0], zweit):
                continue
            wahl = i
            break
        if wahl is None:
            wahl = 0
        reihe.append(rest.pop(wahl))
    reihe.append(zweit)

    # Nachbesserung: verbotene Nachbarn durch Tausch im Mittelfeld aufloesen (erster und
    # letzter Clip bleiben fest).
    for _ in range(len(reihe) * 2):
        if all(not _gleicher_streamer(reihe[k - 1], reihe[k]) for k in range(1, len(reihe))):
            break
        gefunden = False
        for a in range(1, len(reihe) - 1):
            for b in range(a + 1, len(reihe) - 1):
                versuch = list(reihe)
                versuch[a], versuch[b] = versuch[b], versuch[a]
                if all(not _gleicher_streamer(versuch[k - 1], versuch[k])
                       for k in range(1, len(versuch))):
                    reihe = versuch
                    gefunden = True
                    break
            if gefunden:
                break
        if not gefunden:
            break
    return reihe


# ---------- Texte ----------
def _ohne_namen(text, clip):
    """Streamername und Anzeigename aus einem Satz entfernen."""
    text = str(text or "")
    for name in (clip.get("anzeigename"), clip.get("streamer")):
        name = str(name or "").strip()
        if name:
            text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\\s+", " ", text).strip(" :,;-\"'„“”")
    return " ".join(text.split())


def satz_lokal(clip):
    """Kurzer Satz ohne Streamernamen als Rueckfall, wenn Gemini nicht geht."""
    roh = clip.get("hook_text") or clip.get("titel_roh") or clip.get("title") or ""
    roh = titel_regeln.ohne_hashtags(str(roh))
    satz = _ohne_namen(roh, clip)
    if not satz:
        satz = "Jetzt wird es spannend"
    satz = satz.strip()
    if satz[-1] not in ".!?":
        satz += "."
    return satz


def _bereinige_satz(satz, clip):
    text = titel_regeln.ohne_hashtags(str(satz or ""))
    text = " ".join(text.split()).strip("\"'„“”")
    text = _ohne_namen(text, clip)
    text = " ".join(text.split()).strip("\"'„“”")
    if not text:
        return ""
    if text[-1] not in ".!?":
        text += "."
    return text


def _frage_gemini_saetze(prompt):
    from gemini import ask

    schema = {
        "type": "OBJECT",
        "properties": {"saetze": {"type": "ARRAY", "items": {"type": "STRING"}}},
        "required": ["saetze"],
    }
    return ask([{"text": prompt}], schema, temperature=0.3, attempts=2)


def saetze_bestimmen(clips, ask_fn=None):
    """Kurze Saetze je Clip (ohne Streamernamen), ein Gemini-Aufruf, sonst lokaler Rueckfall."""
    lokal = [satz_lokal(c) for c in clips]
    if ask_fn is None and os.environ.get("GEMINI_API_KEY", "").strip():
        ask_fn = _frage_gemini_saetze
    gemini_saetze = [""] * len(clips)
    if ask_fn is not None and clips:
        zeilen = "\n".join(
            f"{i + 1}. hook_text: {_ohne_namen(c.get('hook_text') or '', c)} | "
            f"Titel: {_ohne_namen(c.get('titel_roh') or c.get('title') or '', c)}"
            for i, c in enumerate(clips)
        )
        prompt = (
            "Fuer ein YouTube-Video \"Die besten Twitch Clips der Woche\" braucht jeder Clip eine "
            "schwarze Einblendung mit einem kurzen Satz, der vorgelesen wird.\n"
            "Regeln: deutsch, hoechstens 8 Woerter, ein ganzer Satz, keine Anfuehrungszeichen, "
            "keine Hashtags, NENNE KEINEN STREAMERNAMEN und keinen Kanalnamen. Beschreibe nur, "
            "was gleich im Clip passiert, passend zu hook_text/Titel.\n"
            + titel_regeln.UMLAUTE_HINWEIS + "\n"
            "Gib ein JSON-Objekt mit dem Feld \"saetze\" zurueck: eine Liste mit genau "
            f"{len(clips)} Texten in derselben Reihenfolge wie unten.\n\n" + zeilen
        )
        try:
            antwort = ask_fn(prompt)
            liste = None
            if isinstance(antwort, dict):
                liste = (antwort.get("saetze") or antwort.get("satz")
                         or antwort.get("texte") or antwort.get("sentences"))
            if isinstance(liste, list):
                for i in range(min(len(clips), len(liste))):
                    bereinigt = _bereinige_satz(liste[i], clips[i])
                    if bereinigt:
                        gemini_saetze[i] = bereinigt
        except (Exception, SystemExit) as e:  # noqa: BLE001
            print("Saetze von Gemini fehlgeschlagen, nehme lokalen Text:", stand.kurz(e, 200))
    ergebnis = []
    for i in range(len(clips)):
        ergebnis.append(gemini_saetze[i] or _bereinige_satz(lokal[i], clips[i]) or lokal[i])
    return ergebnis


def _staerkste_namen(clips, anzahl=3):
    namen = []
    for c in sorted(clips, key=_punkte_sortierschluessel):
        name = anzeigename_von(c)
        if name and name.lower() not in {n.lower() for n in namen}:
            namen.append(name)
        if len(namen) >= anzahl:
            break
    return namen


def longform_titel_lokal(clips, kw):
    namen = _staerkste_namen(clips, 3)
    if namen:
        text = f"{LONGFORM_TITEL_BASIS}: {', '.join(namen)} (KW {kw})"
    else:
        text = f"{LONGFORM_TITEL_BASIS} (KW {kw})"
    return titel_regeln.kuerzen(text, titel_regeln.TITEL_GESAMT_MAX).strip()


def _frage_gemini_titel(prompt):
    from gemini import ask

    schema = {
        "type": "OBJECT",
        "properties": {"titel": {"type": "STRING"}},
        "required": ["titel"],
    }
    return ask([{"text": prompt}], schema, temperature=0.3, attempts=2)


def longform_titel(clips, kw, ask_fn=None):
    """Titel: \"Die besten Twitch Clips der Woche\" + 2-3 Streamernamen + Kalenderwoche."""
    lokal = longform_titel_lokal(clips, kw)
    namen = _staerkste_namen(clips, 3)
    if ask_fn is None and os.environ.get("GEMINI_API_KEY", "").strip():
        ask_fn = _frage_gemini_titel
    if ask_fn is not None:
        stark = []
        for c in sorted(clips, key=lambda x: _punkte_sortierschluessel(x)):
            if anzeigename_von(c) and anzeigename_von(c) not in stark:
                stark.append(anzeigename_von(c))
            if len(stark) >= 3:
                break
        prompt = (
            "Baue den YouTube-Titel fuer ein woechentliches Longform-Video mit den besten "
            "Twitch-Clips der Woche.\n"
            f"Der Titel muss genau mit \"{LONGFORM_TITEL_BASIS}\" beginnen, danach 2 bis 3 "
            f"Streamernamen der staerksten Clips nennen ({', '.join(namen) or 'keine'}) und die "
            f"Kalenderwoche \"KW {kw}\" enthalten. Hoechstens 100 Zeichen, keine Hashtags, keine "
            "Anfuehrungszeichen.\n" + titel_regeln.UMLAUTE_HINWEIS + "\n"
            "Gib ein JSON-Objekt mit dem Feld \"titel\" zurueck.\n\n"
            "Staerkste Clips: " + "; ".join(
                f"{anzeigename_von(c)}: {c.get('hook_text') or c.get('title') or ''}"
                for c in sorted(clips, key=_punkte_sortierschluessel)[:5]
            )
        )
        try:
            antwort = ask_fn(prompt)
            roh = antwort.get("titel") if isinstance(antwort, dict) else antwort
            kandidat = " ".join(str(roh or "").split()).strip("\"'„“”")
            gueltig = (
                kandidat
                and len(kandidat) <= titel_regeln.TITEL_GESAMT_MAX
                and LONGFORM_TITEL_BASIS.lower() in kandidat.lower()
                and (f"KW {kw}" in kandidat or f"Kalenderwoche {kw}" in kandidat)
                and all(n.lower() in kandidat.lower() for n in namen[:2])
            )
            if gueltig:
                return kandidat
            print("Gemini-Titel passt nicht zu den Regeln, nehme lokalen Titel.")
        except (Exception, SystemExit) as e:  # noqa: BLE001
            print("Titel von Gemini fehlgeschlagen, nehme lokalen Titel:", stand.kurz(e, 200))
    return lokal


def longform_hashtags(clips):
    """Hashtags wie bei den anderen Clips (Streamernamen, gemeinsames Spiel/Event)."""
    return ranking.ranking_hashtags(clips)


def longform_titel_voll(titel_text, hashtags):
    return ranking.ranking_titel_voll(titel_text, hashtags)


def longform_api_tags(hashtags):
    return ranking.ranking_api_tags(hashtags)


def _mmss(sekunden):
    s = max(0, int(round(float(sekunden))))
    return f"{s // 60}:{s % 60:02d}"


def longform_beschreibung(clips, hashtags, startzeiten=None):
    """Kapitel je Clip mit Zeitstempel, Streamername und Original-VOD-Link, danach Hashtags."""
    startzeiten = startzeiten or {}
    zeilen = []
    for c in clips:
        start = startzeiten.get(c.get("clip_id"), 0.0)
        name = anzeigename_von(c)
        satz = c.get("satz") or satz_lokal(c)
        zeile = f"{_mmss(start)} {name}: {satz}".strip()
        url = str(c.get("vod_url") or "").strip()
        if url:
            marke = daily_publish.zeitmarke(c.get("start_abs"))
            zeile += f" – Ganzer Stream: {url}" + (f"?t={marke}" if marke else "")
        zeilen.append(zeile)
    bloecke = ["\n".join(zeilen)]
    if hashtags:
        bloecke.append(" ".join(hashtags))
    return "\n\n".join(bloecke)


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


def _text_umbrechen(text, font, max_breite, max_zeilen=2):
    woerter = text.split()
    zeilen, cur = [], ""
    for wort in woerter:
        versuch = f"{cur} {wort}".strip()
        if cur and font.getlength(versuch) > max_breite:
            zeilen.append(cur)
            cur = wort
        else:
            cur = versuch
    if cur:
        zeilen.append(cur)
    if len(zeilen) > max_zeilen:
        beste = None
        for k in range(1, len(woerter)):
            links, rechts = " ".join(woerter[:k]), " ".join(woerter[k:])
            laenge = max(font.getlength(links), font.getlength(rechts))
            if beste is None or laenge < beste[0]:
                beste = (laenge, [links, rechts])
        zeilen = beste[1] if beste else zeilen[:max_zeilen]
    return zeilen


def karte_png(satz, ziel):
    """Schwarze 16:9-Flaeche mit weissem Kasten (wie im Intro) und dem Satz."""
    from PIL import Image, ImageDraw, ImageFont  # noqa: E402 - erst hier, damit Import ohne Pillow geht

    text = " ".join(str(satz or "").split()).upper()
    if not text:
        raise SystemExit("kein Text fuer den Kasten")
    groesse = int(os.environ.get("INTRO_FONT_SIZE", "66"))
    text_breite = int(os.environ.get("INTRO_BOX_BREITE", "900"))
    rand, radius = 26, 26
    while groesse >= 28:
        font = ImageFont.truetype(FONT_FILE, groesse)
        zeilen = _text_umbrechen(text, font, text_breite - 2 * rand)
        if len(zeilen) <= 2 and max(font.getlength(z) for z in zeilen) <= text_breite - 2 * rand:
            break
        groesse -= 4
    if not zeilen:
        raise SystemExit("Text nicht unterzubringen")

    masse = [font.getbbox(z) for z in zeilen]
    hoehen = [b[3] - b[1] for b in masse]
    abstand = int(groesse * 0.16)
    text_w = int(max(round(font.getlength(z)) for z in zeilen))
    text_h = sum(hoehen) + abstand * (len(zeilen) - 1)
    breite, hoehe = text_w + 2 * rand, text_h + 2 * rand

    box = Image.new("RGBA", (breite, hoehe), (0, 0, 0, 0))
    d = ImageDraw.Draw(box)
    d.rounded_rectangle([0, 0, breite - 1, hoehe - 1], radius=radius, fill=(255, 255, 255, 255))
    y = rand
    for z, b, h in zip(zeilen, masse, hoehen):
        x = (breite - round(font.getlength(z))) / 2
        d.text((x, y - b[1]), z, font=font, fill=(0, 0, 0, 255))
        y += h + abstand

    bild = Image.new("RGB", (W, H), (0, 0, 0))
    bild.paste(box, ((W - breite) // 2, (H - hoehe) // 2), box)
    bild.save(ziel)
    return ziel


def sprachdatei_erzeugen(text, ziel, stimme=None):
    """Sprachausgabe per edge-tts (kostenlos, kein Key). Gibt Pfad zurueck oder None.

    Jeder Fehler (Paket fehlt, kein Netz, Stimme kaputt) fuehrt zu None: die Einblendung
    laeuft dann ohne Ton weiter.
    """
    text = " ".join(str(text or "").split())
    if not text:
        return None
    stimme = stimme or LONGFORM_STIMME
    code = (
        "import asyncio, sys\n"
        "import edge_tts\n"
        "async def main():\n"
        "    c = edge_tts.Communicate(sys.argv[1], sys.argv[2])\n"
        "    await c.save(sys.argv[3])\n"
        "asyncio.run(main())\n"
    )
    try:
        r = subprocess.run([sys.executable, "-c", code, text, stimme, ziel],
                           capture_output=True, text=True, timeout=90)
    except (Exception, subprocess.SubprocessError, OSError) as e:  # noqa: BLE001
        print("Stimme fehlgeschlagen, Einblendung ohne Ton:", stand.kurz(e, 200))
        return None
    if r.returncode != 0 or not os.path.exists(ziel) or os.path.getsize(ziel) <= 0:
        print("Stimme fehlgeschlagen, Einblendung ohne Ton:",
              stand.kurz(r.stderr or r.stdout, 200))
        return None
    return ziel


def _karte_bauen(card_png, dauer, ziel, voice=None):
    cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(FPS), "-i", card_png]
    if voice and os.path.exists(voice):
        cmd += ["-i", voice]
        filter_complex = (
            f"[0:v]fps={FPS},scale={W}:{H},setsar=1,format=yuv420p[v];"
            f"[1:a]aresample={SR},aformat=sample_fmts=fltp:sample_rates={SR}:"
            f"channel_layouts=stereo,apad,atrim=0:{dauer:.3f}[a]"
        )
        cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=stereo"]
        filter_complex = (
            f"[0:v]fps={FPS},scale={W}:{H},setsar=1,format=yuv420p[v];"
            f"[1:a]aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo[a]"
        )
        cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-map", "[a]"]
    cmd += ["-t", f"{dauer:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", str(SR), "-ac", "2",
            "-movflags", "+faststart", ziel]
    subprocess.run(cmd, check=True)


def _clip_segment(quelle, ziel):
    """9:16-Clip mittig in voller Hoehe (1920x1080), Hintergrund derselbe Clip gross und unscharf."""
    audio = hat_audio(quelle)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", quelle]
    if not audio:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=stereo"]
    filter_complex = (
        f"[0:v]split=2[fg][bg];"
        f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        "gblur=sigma=20[bgblur];"
        f"[fg]scale=-2:{H}[fgscaled];"
        f"[bgblur][fgscaled]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},format=yuv420p[v]"
    )
    cmd += ["-filter_complex", filter_complex, "-map", "[v]"]
    if audio:
        cmd += ["-map", "0:a:0"]
    else:
        cmd += ["-map", "1:a:0", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-ar", str(SR), "-ac", "2",
            "-movflags", "+faststart", ziel]
    subprocess.run(cmd, check=True)


def baue_video(clips, ausgabe, arbeitsordner=None, vorschau=True, tts_fn=None,
               vorschau_praefix=None):
    """Baut das Longform-Video (Reihenfolge = clips). Erzeugt Vorschaubilder (PNG).

    Jeder Clip braucht 'satz' (Text auf der Einblendung/Stimme) und 'haupt_datei' oder
    '_video_pfad'. tts_fn(text, ziel) kann die Sprachausgabe ersetzen (Tests); Rueckgabe None
    bedeutet stumme Einblendung.
    """
    if not clips:
        raise ValueError("keine Clips fuer das Longform-Video")
    tmp = arbeitsordner or tempfile.mkdtemp(prefix="longform_")
    os.makedirs(tmp, exist_ok=True)
    tts = tts_fn if tts_fn is not None else sprachdatei_erzeugen

    segmente = []
    startzeiten, startliste, karten = {}, [], []
    t = 0.0
    for i, c in enumerate(clips):
        quelle = c.get("haupt_datei") or c.get("_video_pfad")
        if not quelle or not os.path.exists(quelle):
            raise RuntimeError(f"Clip {c.get('clip_id', i + 1)}: Hauptteil-Datei fehlt")
        satz = c.get("satz") or satz_lokal(c)
        card_png = os.path.join(tmp, f"karte_{i}.png")
        karte_png(satz, card_png)
        voice = None
        try:
            voice = tts(satz, os.path.join(tmp, f"stimme_{i}.mp3"))
        except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
            print(f"Stimme fuer Clip {c.get('clip_id')} fehlgeschlagen, ohne Ton:", stand.kurz(e, 200))
            voice = None
        if voice and not os.path.exists(voice):
            voice = None
        karte_mp4 = os.path.join(tmp, f"karte_{i}.mp4")
        _karte_bauen(card_png, LONGFORM_KARTE_S, karte_mp4, voice)
        clip_mp4 = os.path.join(tmp, f"clip_{i}.mp4")
        _clip_segment(quelle, clip_mp4)
        karten.append(karte_mp4)
        segmente += [karte_mp4, clip_mp4]
        cid = c.get("clip_id") or f"clip{i}"
        startzeiten[cid] = round(t, 3)
        startliste.append({"clip_id": cid, "start": round(t, 3),
                           "clip_start": round(t + LONGFORM_KARTE_S, 3)})
        t += probe_duration(karte_mp4) + probe_duration(clip_mp4)

    liste = os.path.join(tmp, "konkat.txt")
    with open(liste, "w", encoding="utf-8") as f:
        for pfad in segmente:
            f.write(f"file '{pfad.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n")
    os.makedirs(os.path.dirname(ausgabe) or ".", exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", liste,
         "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
         "-af", f"{LOUDNORM},aresample={SR}", "-c:a", "aac", "-b:a", "160k", "-ar", str(SR),
         "-ac", "2", "-movflags", "+faststart", ausgabe],
        check=True,
    )
    gesamt = round(probe_duration(ausgabe), 3)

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
    return {"dauer": gesamt, "startzeiten": startzeiten, "startliste": startliste,
            "vorschau": vorschau_pfade, "segmente": segmente, "karten": karten}


# ---------- Slot ----------
def longform_slot(jetzt=None):
    """(iso_utc, slot_berlin): naechster Montag 14:00 Europe/Berlin (mindestens 10 min voraus)."""
    jetzt = jetzt or datetime.now(timezone.utc)
    tag = jetzt.astimezone(stand.BERLIN).date()
    tage = (daily_publish.LONGFORM_WOCHENTAG - tag.weekday()) % 7
    montag = tag + timedelta(days=tage)
    zeit = datetime(montag.year, montag.month, montag.day, daily_publish.LONGFORM_SLOT_STUNDE,
                    daily_publish.LONGFORM_SLOT_MINUTE, tzinfo=stand.BERLIN)
    if zeit - jetzt < timedelta(minutes=daily_publish.PUBLISH_VORLAUF_MIN):
        montag = montag + timedelta(days=7)
        zeit = datetime(montag.year, montag.month, montag.day, daily_publish.LONGFORM_SLOT_STUNDE,
                        daily_publish.LONGFORM_SLOT_MINUTE, tzinfo=stand.BERLIN)
    return stand.iso_utc(zeit), zeit.astimezone(stand.BERLIN)


# ---------- Ablauf ----------
def _clip_eintrag(c, start=None):
    eintrag = {
        "woche": c.get("woche") or "",
        "clip_id": c.get("clip_id") or "",
        "video_id": c.get("video_id") or "",
        "wiederholung": bool(c.get("wiederholung")),
        "run_id": c.get("run_id") or "",
        "clip": c.get("clip") or "",
        "streamer": c.get("streamer") or "",
        "anzeigename": anzeigename_von(c),
        "satz": c.get("satz") or "",
        "clip_dauer": round(_zahl(c.get("clip_dauer")), 2),
        "punkte": round(_zahl(c.get("punkte")), 4),
    }
    if start is not None:
        eintrag["start"] = round(float(start), 2)
    return eintrag


def _upload_zeile(video_id, titel_voll, titel_text, slot, total_s, woche_name, kanal=None):
    row = {name: None for name in stand.ROW_FIELDS}
    row.update({
        "uploaded_at": stand.iso_now(),
        "video_id": video_id,
        "kanal": kanal or kanaele.standard(),
        "streamer": "Longform",
        "vod_url": "",
        "title": titel_voll,
        "kind": LONGFORM_KIND,
        "laenge": round(_zahl(total_s), 1),
        "start_abs": None,
        "end_abs": None,
        "untertitel": False,
        "privacy": os.environ.get("PRIVACY", "public"),
        "score": None,
        "einzelnoten": None,
        "signale": None,
        "publish_at": slot,
        "variante": LONGFORM_VARIANTE,
        "spiel": None,
        "intro_angefordert": None,
        "intro_gebaut": None,
        "intro_modus": None,
        "intro_fehler": None,
        "peak_start": None,
        "intro_start": None,
        "vorlauf_s": None,
        "nachlauf_s": None,
        "hook_text": None,
        "titel_roh": titel_text,
        "anzeigename": None,
        "event": None,
        "situations_tag": None,
        "transkript_anfang": None,
        "schnitte": [],
        "laenge_vor_schnitt": None,
        "laenge_nach_schnitt": None,
    })
    return row


def _summary(text):
    stand.summary(text)
    print(text)


def main():
    testlauf = stand.testlauf()
    kanal = os.environ.get("KANAL", "").strip() or kanaele.standard()
    if kanal not in kanaele.kanaele():
        print(f"Unbekannter Kanal {kanal!r}. Erlaubt: {', '.join(kanaele.kanaele())}")
        return 2
    jetzt = datetime.now(timezone.utc)
    heute = jetzt.astimezone(stand.BERLIN).date()
    heute_montag = (heute - timedelta(days=heute.weekday())).isoformat()
    heute_woche = woche_key(heute)
    slot_iso, slot_berlin = longform_slot(jetzt)
    slot_datum = slot_berlin.date().isoformat()
    slot_kw = slot_berlin.date().isocalendar()[1]
    slot_woche = woche_key(slot_berlin.date())
    status_pfad = _status_pfad(slot_datum, kanal)
    pause = stand.pause_grund(slot_datum)
    if pause:
        print("Upload-Pause, kein Longform:", pause)
        _summary(f"## Longform {slot_datum}\n\nKein Longform: {pause}.")
        return 0

    if not testlauf:
        # Ein spaet gestarteter Backup-Lauf an einem Montag wuerde auf den naechsten Montag
        # ausweichen; deshalb zaehlt auch der Stand des Montags dieser Woche.
        status_pfade = [status_pfad]
        if heute_montag != slot_datum:
            status_pfade.append(_status_pfad(heute_montag, kanal))
        for pfad in status_pfade:
            alt = stand.read_json(pfad, None)
            if isinstance(alt, dict) and alt.get("status") in (
                    stand.STATUS_LAEUFT, stand.STATUS_FERTIG, "unklar", "fehler"):
                grund = alt.get("status")
                datum_alt = alt.get("datum") or slot_datum
                print(f"Longform fuer {datum_alt} steht auf {grund}, kein zweiter Versuch.")
                _summary(f"## Longform {datum_alt}\n\nLongform steht schon auf `{grund}` "
                         f"({'Ausgang unklar, kein zweiter Versuch' if grund == 'unklar' else grund}).")
                return 0
        erledigte_wochen = {w for w in (slot_woche, heute_woche) if w}
        if any(str(z.get("longform_woche") or "") in erledigte_wochen
               and z.get("longform_video_id")
               and kanaele.kanal_fuer_eintrag(z) == kanal
               for z in stand.longform_rows()):
            print(f"Longform fuer {slot_woche} ist schon in {LONGFORM_JSONL}.")
            _summary(f"## Longform {slot_datum}\n\nFuer diese Woche steht schon ein Longform "
                     f"in `{LONGFORM_JSONL}`.")
            return 0
        if not stand.git_pull():
            print("git pull fehlgeschlagen, Longform laeuft mit dem lokalen Stand weiter.")
        gesperrt = stand.upload_limit_grund(jetzt, kanal)
        if gesperrt:
            print("Upload-Limit aktiv, kein Longform:", gesperrt)
            _summary(f"## Longform {slot_datum}\n\nKein Longform: {gesperrt}.")
            return 0

    zeilen = stand.longform_rows()
    cands = lade_kandidaten(jetzt, longform_zeilen=zeilen, kanal=kanal)
    verteilung = {}
    for c in cands:
        verteilung[c["woche"]] = verteilung.get(c["woche"], 0) + 1
    print(f"Longform {slot_datum} (KW {slot_kw}): {len(cands)} Kandidaten "
          f"({', '.join(f'{w}: {n}' for w, n in sorted(verteilung.items())) or 'keine'}).")
    if not cands:
        _summary(f"## Longform {slot_datum} (KW {slot_kw})\n\nKein Longform: keine fertigen "
                 "Uploads der letzten 3 Kalenderwochen mit Hauptteil-Artefakt.")
        return 0

    dl_dir = tempfile.mkdtemp(prefix="longform_clips_")

    def video_pruefen(c):
        pfad = ranking.hole_video(c, dl_dir)
        if not pfad:
            return False
        c["_video_pfad"] = pfad
        return True

    auswahl = waehle_clips(cands, video_pruefen=video_pruefen)
    if not auswahl:
        _summary(f"## Longform {slot_datum} (KW {slot_kw})\n\nKein Longform: keine Auswahl im "
                 f"Bereich 8:00 bis {_mmss(LONGFORM_HART_MAX_S)} (unter 8:00 wird nicht "
                 "hochgeladen).")
        return 0

    auswahl.sort(key=_punkte_sortierschluessel)
    for platz, c in enumerate(auswahl, 1):
        c["platz"] = platz
    saetze = saetze_bestimmen(auswahl)
    for c, satz in zip(auswahl, saetze):
        c["satz"] = satz
    angeordnet = ordne_clips(auswahl)

    titel_text = longform_titel(auswahl, slot_kw)
    hashtags = longform_hashtags(auswahl)
    titel_voll = longform_titel_voll(titel_text, hashtags)
    api_tags = longform_api_tags(hashtags)

    datei_teil = f"longform_{slot_datum}" if kanal == kanaele.standard() else (
        f"longform_{slot_datum}_{_kanal_sicher(kanal)}")
    ausgabe = os.path.join(AUSGABE_ORDNER, datei_teil + ".mp4")
    print("Baue Longform-Video:", titel_voll)
    try:
        medien = baue_video(angeordnet, ausgabe, arbeitsordner=dl_dir, vorschau=True)
    except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
        print("Longform-Video fehlgeschlagen:", stand.kurz(e, 300))
        _summary(f"## Longform {slot_datum} (KW {slot_kw})\n\nLongform-Video fehlgeschlagen: "
                 f"{stand.kurz(e, 300)}")
        return 1
    total = float(medien.get("dauer") or 0.0)
    if total < LONGFORM_MIN_S or total > LONGFORM_HART_MAX_S:
        _summary(f"## Longform {slot_datum} (KW {slot_kw})\n\nKein Upload: Gesamtlaenge "
                 f"{_mmss(total)} ({total:.1f} s) liegt ausserhalb von 8:00 bis 9:00.")
        return 0

    beschreibung = longform_beschreibung(angeordnet, hashtags, medien.get("startzeiten") or {})
    eintraege = [_clip_eintrag(c, (medien.get("startzeiten") or {}).get(c.get("clip_id")))
                 for c in angeordnet]
    summ = [
        f"## Longform {slot_datum} (KW {slot_kw})",
        "",
        f"- Titel: {titel_voll}",
        f"- Gesamtlaenge: {_mmss(total)} ({total:.1f} s), {len(angeordnet)} Clips",
        f"- Woche (Longform): {slot_woche}, Slot: Montag 14:00 Berlin ({slot_iso})",
    ]
    for pos, c in enumerate(angeordnet, 1):
        summ.append(
            f"- {pos}. {anzeigename_von(c)}: {c.get('satz')} "
            f"(Woche {c.get('woche')}, {c.get('clip_dauer'):.1f} s, "
            f"Wiederholung {'ja' if c.get('wiederholung') else 'nein'})"
        )
    if medien.get("vorschau"):
        summ.append("- Vorschaubilder: " + ", ".join(f"`{p}`" for p in medien["vorschau"]))

    if testlauf:
        _summary("\n".join(summ + ["", "Testlauf: nichts hochgeladen, nichts am Stand geaendert."]))
        return 0

    slot_wert = stand.parse_iso(slot_iso)
    if slot_wert and slot_wert - datetime.now(timezone.utc) < timedelta(
            minutes=daily_publish.PUBLISH_VORLAUF_MIN):
        _summary("\n".join(summ + ["", "Kein Upload: der 14-Uhr-Slot ist zu knapp."]))
        return 0

    zustand = {
        "datum": slot_datum,
        "kanal": kanal,
        "woche": slot_woche,
        "kw": slot_kw,
        "status": stand.STATUS_LAEUFT,
        "kind": LONGFORM_KIND,
        "variante": LONGFORM_VARIANTE,
        "publish_at": slot_iso,
        "titel": titel_voll,
        "clips": eintraege,
        "workflow_run": os.environ.get("GITHUB_RUN_ID", ""),
    }
    stand.write_json(status_pfad, zustand)
    if not stand.commit_push([status_pfad], f"Longform vormerken: {slot_datum}"):
        print("Stand (Longform laeuft) konnte nicht gepusht werden, es wird nicht hochgeladen.")
        _summary("\n".join(summ + ["", "Longform nicht hochgeladen: Stand nicht pushbar."]))
        return 0

    status, video_id, fehler = daily_publish.youtube_upload(
        ausgabe, titel_text, "", publish_at=slot_iso,
        titel_voll=titel_voll, beschreibung_text=beschreibung, tags_liste=api_tags,
        kanal=kanal,
    )
    if status == stand.STATUS_HOCHGELADEN:
        zustand.update({"status": stand.STATUS_FERTIG, "video_id": video_id,
                        "uploaded_at": stand.iso_now()})
        stand.write_json(status_pfad, zustand)
        longform_zeilen = []
        for e in eintraege:
            longform_zeilen.append({
                "datum": slot_datum,
                "kanal": kanal,
                "woche": e["woche"],
                "clip_id": e["clip_id"],
                "video_id": e["video_id"],
                "wiederholung": bool(e["wiederholung"]),
                "longform_video_id": video_id,
                "longform_woche": slot_woche,
                "kw": slot_kw,
                "streamer": e["streamer"],
                "anzeigename": e["anzeigename"],
                "laenge": e["clip_dauer"],
                "start": e.get("start"),
            })
        stand.append_longform_rows(longform_zeilen)
        upload_row = _upload_zeile(video_id, titel_voll, titel_text, slot_iso, total, slot_woche,
                                   kanal=kanal)
        stand.append_upload_row(upload_row)
        if not stand.commit_push([status_pfad, LONGFORM_JSONL, stand.UPLOADS_JSONL],
                                 f"Longform hochgeladen: {slot_datum} (KW {slot_kw}, YouTube {video_id})"):
            print("WARNUNG: Longform-Status konnte nicht gepusht werden.")
        summ.append(f"- Hochgeladen: https://youtu.be/{video_id} (geplant {slot_iso})")
        _summary("\n".join(summ))
        return 0
    if status == stand.STATUS_ABGELEHNT:
        print("Longform-Upload abgelehnt:", fehler)
        zustand.update({"status": "fehler", "grund": stand.kurz(fehler, 300)})
        stand.write_json(status_pfad, zustand)
        stand.commit_push([status_pfad], f"Longform abgelehnt: {slot_datum}")
        _summary("\n".join(summ + ["", f"Longform-Upload abgelehnt: {stand.kurz(fehler, 300)}"]))
        return 0
    if status in ("quota", "auth", "pause"):
        print("Longform-Upload nicht moeglich:", status, fehler)
        zustand.update({"status": "fehler", "grund": stand.kurz(fehler, 300)})
        stand.write_json(status_pfad, zustand)
        pfade = [status_pfad]
        if status == "quota" and str(fehler).lower().startswith("uploadlimitexceeded"):
            pfade.append(stand.upload_limit_setzen(f"Longform {slot_datum}: {fehler}"))
        stand.commit_push(pfade, f"Longform gestoppt: {slot_datum}")
        _summary("\n".join(summ + ["", f"Longform nicht hochgeladen ({status}): "
                                          f"{stand.kurz(fehler, 300)}"]))
        return 0
    print("Longform-Upload unklar, kein zweiter Versuch:", fehler)
    zustand.update({"status": "unklar", "grund": stand.kurz(fehler, 300)})
    stand.write_json(status_pfad, zustand)
    stand.commit_push([status_pfad], f"Longform unklar: {slot_datum}")
    _summary("\n".join(summ + ["", f"Longform-Upload unklar, kein zweiter Versuch: "
                                      f"{stand.kurz(fehler, 300)}"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
