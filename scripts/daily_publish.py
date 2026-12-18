"""Waehlt die besten Clips des Tages aus (Gemini, sonst Score) und laedt sie in Gruppen hoch.

Aufruf:
  python scripts/daily_publish.py auswahl
  python scripts/daily_publish.py gruppe gruppe.json

auswahl:
  Liest collect.json (Job "auswahl", aus daily_collect.py) und sucht in clips/<run_id>/ nach
  geprueften Clips. Wie bisher zaehlen nur Clips mit "geprueft": true in NAME.json; Titel kommen aus
  NAME.json, sonst aus NAME.txt, sonst "Twitch Clip". Gemini waehlt die besten, faellt Gemini aus,
  entscheidet der Score. Neu: es gilt nur das restliche Tageskontingent (MAX_UPLOADS insgesamt,
  MAX_PER_STREAMER pro Streamer, Kalendertag Europe/Berlin, Uploads von heute zaehlen mit) und
  schon hochgeladene Clips werden nie erneut gewaehlt. Die Gewinner werden reihum nach Rang auf
  hoechstens 5 Gruppen verteilt (je hoechstens 10). Die Upload-Zeit wird hier EINMAL fuer alle
  Gewinner vergeben (nach Rang, siehe SLOT_STUNDEN) und steht als "publish_at" in jedem
  Gruppen-Eintrag; die parallelen Gruppen laden damit nur hoch und vergeben nichts selbst.
  Der Stand (data/auswahl/<run_id>.json mit den
  gewaehlten Clips und "erstellt", dem Tag des Laufs in Europe/Berlin) wird committet und gepusht.
  Schon frueher aus einem Lauf gewaehlte, aber noch nicht erledigte Clips bleiben in seiner Auswahl
  stehen, damit kein Gewinner verloren geht. Laeufe, die aelter als VERFALL_TAGE Berliner
  Kalendertage sind (heute und gestern zaehlen), sind keine Kandidaten mehr; abschluss.py schliesst
  sie endgueltig.

gruppe:
  Baut fuer jeden Clip die Endfassung (finalize.py mit FINAL_WHISPER_LANG aus NAME.json "sprache";
  fehlt sie, ist sie leer oder "unbekannt", bleibt sie leer und Whisper erkennt die Sprache selbst;
  bei Fehler Rueckfall auf den Clip ohne Untertitel) und laedt ihn sofort hoch. Jeder
  YouTube-Titel bekommt am Ende #<streamer> und #<spiel> (fehlt das Spiel, nur #<streamer>) und
  bleibt insgesamt hoechstens 100 Zeichen lang; vorhandene Hashtags fliegen vorher raus.
  Die Beschreibung nennt Hook, Streamer und Spiel, den ganzen Stream mit Sprungmarke aus
  start_abs und den Kanal; fehlende Werte lassen die Zeile bzw. den Hashtag weg.
  Die Haelfte der Clips bekommt ein Intro, die andere nicht (fest per Hash aus Lauf und Clipname);
  die Variante heisst dann "v3-intro" bzw. "v3-ohne-intro". Vor jedem Rendern wird git pull
  gemacht; die Sperre aus data/upload_limit.json gilt bis zur naechsten Mitternacht Pacific Time,
  dann rendert die Gruppe nicht und der Lauf
  bleibt pending. Vor jedem Upload wird
  data/uploads/<run_id>_<clip>.json mit Status "laeuft" committet und gepusht; klappt der Push nicht, wird nicht hochgeladen. Nach
  Erfolg Status "fertig" mit YouTube-ID. Klar abgelehnte Uploads werden gemeldet und die
  laeuft-Datei entfernt; bei quotaExceeded/uploadLimitExceeded hoert die Gruppe auf. Ist unklar,
  ob der Upload ankam, bleibt "laeuft" stehen: nie automatisch erneut hochladen.
  Fehlende Zugangsdaten, fehlende YouTube-Bibliothek und 401/403 sind keine Ablehnung des Clips:
  die Gruppe hoert auf und der Lauf bleibt pending.
  Liegt das publish_at des Eintrags beim Upload mindestens 10 Minuten in der Zukunft (und ist
  PRIVACY "public"), wird der Clip privat hochgeladen und von YouTube zur Slot-Zeit
  veroeffentlicht (status.publishAt); sonst wie bisher sofort mit PRIVACY. Der Hook-Text aus
  NAME.json ("hook_text", aus review.json) geht als FINAL_HOOK_TEXT an finalize.py, der Start des
  Hoehepunkts ("intro_start") als FINAL_INTRO_PEAK und der Titel als FINAL_TITLE. Daraus baut
  finalize.py das 2-Sekunden-Intro mit dem weissen Kasten; ohne Hook-Text steht der Titel darin.
  data/uploads.jsonl schreibt nur der Job abschluss.
  TikTok: Direkt nach einem erfolgreichen YouTube-Upload (Status fertig) geht dieselbe Endfassung
  zusaetzlich ueber Zernio auf TikTok (tiktok.py), mit demselben Titel und derselben Slot-Zeit.
  Vorher wird "tiktok_status": "laeuft" in die Upload-Datei geschrieben und gepusht; klappt der
  Push nicht, wird nicht gepostet. Danach "tiktok_status": "fertig" und "tiktok_post_id".
  Steht schon laeuft oder fertig drin, wird nie erneut gepostet. TikTok-Fehler aendern nie den
  YouTube-Status. TIKTOK_AKTIV=false oder fehlendes ZERNIO_API_KEY ueberspringen TikTok.

Secrets als Umgebungsvariablen: YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, GEMINI_API_KEY,
          ZERNIO_API_KEY (optional fuer TikTok; fehlt er, wird TikTok uebersprungen)
Optional: MAX_UPLOADS (Standard 6, im Workflow 6), MAX_PER_STREAMER (Standard 3),
          TIKTOK_AKTIV (Standard "true"; "false" schaltet TikTok ab),
          TIKTOK_PRIVACY (Standard "public"; "privat" wird zu SELF_ONLY),
          ZERNIO_TIKTOK_ACCOUNT_ID (nur bei mehreren TikTok-Accounts in Zernio noetig),
          PRIVACY (Standard public),
          SLOT_STUNDEN (Standard "14,16,18,20", Europe/Berlin): Uhrzeiten der Upload-Slots fuer die
          Gewinner.
          SLOT_KAPAZITAET (Standard "1,1,2,2", kommagetrennt in derselben Reihenfolge wie
          SLOT_STUNDEN): hoechstens so viele Clips je Slot. Fehlende oder unbrauchbare Werte
          bekommen 1, mit einer Warnung im Log. Ein Platz, der weniger als 20 Minuten in der
          Zukunft liegt oder laut data/uploads/ schon belegt ist, gilt als vorbei (dann der
          naechste, notfalls am Folgetag); ist ein Slot voll, geht es zum naechsten Slot.
          SLOT_VERSATZ_MIN (Standard 1): jeder weitere Clip im selben Slot rueckt um so viele
          Minuten weiter (18:00, 18:01, 18:02, ...). Unbrauchbare Werte (keine ganze Zahl, kleiner
          als 0) bekommen 1, mit einer Warnung im Log.
          VARIANTE (Standard "v3"): Grundkennung der Fassung. Dazu kommt "-intro" oder
          "-ohne-intro", je nachdem, ob dieser Clip ein Intro bekommt. Der Wert landet in der
          Upload-Datei und in der Zeile fuer data/uploads.jsonl.
          TESTLAUF ("true": nichts hochladen, nichts am Stand aendern), GRUPPE_NR (nur fuer den Namen)
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import stand
import tiktok
from sprachen import erkannter_code

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_UPLOADS = int(os.environ.get("MAX_UPLOADS", "6"))
MAX_PER = int(os.environ.get("MAX_PER_STREAMER", "3"))
PRIVACY = os.environ.get("PRIVACY", "public")
VARIANTE = os.environ.get("VARIANTE", "v3").strip() or "v3"
SLOT_STUNDEN = os.environ.get("SLOT_STUNDEN", "14,16,18,20")
SLOT_KAPAZITAET = os.environ.get("SLOT_KAPAZITAET", "1,1,2,2")
SLOT_KAPAZITAET_STANDARD = 1  # gilt fuer fehlende oder unbrauchbare Kapazitaets-Werte
SLOT_VERSATZ_MIN = os.environ.get("SLOT_VERSATZ_MIN", "1")
SLOT_VERSATZ_STANDARD = 1  # gilt fuer fehlende oder unbrauchbare Versatz-Werte
SLOT_VORLAUF_MIN = 20   # ein Clip-Termin muss so weit vorn liegen, sonst ist der Platz vorbei
# YouTube zaehlt Uploads ueber 24 Stunden, nicht pro Kalendertag: ein Clip von gestern Abend
# belegt das Kontingent heute noch.
KONTINGENT_STUNDEN = 24
PUBLISH_VORLAUF_MIN = 10  # weniger Vorlauf beim Upload = sofort oeffentlich statt geplant
YT_TITLE_MAX = 100  # laenger darf ein YouTube-Titel nicht sein
AUSWAHL_JSON = "auswahl.json"
YT_PFLICHT = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")


def read_meta(base):
    """Liest NAME.json. Gibt (meta, grund) zurueck; grund ist None, wenn die Pruefung vorliegt."""
    path = base + ".json"
    if not os.path.exists(path):
        return None, "NAME.json fehlt"
    try:
        with open(path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return None, "NAME.json unlesbar"
    if not isinstance(meta, dict) or meta.get("geprueft") is not True:
        return None, "nicht geprueft"
    return meta, None


def title_of(base, meta):
    title = meta.get("title", "")
    if not title and os.path.exists(base + ".txt"):
        with open(base + ".txt", encoding="utf-8") as f:
            title = f.read().strip()
    return title or "Twitch Clip"


def hashtag(wert):
    """Ein brauchbarer YouTube-Hashtag aus Streamer oder Spiel, oder "" wenn nichts uebrig bleibt.

    YouTube erlaubt in Hashtags keine Leerzeichen und keine Sonderzeichen. Aus "GTA V" wird
    deshalb "#GTAV".
    """
    text = "".join(ch for ch in str(wert or "") if ch.isalnum())
    return f"#{text}" if text else ""


def youtube_titel(titel, streamer="", spiel=""):
    """Titel fuer YouTube: vorhandene Hashtags raus, #<streamer> und #<spiel> hinten dran.

    Der ganze Titel bleibt hoechstens 100 Zeichen lang. Gekuerzt wird nur der Text davor, an einer
    Wortgrenze; die Hashtags bleiben immer vollstaendig. Fehlt das Spiel, faellt sein Hashtag weg;
    fehlt auch der Streamer, bleibt der Titel ohne Hashtags.
    """
    text = re.sub(r"(?:^|\s)#\S+", " ", str(titel or ""))
    text = re.sub(r"\s+", " ", text).strip()
    tags = [t for t in (hashtag(streamer), hashtag(spiel)) if t]
    # Auch die Hashtags allein duerfen 100 Zeichen nicht sprengen: erst den letzten Tag
    # weglassen, dann den verbleibenden kuerzen (der Doppelkreuz bleibt stehen).
    while tags and len(" " + " ".join(tags)) > YT_TITLE_MAX:
        if len(tags) == 1:
            tags[0] = tags[0][:YT_TITLE_MAX - 1]
            break
        tags.pop()
    hinten = (" " + " ".join(tags)) if tags else ""
    frei = max(0, YT_TITLE_MAX - len(hinten))
    if len(text) > frei:
        schnitt = text.rfind(" ", 0, frei + 1)
        text = (text[:schnitt] if schnitt > 0 else text[:frei]).rstrip(" ,;:-")
    if not text:
        return hinten.strip()
    return text + hinten


def zeitmarke(start_abs):
    """Sprungmarke fuer Twitch ("?t=1h2m3s") oder "" wenn start_abs fehlt oder unbrauchbar ist."""
    try:
        sekunden = int(float(start_abs))
    except (TypeError, ValueError, OverflowError):
        return ""
    if sekunden < 0:
        return ""
    std, rest = divmod(sekunden, 3600)
    minuten, sek = divmod(rest, 60)
    return f"{std}h{minuten}m{sek}s"


def beschreibung(hook_text, streamer, spiel, vod_url, start_abs):
    """Beschreibung fuer YouTube. Fehlende Werte lassen die Zeile bzw. den Hashtag weg.

    Format:
      {hook_text} 👀
      {Streamer} in {Spiel}

      Ganzer Stream: {vod_url}?t={marke}   (aus start_abs)
      Kanal: twitch.tv/{streamer}

      #{streamer} #{spiel} #shorts
    """
    hook = str(hook_text or "").strip()
    streamer = str(streamer or "").strip()
    spiel = str(spiel or "").strip()
    bloecke = []
    if hook:
        bloecke.append(f"{hook} 👀")
    if streamer and spiel:
        bloecke.append(f"{streamer} in {spiel}")
    elif streamer:
        bloecke.append(streamer)
    elif spiel:
        bloecke.append(spiel)

    zeilen = []
    url = str(vod_url or "").strip()
    if url:
        marke = zeitmarke(start_abs)
        zeilen.append(f"Ganzer Stream: {url}" + (f"?t={marke}" if marke else ""))
    if streamer:
        zeilen.append(f"Kanal: twitch.tv/{streamer}")
    if zeilen:
        bloecke.append("\n".join(zeilen))

    tags = [hashtag(streamer), hashtag(spiel), "#shorts"]
    tags = [t for t in tags if t]
    if tags:
        bloecke.append(" ".join(tags))
    return "\n\n".join(bloecke)


def clip_hash(run_id, clip):
    """Fester Hash aus Lauf und Clipname (fuer den Intro-Test)."""
    return hashlib.sha256(f"{run_id}/{clip}".encode("utf-8")).hexdigest()


def intro_verteilung(paare):
    """Die Clips, die ein Intro bekommen: die Haelfte, fest per Hash aus Lauf und Clipname.

    Die Clips werden nach ihrem Hash sortiert; die erste Haelfte (aufgerundet) bekommt ein Intro,
    die zweite nicht. Damit ist die Aufteilung bei jedem Lauf dieselbe (gleicher Hash = gleiche
    Entscheidung) und pro Auswahl wirklich halbe/halbe. paare sind (run_id, clip)-Paare.
    """
    sortiert = sorted(((str(r), str(c)) for r, c in paare), key=lambda rc: clip_hash(*rc))
    anzahl = -(-len(sortiert) // 2)
    return {tuple(x) for x in sortiert[:anzahl]}


def intro_gewuenscht(run_id, clip):
    """Rueckfall ohne Auswahl-Daten: Intro nur bei geradem Hash (etwa die Haelfte der Clips)."""
    return int(clip_hash(run_id, clip), 16) % 2 == 0


def varianten_name(mit_intro):
    """"v3-intro" bzw. "v3-ohne-intro" (VARIANTE ist die Grundkennung)."""
    return f"{VARIANTE}-intro" if mit_intro else f"{VARIANTE}-ohne-intro"

# ---------- Upload-Slots ueber den Tag ----------

def slot_stunden():
    """Stunden der Slots aus SLOT_STUNDEN (Europe/Berlin); unbrauchbare Werte fallen weg."""
    out = []
    for teil in str(SLOT_STUNDEN).split(","):
        teil = teil.strip()
        try:
            stunde = int(teil)
        except ValueError:
            continue
        if 0 <= stunde <= 23 and stunde not in out:
            out.append(stunde)
    return sorted(out) or [14, 16, 18, 20]


def slot_kapazitaeten():
    """Kapazitaet je Slot aus SLOT_KAPAZITAET, in der Reihenfolge von SLOT_STUNDEN.

    Gueltig ist ein Wert nur als ganze Zahl ab 1. Fehlt er, ist er unbrauchbar oder passt die
    Anzahl der Werte nicht zu den Slot-Stunden, gilt SLOT_KAPAZITAET_STANDARD (1) und es kommt
    eine Warnung ins Log. Abgebrochen wird nie.
    """
    roh_stunden = [t.strip() for t in str(SLOT_STUNDEN).split(",")]
    roh_werte = [t.strip() for t in str(SLOT_KAPAZITAET).split(",")]
    if len(roh_werte) != len(roh_stunden):
        print(f"WARNUNG: SLOT_KAPAZITAET hat {len(roh_werte)} Werte, SLOT_STUNDEN "
              f"{len(roh_stunden)}; Slots ohne gueltigen Wert bekommen "
              f"{SLOT_KAPAZITAET_STANDARD} Clips.")
    kapazitaet, gesehen = {}, set()
    for stelle, teil in enumerate(roh_stunden):
        try:
            stunde = int(teil)
        except ValueError:
            continue
        if not 0 <= stunde <= 23 or stunde in gesehen:
            continue
        gesehen.add(stunde)
        wert = roh_werte[stelle] if stelle < len(roh_werte) else ""
        try:
            anzahl = int(wert)
        except ValueError:
            anzahl = 0
        if anzahl < 1:
            print(f"WARNUNG: SLOT_KAPAZITAET-Wert {wert!r} fuer den Slot {stunde} Uhr ist keine "
                  f"ganze Zahl ab 1, nehme {SLOT_KAPAZITAET_STANDARD}.")
            anzahl = SLOT_KAPAZITAET_STANDARD
        kapazitaet[stunde] = anzahl
    if not kapazitaet:  # kein Slot-Stunden-Wert brauchbar: Standard fuer die ueblichen Slots
        return {stunde: SLOT_KAPAZITAET_STANDARD for stunde in slot_stunden()}
    return kapazitaet


def slot_versatz_minuten():
    """Versatz in Minuten zwischen zwei Clips im selben Slot, aus SLOT_VERSATZ_MIN.

    Gueltig ist eine ganze Zahl ab 0. Fehlt der Wert oder taugt er nicht, gilt
    SLOT_VERSATZ_STANDARD (1) und es kommt eine Warnung ins Log. Abgebrochen wird nie.
    """
    wert = str(SLOT_VERSATZ_MIN).strip()
    try:
        minuten = int(wert)
    except ValueError:
        minuten = -1
    if minuten < 0:
        print(f"WARNUNG: SLOT_VERSATZ_MIN-Wert {wert!r} ist keine ganze Zahl ab 0, nehme "
              f"{SLOT_VERSATZ_STANDARD}.")
        return SLOT_VERSATZ_STANDARD
    return minuten


def belegte_slots(jetzt):
    """(Tag, Stunde) -> was laut data/uploads/ in der Zukunft schon belegt ist.

    Belegt heisst: eine Upload-Datei mit Status "laeuft" oder "fertig" hat dort schon ein
    publish_at in der Zukunft. Solche Uploads zaehlen mit ihrer Anzahl gegen die Kapazitaet ihres
    Slots, damit ein spaeterer Auswahl-Lauf am selben Tag nicht dieselbe Zeit doppelt vergibt und
    den Slot nicht ueberfuellt. Die Zuordnung zum Slot geht allein ueber Datum und Stunde in
    Europe/Berlin: 18:03 gehoert zum Slot 18 Uhr, und ein alter Termin mit 12-Minuten-Versatz
    (18:12, 18:24) genauso.

    Rueckgabe: (Tag, Stunde) -> {"anzahl": n, "zeiten": {"HH:MM", ...}}.
    """
    belegt = {}
    for d in stand.upload_files():
        if d.get("status") not in (stand.STATUS_LAEUFT, stand.STATUS_FERTIG):
            continue
        zeit = stand.parse_iso(d.get("publish_at"))
        if not zeit or zeit <= jetzt:
            continue
        berlin = zeit.astimezone(stand.BERLIN)
        eintrag = belegt.setdefault(
            (berlin.date().isoformat(), berlin.hour), {"anzahl": 0, "zeiten": set()}
        )
        eintrag["anzahl"] += 1
        eintrag["zeiten"].add(berlin.strftime("%H:%M"))
    return belegt


def slot_zeiten(anzahl, jetzt=None):
    """publish_at (UTC, ISO 8601) fuer `anzahl` Clips, in der Reihenfolge der Gewinner.

    Jeder Clip bekommt den fruehesten freien Platz. Je Slot gelten so viele Plaetze, wie
    SLOT_KAPAZITAET fuer ihn nennt; jeder weitere Clip rueckt um SLOT_VERSATZ_MIN Minuten weiter
    (14:00, 14:01, 14:02). Geprueft wird die tatsaechliche Zeit des jeweiligen Clips: liegt sie
    weniger als SLOT_VORLAUF_MIN Minuten in der Zukunft, ist der Platz vorbei. Ebenso vorbei ist
    ein Platz, dessen Uhrzeit laut data/uploads/ schon vergeben ist, und ein Slot, dessen Plaetze
    alle belegt sind; dann geht es zum naechsten Platz, notfalls in die Folgetage. Die Umrechnung
    von Europe/Berlin nach UTC macht zoneinfo, damit Sommer- und Winterzeit stimmen.
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    if anzahl <= 0:
        return []
    kapazitaeten = slot_kapazitaeten()
    versatz_minuten = slot_versatz_minuten()
    belegt = belegte_slots(jetzt)
    fruehstens = jetzt + timedelta(minutes=SLOT_VORLAUF_MIN)
    zeiten, tag = [], jetzt.astimezone(stand.BERLIN).date()
    for _ in range(30):  # genug Tage im Voraus, auch fuer viele Clips
        for stunde in slot_stunden():
            basis = datetime(tag.year, tag.month, tag.day, stunde, tzinfo=stand.BERLIN)
            kapazitaet = kapazitaeten.get(stunde, SLOT_KAPAZITAET_STANDARD)
            eintrag = belegt.get((tag.isoformat(), stunde)) or {}
            schon = eintrag.get("zeiten", set())
            plaetze = kapazitaet - int(eintrag.get("anzahl", 0))  # belegte zaehlen mit
            for versatz in range(kapazitaet):
                if plaetze <= 0:  # Slot voll (auch mit schon belegten Terminen)
                    break
                zeit = basis + timedelta(minutes=versatz_minuten * versatz)
                if zeit < fruehstens or zeit.strftime("%H:%M") in schon:
                    continue
                if len(zeiten) >= anzahl:
                    return zeiten
                zeiten.append(stand.iso_utc(zeit))
                plaetze -= 1
        tag += timedelta(days=1)
    return zeiten


def planbare_zeit(publish_at, jetzt=None):
    """Zeit fuer status.publishAt, wenn geplant werden darf, sonst None.

    Geplant wird nur bei PRIVACY "public": dann laedt der Clip privat hoch und YouTube
    veroeffentlicht ihn zur Slot-Zeit. Ist PRIVACY etwas anderes (Testzwecke), fehlt publish_at
    oder liegt der Termin beim Upload weniger als PUBLISH_VORLAUF_MIN Minuten in der Zukunft,
    wird wie bisher sofort mit PRIVACY hochgeladen (public = sofort).
    """
    if PRIVACY != "public":
        return None
    zeit = stand.parse_iso(publish_at)
    jetzt = jetzt or datetime.now(timezone.utc)
    if not zeit or zeit - jetzt < timedelta(minutes=PUBLISH_VORLAUF_MIN):
        return None
    return stand.iso_utc(zeit)


# ---------- Auswahl ----------

def candidates(laeufe):
    """Alle geprueften Clips der brauchbaren Laeufe, ids = Listenindex."""
    cands, skipped = [], []
    for lauf in laeufe:
        run_id = str(lauf.get("run_id") or "")
        if not run_id:
            continue
        ordner = os.path.join("clips", run_id)
        for mp4 in sorted(glob.glob(os.path.join(ordner, "*.mp4"))):
            if mp4.endswith(("_src.mp4", "_final.mp4")):
                continue
            base = mp4[:-4]
            # Ungepruefte Clips nicht hochladen: Bei einem Gemini-Ausfall setzt review_clips.py
            # keep=true und geprueft=false, keep=true heisst dort also nur "nicht aussortiert".
            meta, grund = read_meta(base)
            if grund:
                print(f"uebersprungen ({grund}): {mp4}")
                skipped.append(f"{mp4}: {grund}")
                continue
            vod_id = str(lauf.get("vod_id") or "")
            vod_url = lauf.get("vod_url") or (
                f"https://www.twitch.tv/videos/{vod_id}" if vod_id else ""
            )
            cands.append({
                "id": len(cands),
                "clip": os.path.basename(base),
                "run_id": run_id,
                "streamer": lauf.get("streamer") or "",
                "vod_id": vod_id,
                "vod_url": vod_url,
                "title": title_of(base, meta),
                "kind": meta.get("kind", ""),
                "score": float(meta.get("score", 0) or 0),
                "reason": meta.get("reason", ""),
                "laenge": meta.get("laenge", 0),
                "start_abs": meta.get("start_abs"),
                "end_abs": meta.get("end_abs"),
                "einzelnoten": meta.get("einzelnoten") or {},
                "signale": meta.get("signale") or {},
            })
    return cands, skipped


def already_handled():
    """(run_id, clip) aller Clips, die nie wieder gewaehlt werden duerfen.

    Jede Upload-Datei zaehlt, auch "laeuft": ein unklarer Upload wird nie wiederholt. Zusaetzlich
    zaehlen Clips, die YouTube endgueltig abgelehnt hat (die Datei wurde dann entfernt).
    """
    keys = set()
    for d in stand.upload_files():
        if d.get("run_id") and d.get("clip"):
            keys.add((str(d["run_id"]), str(d["clip"])))
    for c in stand.gruppen_clips():
        if c.get("status") == stand.STATUS_ABGELEHNT and c.get("run_id") and c.get("clip"):
            keys.add((str(c["run_id"]), str(c["clip"])))
    return keys


def bisherige_auswahl(run_id):
    d = stand.read_json(os.path.join(stand.AUSWAHL_DIR, f"{run_id}.json"), None)
    if not isinstance(d, dict):
        return []
    return [str(x) for x in (d.get("clips") or [])]


def quota_rest(jetzt=None):
    """(Uploads in den letzten KONTINGENT_STUNDEN, davon pro Streamer).

    Zaehlt data/uploads/ (Zeit aus uploaded_at, bei Status "laeuft" aus datum) und
    data/uploads.jsonl als Absicherung, falls dort eine Zeile steht, deren Datei fehlt.
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    grenze = jetzt - timedelta(hours=KONTINGENT_STUNDEN)
    # laeuft-Dateien haben keinen Zeitstempel; sie gelten als frisch, solange ihr datum nicht
    # aelter als gestern ist.
    alt = (jetzt.astimezone(stand.BERLIN).date() - timedelta(days=1)).isoformat()
    gesehen, gesamt, pro = set(), 0, {}

    def zaehle(d):
        nonlocal gesamt
        key = stand.upload_key(d)
        if key in gesehen:
            return
        wann = stand.parse_iso(d.get("uploaded_at"))
        if wann is not None:
            if wann < grenze:
                return
        elif str(d.get("datum") or "") < alt:
            return
        gesehen.add(key)
        gesamt += 1
        pro[d.get("streamer")] = pro.get(d.get("streamer"), 0) + 1

    dateien = stand.upload_files()
    vids = {str(d["video_id"]) for d in dateien if d.get("video_id")}
    for d in dateien:
        zaehle(d)
    for row in stand.jsonl_rows():
        vid = str(row.get("video_id") or "")
        if not vid or vid in vids:
            continue
        zaehle(row)
    return gesamt, pro


def limit(ids, cands, frei, pro_streamer):
    """Wendet das restliche Tageskontingent auf eine Rangliste (Liste von ids) an."""
    out, gewaehlt = [], {}
    for i in ids:
        if len(out) >= frei:
            break
        c = cands[i]
        rest_streamer = MAX_PER - int(pro_streamer.get(c["streamer"], 0)) - int(gewaehlt.get(c["streamer"], 0))
        if rest_streamer <= 0:
            continue
        gewaehlt[c["streamer"]] = gewaehlt.get(c["streamer"], 0) + 1
        out.append(i)
    return out


def gemini_ranking(cands, frei):
    """Rangliste von Gemini, bei jedem Fehler die Score-Reihenfolge. Gleiche Logik wie bisher."""
    by_score = [c["id"] for c in sorted(cands, key=lambda c: c["score"], reverse=True)]
    if frei <= 0:
        return by_score, "kein Kontingent mehr"
    try:
        from gemini import ask

        def noten_text(c):
            """Einzelnoten fuer die Endauswahl lesbar machen."""
            n = c["einzelnoten"]
            if not n:
                return "keine Einzelnoten"
            return (
                f"Noten Hook {n.get('hook')}, Verstaendlich {n.get('verstaendlich')}, "
                f"Pointe {n.get('pointe')}, Emotion {n.get('emotion')}"
            )

        def zuschauer_text(c):
            """Zuschauer-Signale eines Clips lesbar machen (Chat, Clips, Personen, Views)."""
            s = c.get("signale") or {}
            teile = []
            chat = float(s.get("chat_factor") or 0)
            if chat > 0:
                teile.append(f"Chat x{chat:.1f}")
            if int(s.get("clips") or 0) > 0:
                teile.append(f"{int(s.get('clips'))} Zuschauer-Clips")
            if int(s.get("clip_creators") or 0) > 0:
                teile.append(f"{int(s.get('clip_creators'))} Personen")
            if int(s.get("views") or 0) > 0:
                teile.append(f"{int(s.get('views'))} Views")
            return ", ".join(teile) or "keine Zuschauer-Signale"

        listing = "\n".join(
            f"{c['id']}: [{c['streamer']}] \"{c['title']}\" ({c['kind']}, {c['laenge']} s, "
            f"Score {c['score']:.0f}, {noten_text(c)}; Zuschauer: {zuschauer_text(c)}) "
            f"{c['reason']}"
            for c in cands
        )
        prompt = f"""Du bist Chefredakteur eines YouTube-Shorts-Kanals mit Twitch-Highlights.
Unten stehen die Clips von heute. Waehle die {frei} besten, bei denen ein Fremder beim
Scrollen haengen bleibt (Action, laute Reaktion, klare Pointe). Achte auf Abwechslung: nicht alles vom
selben Streamer, nicht dreimal dieselbe Art von Moment. Gib die ids in der Reihenfolge von
bestem zu schwaechstem Clip zurueck, hoechstens {frei}.

Zu jedem Clip stehen die Zuschauer-Signale: Chat-Faktor (wie stark der Chat dort anschwoll),
Zahl der Zuschauer-Clips (wie viele verschiedene Zuschauer dort selbst einen Clip erstellt haben),
Zahl der Personen dahinter und die Views dieser Zuschauer-Clips. Diese Signale sind echte Reaktionen
von Zuschauern. Sie zaehlen MEHR als deine eigenen Noten (Hook, Verstaendlich, Pointe, Emotion) und
mehr als der Score. Ein Clip mit vielen Personen, vielen Views oder starkem Chat schlaegt einen Clip,
der nur bei dir gut benotet ist. Einzelne Signale koennen fehlen; dann zaehlen die uebrigen.

{listing}
"""
        schema = {
            "type": "OBJECT",
            "properties": {"picks": {"type": "ARRAY", "items": {"type": "INTEGER"}}},
            "required": ["picks"],
        }
        ans = ask([{"text": prompt}], schema, temperature=0.2, attempts=2)
        picks = [int(i) for i in ans.get("picks", []) if 0 <= int(i) < len(cands)]
        if picks:
            return list(dict.fromkeys(picks)) + [i for i in by_score if i not in picks], "Gemini"
    except (Exception, SystemExit) as e:
        print("Gemini-Auswahl fehlgeschlagen, nehme den Score:", stand.kurz(e, 200))
    return by_score, "Score"


def gruppen_anzahl(anzahl_clips):
    """So viele parallele Gruppen: min(5, ceil(Clips / 2)), mindestens 1.

    Zwei Clips je Gruppe, damit das Rendern wirklich parallel laeuft und keine Gruppe fast leer
    bleibt. Bei 0 Clips gibt es trotzdem eine (leere) Gruppe, weil die Workflow-Matrix sonst leer
    waere.
    """
    if anzahl_clips <= 0:
        return 1
    return min(5, max(1, -(-anzahl_clips // 2)))


def verteile(ids, cands, zeiten=None):
    """Gewinner reihum nach Rang auf min(5, ceil(Clips/2)) Gruppen verteilen.

    Die Upload-Zeit wird hier EINMAL fuer alle Gewinner vergeben (nach Rang, fruehester freier
    Slot zuerst), damit die parallelen Gruppen keine Zeit doppelt belegen. Sie steht als
    publish_at in jedem Eintrag.
    """
    if not ids:
        return []
    if zeiten is None:
        zeiten = slot_zeiten(len(ids))
    anzahl = gruppen_anzahl(len(ids))
    # Intro-Test: feste Haelfte mit Intro, die andere ohne. Die Entscheidung steht im Eintrag,
    # damit alle Gruppen sie gleich lesen.
    mit_intro = intro_verteilung([(cands[i]["run_id"], cands[i]["clip"]) for i in ids])
    gruppen = [[] for _ in range(anzahl)]
    for rang, i in enumerate(ids):
        c = cands[i]
        gruppen[rang % anzahl].append({
            "run_id": int(c["run_id"]),
            "clip": c["clip"],
            "streamer": c["streamer"],
            "vod_id": c["vod_id"],
            "vod_url": c["vod_url"],
            "publish_at": zeiten[rang] if rang < len(zeiten) else None,
            "intro": (str(c["run_id"]), c["clip"]) in mit_intro,
        })
    return [{"nr": nr, "clips": clips} for nr, clips in enumerate(gruppen, 1)]


def auswahl():
    # Vor der Auswahl den neuesten Stand holen: andere Gruppen koennen das Upload-Limit gesetzt
    # haben, waehrend dieser Lauf lief.
    if not stand.git_pull():
        print("git pull fehlgeschlagen, Auswahl laeuft mit dem lokalen Stand weiter.")
    gesperrt = stand.upload_limit_grund()
    if gesperrt:
        # Kein Upload moeglich: nichts waehlen, damit die Laeufe pending bleiben und die Clips
        # beim naechsten Lauf (nach Ablauf der Sperre) noch da sind.
        print("Keine Auswahl:", gesperrt)
        stand.write_json(AUSWAHL_JSON, {"anzahl": 0, "gruppen": [], "gewaehlt": [],
                                       "upload_limit": gesperrt})
        stand.summary(
            "## Auswahl\n\nKeine Auswahl: " + gesperrt + ".\n\n"
            "Die Laeufe bleiben pending, es wird nichts gerendert und nichts hochgeladen.\n"
        )
        return 0

    collect = stand.read_json("collect.json", {})
    laeufe = collect.get("laeufe", []) if isinstance(collect, dict) else []
    laeufe = [l for l in laeufe if isinstance(l, dict) and l.get("run_id")]

    # Verfallsregel: nur Laeufe von heute und gestern (Europe/Berlin). Aeltere Laeufe, Laeufe ohne
    # Datum und Laeufe, deren pending-Datei fehlt, liefern keine Kandidaten mehr.
    verfallen = sorted(str(l["run_id"]) for l in laeufe if stand.abgelaufen(str(l["run_id"])))
    laeufe = [l for l in laeufe if str(l["run_id"]) not in verfallen]
    if verfallen:
        print(f"{len(verfallen)} Laeufe sind aelter als {stand.VERFALL_TAGE} Kalendertage und "
              f"fallen weg: {', '.join(verfallen)}")

    cands, skipped = candidates(laeufe)
    vorher = len(cands)
    handled = already_handled()
    fertig = stand.endgueltige_clip_keys()
    cands = [c for c in cands if (str(c["run_id"]), c["clip"]) not in handled]
    for i, c in enumerate(cands):  # ids muessen der Listenindex bleiben
        c["id"] = i
    if vorher != len(cands):
        print(f"{vorher - len(cands)} Clips waren schon dran und werden nicht erneut gewaehlt")

    gesamt_heute, pro_heute = quota_rest()
    frei = max(0, MAX_UPLOADS - gesamt_heute)

    if not cands:
        print("Keine geprueften Clips, nichts auszuwaehlen.")
        stand.write_json(AUSWAHL_JSON, {"anzahl": 0, "gruppen": [], "gewaehlt": []})
        stand.summary(
            "## Auswahl\n\nKeine neuen geprueften Clips. Nichts zu veroeffentlichen.\n"
            + (f"\n{len(skipped)} Clips ohne Pruefung uebersprungen.\n" if skipped else "")
        )
        return 0

    ranking, quelle = gemini_ranking(cands, frei)
    chosen = limit(ranking, cands, frei, pro_heute)
    slots = slot_zeiten(len(chosen))  # einmal hier, nicht in den Gruppen-Jobs
    gruppen = verteile(chosen, cands, slots)
    print(f"Auswahl ({quelle}):", [(cands[i]["streamer"], cands[i]["title"]) for i in chosen])
    print("Upload-Slots:", [(cands[i]["clip"], slots[nr] if nr < len(slots) else None)
                            for nr, i in enumerate(chosen)])

    stand.write_json(AUSWAHL_JSON, {
        "anzahl": len(chosen),
        "gruppen": gruppen,
        "gewaehlt": [
            {"run_id": int(cands[i]["run_id"]), "clip": cands[i]["clip"],
             "streamer": cands[i]["streamer"], "title": cands[i]["title"]}
            for i in chosen
        ],
        "kontingent": {"heute": gesamt_heute, "frei": frei, "quelle": quelle},
    })

    if not stand.testlauf():
        per_run = {}
        for i in chosen:
            c = cands[i]
            d = per_run.setdefault(str(c["run_id"]), {"streamer": c["streamer"], "vod_id": c["vod_id"], "clips": []})
            if c["clip"] not in d["clips"]:
                d["clips"].append(c["clip"])
        # Frueher gewaehlte Clips, die noch nicht erledigt sind, bleiben in der Auswahl des Laufs.
        # Sonst koennte ein Lauf als erledigt gelten, obwohl ein Gewinner nie hochgeladen wurde.
        for run_id, d in per_run.items():
            alt = [c for c in bisherige_auswahl(run_id) if (run_id, c) not in fertig]
            d["clips"] = alt + [c for c in d["clips"] if c not in alt]
        for run_id, d in per_run.items():
            stand.write_json(
                os.path.join(stand.AUSWAHL_DIR, f"{run_id}.json"),
                {"run_id": int(run_id), "streamer": d["streamer"], "vod_id": d["vod_id"],
                 # Tag des Laufs (Europe/Berlin); einmal geschrieben bleibt er stehen.
                 "erstellt": stand.lauf_datum(run_id) or stand.berlin_today(),
                 "clips": d["clips"]},
            )
        if per_run and not stand.commit_push([stand.AUSWAHL_DIR], f"Auswahl gespeichert ({len(chosen)} Clips)"):
            print("WARNUNG: Auswahl konnte nicht gepusht werden.")

    summ = ["## Auswahl", ""]
    summ.append(f"- Kontingent: {gesamt_heute} von {MAX_UPLOADS} in den letzten "
                f"{KONTINGENT_STUNDEN} h verbraucht, {frei} frei")
    summ.append(f"- Kandidaten: {len(cands)}" + (f" ({len(skipped)} ohne Pruefung uebersprungen)" if skipped else ""))
    if verfallen:
        summ.append(f"- {len(verfallen)} Laeufe aelter als {stand.VERFALL_TAGE} Kalendertage: nicht mehr waehlbar")
    summ.append(f"- Gewaehlt: {len(chosen)} ({quelle}), auf {len(gruppen)} Gruppe(n) verteilt "
                f"(min(5, Clips/2))")
    kapazitaeten = slot_kapazitaeten()
    summ.append("- Upload-Slots: " + ", ".join(
        f"{stunde} Uhr {kapazitaeten.get(stunde, SLOT_KAPAZITAET_STANDARD)} Clips"
        for stunde in slot_stunden()
    ) + f" (Europe/Berlin), +{slot_versatz_minuten()} Minuten Versatz")
    if chosen:
        summ.append("")
        for nr, i in enumerate(chosen):
            c = cands[i]
            faellig = stand.parse_iso(slots[nr]) if nr < len(slots) else None
            wann = f", geplant {faellig.astimezone(stand.BERLIN):%d.%m. %H:%M}" if faellig else ""
            summ.append(
                f"- {c['streamer']}: \"{c['title']}\" (Score {c['score']:.0f}, Lauf {c['run_id']}){wann}"
            )
    if frei == 0:
        summ.append("")
        summ.append("Tageslimit erreicht: alle Laeufe bleiben pending.")
    if skipped:
        summ.append("")
        summ.append("### Uebersprungen (keine Pruefung)")
        summ.extend(f"- {x}" for x in skipped)
    stand.summary("\n".join(summ))
    return 0


# ---------- Gruppe: Endfassung bauen und hochladen ----------

def youtube_upload(datei, titel, streamer, publish_at="", spiel="", hook_text="", vod_url="",
                   start_abs=None):
    """Laedt hoch. Gibt (status, video_id, grund) zurueck:
       hochgeladen | abgelehnt | quota | auth | unklar

    Titel und Beschreibung entstehen aus Titel, Streamer, Spiel, Hook-Text, VOD-Link und
    start_abs (Sprungmarke). publish_at ist die Slot-Zeit aus auswahl.json. Liegt sie weit genug
    in der Zukunft, wird der Clip privat hochgeladen und von YouTube zur Slot-Zeit
    veroeffentlicht; sonst gilt PRIVACY.

    Nur "hochgeladen" ist ein Erfolg. "abgelehnt" heisst, YouTube hat den Inhalt endgueltig
    abgelehnt (400/422). "quota" heisst Kontingent/Rate-Limit, "auth" heisst fehlende oder
    abgelehnte Zugangsdaten; beides hoert die Gruppe auf und laesst den Lauf pending.
    "unklar" heisst, es ist nicht sicher, ob der Upload ankam."""
    fehlend = [n for n in YT_PFLICHT if not os.environ.get(n)]
    if fehlend:
        return "auth", None, "Zugangsdaten fehlen: " + ", ".join(fehlend)
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except Exception as e:  # noqa: BLE001
        return "auth", None, "YouTube-Bibliothek fehlt: " + stand.kurz(e, 200)

    tag = "".join(ch for ch in streamer if ch.isalnum())
    geplant = planbare_zeit(publish_at)
    status = {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False}
    if geplant:
        # Geplant: privat hochladen, YouTube veroeffentlicht zur Slot-Zeit.
        status.update({"privacyStatus": "private", "publishAt": geplant})
    tags = [t for t in (tag, hashtag(spiel).lstrip("#")) if t]
    tags += ["Clips", "Twitch", "Shorts"]
    body = {
        "snippet": {
            "title": youtube_titel(titel, streamer, spiel),
            "description": beschreibung(hook_text, streamer, spiel, vod_url, start_abs),
            "tags": tags,
            "categoryId": "20",
        },
        "status": status,
    }
    try:
        creds = Credentials(
            None,
            refresh_token=os.environ["YT_REFRESH_TOKEN"],
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ["YT_CLIENT_ID"],
            client_secret=os.environ["YT_CLIENT_SECRET"],
            scopes=["https://www.googleapis.com/auth/youtube.upload"],
        )
        yt = build("youtube", "v3", credentials=creds)
        req = yt.videos().insert(
            part="snippet,status", body=body,
            media_body=MediaFileUpload(datei, mimetype="video/mp4", resumable=True),
        )
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        return stand.STATUS_HOCHGELADEN, str(resp["id"]), ""
    except Exception as e:  # noqa: BLE001 - jede Antwort muss eingeordnet werden
        msg = stand.kurz(e, 300)
        code = getattr(getattr(e, "resp", None), "status", None)
        try:
            code = int(code) if code is not None else None
        except (TypeError, ValueError):
            code = None
        # Den Grund zuerst pruefen, nicht den Statuscode: uploadLimitExceeded kommt mit HTTP 400
        # (quotaExceeded auch mit 403/429). Dafuer den vollen Fehlertext ansehen, nicht die auf
        # 300 Zeichen gekuerzte Meldung: googleapiclient stellt die lange Anfrage-URL vor den
        # Grund, er liegt oft erst dahinter.
        roh = str(e)
        try:
            roh += " " + json.dumps(getattr(e, "error_details", None) or [])
        except (TypeError, ValueError):
            pass
        klein = roh.lower()
        if "uploadlimitexceeded" in klein or "quotaexceeded" in klein:
            return "quota", None, stand.kurz("uploadLimitExceeded/quotaExceeded: " + msg, 300)
        if code == 429 or "ratelimitexceeded" in klein:
            return "quota", None, stand.kurz("rateLimitExceeded: " + msg, 300)
        if code in (401, 403):
            # abgelaufener/widerrufener Token oder fehlende Freigabe: kein Inhalt-Urteil
            return "auth", None, msg
        if code in (400, 422):
            return stand.STATUS_ABGELEHNT, None, msg
        return stand.STATUS_UNKLAR, None, msg


def tiktok_upload(datei, titel, streamer, publish_at="", spiel=""):
    """Laedt die Endfassung zusaetzlich zu TikTok (Zernio) hoch, analog zu youtube_upload.

    Gibt (status, post_id, grund) zurueck: hochgeladen | abgelehnt | quota | auth | unklar.
    Geplant wird nur mit derselben Slot-Zeit, die planbare_zeit() fuer YouTube liefert;
    sonst wird sofort veroeffentlicht.
    """
    return tiktok.upload(datei, titel, streamer, spiel=spiel, geplant=planbare_zeit(publish_at))


def tiktok_nach_youtube(up_pfad, datei, titel, streamer, publish_at="", spiel="",
                        lauf_test=False, gestoppt=""):
    """TikTok-Schritt direkt nach einem erfolgreichen YouTube-Upload.

    Schreibt vor dem Post "tiktok_status": "laeuft" in die Upload-Datei und pusht sie; klappt
    der Push nicht, wird nicht gepostet. Steht schon "laeuft" oder "fertig" drin, wird nie
    erneut gepostet. Gibt ein dict mit tiktok_status, tiktok_id, grund, stoppt und
    datei_geaendert zurueck. Der Aufrufer schreibt das Gruppen-Ergebnis und committet es.
    """
    out = {"tiktok_status": "uebersprungen", "tiktok_id": None, "grund": "",
           "stoppt": "", "datei_geaendert": False}
    if lauf_test or stand.testlauf():
        print("würde zu TikTok hochladen (Testlauf)")
        out["grund"] = "Testlauf"
        return out
    if not tiktok.aktiv():
        print("TikTok uebersprungen: TIKTOK_AKTIV=false")
        out["grund"] = "TIKTOK_AKTIV=false"
        return out
    if not os.environ.get("ZERNIO_API_KEY", "").strip():
        print("TikTok uebersprungen: ZERNIO_API_KEY fehlt")
        out["grund"] = "ZERNIO_API_KEY fehlt"
        return out
    if gestoppt:
        print(f"TikTok uebersprungen: Gruppe nach {gestoppt} gestoppt")
        out["grund"] = f"nach {gestoppt} uebersprungen"
        return out

    d = stand.read_json(up_pfad, None)
    if not isinstance(d, dict):
        d = {}
    vorhanden = str(d.get("tiktok_status") or "")
    if vorhanden == "fertig":
        print(f"TikTok schon fertig ({d.get('tiktok_post_id')}), wird nicht erneut gepostet")
        out.update(tiktok_status="fertig", tiktok_id=d.get("tiktok_post_id"))
        return out
    if vorhanden == "laeuft":
        print("TikTok steht auf laeuft: Ausgang unklar, kein zweiter Versuch")
        out.update(tiktok_status="laeuft")
        return out
    if vorhanden:
        print(f"TikTok hat schon Status {vorhanden}, wird nicht erneut gepostet")
        out.update(tiktok_status=vorhanden, tiktok_id=d.get("tiktok_post_id"))
        return out

    d["tiktok_status"] = "laeuft"
    stand.write_json(up_pfad, d)
    if not stand.commit_push([up_pfad], f"TikTok vormerken: {d.get('streamer', '?')} {d.get('clip', '?')}"):
        print("Stand (TikTok laeuft) konnte nicht gepusht werden, kein TikTok-Post.")
        d.pop("tiktok_status", None)
        stand.write_json(up_pfad, d)
        out.update(tiktok_status="fehler", grund="Stand (laeuft) konnte nicht gepusht werden, kein TikTok-Post")
        return out

    status, post_id, fehler = tiktok_upload(datei, titel, streamer, publish_at, spiel=spiel)
    if status == stand.STATUS_HOCHGELADEN:
        d["tiktok_status"] = "fertig"
        d["tiktok_post_id"] = post_id
        stand.write_json(up_pfad, d)
        print("TikTok hochgeladen:", titel, post_id)
        out.update(tiktok_status="fertig", tiktok_id=post_id, datei_geaendert=True)
    elif status == "unklar":
        # Ausgang unklar: "laeuft" bleibt stehen, kein zweiter Versuch.
        print("TikTok unklar, laeuft bleibt stehen, kein zweiter Versuch:", fehler)
        out.update(tiktok_status="unklar", grund=fehler)
    else:
        d["tiktok_status"] = status
        stand.write_json(up_pfad, d)
        print(f"TikTok {status}: {titel} {fehler}")
        out.update(tiktok_status=status, grund=fehler, datei_geaendert=True,
                   stoppt=status if status in ("auth", "quota") else "")
    return out


def gruppe(datei):
    eintraege = stand.read_json(datei, [])
    if not isinstance(eintraege, list):
        print(f"{datei} ist keine Liste, nichts zu tun.")
        eintraege = []
    lauf_test = stand.testlauf()
    nr = os.environ.get("GRUPPE_NR", "?")
    ergebnis = {
        "workflow_run": os.environ.get("GITHUB_RUN_ID", "lokal"),
        "attempt": int(os.environ.get("GITHUB_RUN_ATTEMPT", "1") or 1),
        "gruppe": nr,
        "testlauf": lauf_test,
        "clips": [],
    }
    grund_stopp = ""
    tiktok_stopp = ""  # auth/quota bei TikTok: fuer den Rest der Gruppe ueberspringen
    ergebnis_pfad = os.path.join(
        stand.GRUPPEN_DIR, f"{ergebnis['workflow_run']}_{ergebnis['attempt']}_{nr}.json"
    )

    def merken(res, mit_commit=True):
        """Ergebnis anhaengen. Im Testlauf wird nichts geschrieben."""
        ergebnis["clips"].append(res)
        if lauf_test:
            return
        stand.write_json(ergebnis_pfad, ergebnis)
        if mit_commit:
            stand.commit_push([ergebnis_pfad], f"Ergebnis Gruppe {nr}: {res.get('clip', '?')}")

    for e in eintraege:
        if not isinstance(e, dict):
            continue
        run_id = str(e.get("run_id") or "")
        clip = str(e.get("clip") or "")
        streamer = e.get("streamer") or ""
        vod_id = str(e.get("vod_id") or "")
        vod_url = e.get("vod_url") or (f"https://www.twitch.tv/videos/{vod_id}" if vod_id else "")
        publish_at = str(e.get("publish_at") or "")  # Slot-Zeit aus auswahl.json
        if not run_id or not clip:
            continue
        base = os.path.join("clips", run_id, clip)
        print(f"\n=== {streamer}: {clip} (Lauf {run_id}) ===")

        def ergebnis_eintrag(status, titel, untertitel=False, video_id=None, grund=""):
            return {"run_id": run_id, "clip": clip, "streamer": streamer, "titel": titel,
                    "status": status, "untertitel": bool(untertitel), "video_id": video_id,
                    "grund": grund}

        # Vor jedem Rendern den neuesten Stand holen und pruefen, ob YouTube das Upload-Limit
        # gemeldet hat. Dann wird nichts gerendert: der Lauf bleibt pending.
        if not stand.git_pull():
            print("git pull fehlgeschlagen, pruefe das Upload-Limit am lokalen Stand.")
        gesperrt = stand.upload_limit_grund()
        if gesperrt:
            print("Upload-Limit aktiv, Gruppe hoert auf:", gesperrt)
            grund_stopp = gesperrt
            break

        # Kontingent vor jedem Clip neu pruefen: parallele Gruppen und mehrere Laeufe sehen sonst
        # denselben freien Platz und schieben zusammen mehr Uploads raus, als YouTube erlaubt.
        # Dann wird gar nicht erst gerendert, der Lauf bleibt pending.
        belegt, _ = quota_rest()
        if belegt >= MAX_UPLOADS:
            grund_stopp = (f"Kontingent erschoepft: {belegt} von {MAX_UPLOADS} Uploads in den "
                           f"letzten {KONTINGENT_STUNDEN} h")
            print(grund_stopp + ", Gruppe hoert auf.")
            break

        meta, grund = read_meta(base)
        if grund:
            print(f"wird nicht hochgeladen ({grund}): {base}")
            merken(ergebnis_eintrag(stand.STATUS_FEHLER, "", grund=grund))
            continue
        titel = title_of(base, meta)
        # NAME.json ist review.json aus auto_clips.yml (plus signale); review_clips.py schreibt
        # "sprache" hinein. Fehlt sie, ist sie leer oder "unbekannt", bleibt FINAL_WHISPER_LANG
        # leer: finalize.py laesst Whisper dann die Sprache selbst erkennen (statt "de").
        sprache = erkannter_code(meta.get("sprache"))
        if not sprache:
            print("Keine Sprache in NAME.json (aus review.json), Whisper erkennt sie selbst.")

        up_pfad = os.path.join(stand.UPLOADS_DIR, f"{run_id}_{clip}.json")
        vorhanden = stand.read_json(up_pfad, None)
        if isinstance(vorhanden, dict):
            if vorhanden.get("status") == stand.STATUS_FERTIG:
                print(f"schon hochgeladen (YouTube {vorhanden.get('video_id')}), wird uebersprungen")
                res_alt = ergebnis_eintrag(stand.STATUS_HOCHGELADEN, titel,
                                           vorhanden.get("untertitel"),
                                           vorhanden.get("video_id"), "war schon fertig")
                # Kein Nachholen fuer alte Clips: nur den gespeicherten TikTok-Stand melden.
                res_alt["tiktok_status"] = vorhanden.get("tiktok_status") or "uebersprungen"
                res_alt["tiktok_id"] = vorhanden.get("tiktok_post_id")
                merken(res_alt)
            else:
                print("Stand sagt laeuft: unklarer Upload, wird nicht wiederholt")
                merken(ergebnis_eintrag(stand.STATUS_UNKLAR, titel, vorhanden.get("untertitel"),
                                        grund="laeuft-Datei war schon da"))
            continue

        datei, untertitel = base + ".mp4", False
        src, face, final = base + "_src.mp4", base + "_facecam.json", base + "_final.mp4"
        # Intro-Test: feste Haelfte mit Intro, die andere ohne (steht in auswahl.json; fehlt das
        # Feld, entscheidet der Hash). Der Hook-Text und das erkannte Spiel kommen aus NAME.json
        # (= review.json).
        mit_intro = e.get("intro")
        if not isinstance(mit_intro, bool):
            mit_intro = intro_gewuenscht(run_id, clip)
        spiel = str(meta.get("spiel") or "").strip()
        hook_text = str(meta.get("hook_text") or "").strip()
        if not os.path.exists(src):
            print(f"Keine Quelldatei fuer die Endfassung ({src}), nehme den Clip ohne Untertitel.")
        else:
            print(f"Endfassung: {titel} (Sprache {sprache or 'automatisch'}, "
                  f"{'mit' if mit_intro else 'ohne'} Intro)")
            env = dict(os.environ)
            env["FINAL_WHISPER_LANG"] = sprache
            # Hook-Text und Hoehepunkt aus NAME.json (= review.json): daraus baut finalize.py das
            # Intro (2 s vom Hoehepunkt mit weissem Kasten). Fehlt der Hook-Text, nimmt intro.py
            # den Titel; fehlt der Hoehepunkt, beginnt das Intro am Clippanfang.
            env["FINAL_HOOK_TEXT"] = hook_text
            env["FINAL_TITLE"] = titel
            env["FINAL_INTRO_PEAK"] = str(meta.get("intro_start") or "")
            # "0" schaltet das Intro ab (feste Haelfte ohne Intro).
            env["FINAL_INTRO"] = "1" if mit_intro else "0"
            # Hotwords fuer Whisper: Streamername und Spiel.
            env["FINAL_STREAMER"] = streamer
            env["FINAL_SPIEL"] = spiel
            r = subprocess.run(
                [sys.executable, os.path.join(HERE, "finalize.py"), src, face, final], env=env
            )
            if r.returncode == 0 and os.path.exists(final):
                datei, untertitel = final, True
                info = stand.read_json(os.path.splitext(final)[0] + "_info.json", {})
                if isinstance(info, dict) and "untertitel" in info:
                    untertitel = bool(info.get("untertitel"))
            else:
                print("Endfassung fehlgeschlagen, nehme den Clip ohne Untertitel:", titel)
        if not os.path.exists(datei):
            merken(ergebnis_eintrag(stand.STATUS_FEHLER, titel, untertitel, grund="Videodatei fehlt"))
            continue

        if lauf_test:
            print(f"Testlauf: wuerde hochladen ({'mit' if untertitel else 'ohne'} Untertitel), tue es nicht")
            merken(ergebnis_eintrag(stand.STATUS_GERENDERT, titel, untertitel, grund="Testlauf"))
            continue

        # Slot-Zeit: nur bei PRIVACY "public" und mindestens 10 Minuten Vorlauf wird geplant,
        # sonst geht der Clip wie bisher sofort oeffentlich raus (publish_at bleibt dann leer).
        geplant = planbare_zeit(publish_at)
        zeile = {
            "uploaded_at": None,
            "video_id": None,
            "streamer": streamer,
            "vod_url": vod_url,
            "title": titel,
            "kind": meta.get("kind") or None,
            "laenge": meta.get("laenge") or None,
            "start_abs": meta.get("start_abs"),
            "end_abs": meta.get("end_abs"),
            "untertitel": bool(untertitel),
            "privacy": PRIVACY,
            "score": float(meta.get("score", 0) or 0),
            "einzelnoten": meta.get("einzelnoten") or None,
            "signale": meta.get("signale") or None,
            "publish_at": geplant,
            "variante": varianten_name(mit_intro),
            "spiel": spiel or None,
        }
        upload_datei = dict(zeile)
        upload_datei.update({
            "status": stand.STATUS_LAEUFT,
            "datum": stand.berlin_today(),
            "youtube_id": None,
            "run_id": int(run_id),
            "clip": clip,
            "vod_id": vod_id,
        })
        stand.write_json(up_pfad, upload_datei)
        if not stand.commit_push([up_pfad], f"Upload vormerken: {streamer} {clip}"):
            print("Stand (laeuft) konnte nicht gepusht werden, es wird nicht hochgeladen.")
            merken(ergebnis_eintrag(stand.STATUS_FEHLER, titel, untertitel,
                                    grund="Stand nicht gepusht, nicht hochgeladen"), mit_commit=False)
            continue

        ziel = f", geplant fuer {geplant}" if geplant else ""
        print(f"lade hoch: {titel} ({'mit' if untertitel else 'ohne'} Untertitel){ziel}")
        status, video_id, fehler = youtube_upload(
            datei, titel, streamer, publish_at, spiel=spiel, hook_text=hook_text,
            vod_url=vod_url, start_abs=meta.get("start_abs"),
        )

        if status == stand.STATUS_HOCHGELADEN:
            upload_datei.update({
                "status": stand.STATUS_FERTIG,
                "uploaded_at": stand.iso_now(),
                "video_id": video_id,
                "youtube_id": video_id,
                "datum": stand.berlin_today(),
            })
            stand.write_json(up_pfad, upload_datei)
            link = f"https://youtu.be/{video_id}"
            print("hochgeladen:", titel, link)
            res = ergebnis_eintrag(stand.STATUS_HOCHGELADEN, titel, untertitel, video_id)
            res["zeile"] = stand.row_of(upload_datei)
            res["tiktok_status"] = "uebersprungen"
            res["tiktok_id"] = None
            ergebnis["clips"].append(res)
            stand.write_json(ergebnis_pfad, ergebnis)
            if not stand.commit_push([up_pfad, ergebnis_pfad], f"Upload fertig: {streamer} {clip}"):
                print("WARNUNG: Status fertig konnte nicht gepusht werden.")
            # TikTok nur direkt nach erfolgreichem YouTube-Upload. Jeder Fehler hier bleibt
            # folgenlos fuer YouTube-Status, clip_zustand, uploads.jsonl und die Gruppe.
            try:
                tr = tiktok_nach_youtube(up_pfad, datei, titel, streamer, publish_at,
                                         spiel=spiel, lauf_test=lauf_test, gestoppt=tiktok_stopp)
                res["tiktok_status"] = tr.get("tiktok_status", "uebersprungen")
                res["tiktok_id"] = tr.get("tiktok_id")
                if tr.get("stoppt"):
                    tiktok_stopp = tr["stoppt"]
                if tr.get("datei_geaendert") or res["tiktok_status"] != "uebersprungen" or res["tiktok_id"] is not None:
                    stand.write_json(ergebnis_pfad, ergebnis)
                    pfade = [ergebnis_pfad] + ([up_pfad] if tr.get("datei_geaendert") else [])
                    if not stand.commit_push(pfade, f"TikTok {res['tiktok_status']}: {streamer} {clip}"):
                        print("WARNUNG: TikTok-Ergebnis konnte nicht gepusht werden.")
            except Exception as e:  # noqa: BLE001 - TikTok darf YouTube und die Gruppe nie stoeren
                print("TikTok fehlgeschlagen (YouTube unberuehrt):", stand.kurz(e, 300))
                res["tiktok_status"] = "unklar"
                res["tiktok_id"] = None
                try:
                    stand.write_json(ergebnis_pfad, ergebnis)
                    stand.commit_push([ergebnis_pfad], f"TikTok unklar: {streamer} {clip}")
                except Exception as e2:  # noqa: BLE001
                    print("TikTok-Ergebnis konnte nicht geschrieben werden:", stand.kurz(e2, 200))
        elif status == stand.STATUS_ABGELEHNT:
            print("Upload abgelehnt:", titel, fehler)
            if os.path.exists(up_pfad):
                os.remove(up_pfad)
            ergebnis["clips"].append(ergebnis_eintrag(stand.STATUS_ABGELEHNT, titel, untertitel, grund=fehler))
            stand.write_json(ergebnis_pfad, ergebnis)
            stand.commit_push([up_pfad, ergebnis_pfad], f"Upload abgelehnt: {streamer} {clip}")
        elif status in ("quota", "auth"):
            print("Upload nicht moeglich, Gruppe hoert auf:", status, fehler)
            if os.path.exists(up_pfad):
                os.remove(up_pfad)
            ergebnis["clips"].append(ergebnis_eintrag(stand.STATUS_FEHLER, titel, untertitel,
                                                     grund=f"{status}: {fehler}"))
            stand.write_json(ergebnis_pfad, ergebnis)
            pfade = [up_pfad, ergebnis_pfad]
            # Zeitstempel nur bei uploadLimitExceeded/quotaExceeded, fuer alle Gruppen und die
            # Auswahl: bis zur naechsten Mitternacht Pacific Time kein Rendern und kein Upload.
            # Ein reines Rate-Limit ist kurzlebig und sperrt nicht.
            if status == "quota" and fehler.lower().startswith("uploadlimitexceeded"):
                pfade.append(stand.upload_limit_setzen(f"{streamer} {clip}: {fehler}"))
            stand.commit_push(pfade, f"Upload gestoppt: {streamer} {clip}")
            break
        else:
            print("Unklar, ob der Upload ankam. laeuft bleibt stehen, kein zweiter Versuch:", fehler)
            merken(ergebnis_eintrag(stand.STATUS_UNKLAR, titel, untertitel, grund=fehler), mit_commit=False)
            stand.commit_push([ergebnis_pfad], f"Upload unklar: {streamer} {clip}")

    summ = [f"## Gruppe {nr}", ""]
    if lauf_test:
        summ.append("**Testlauf**: nichts hochgeladen, nichts am Stand geaendert.")
        summ.append("")
    if grund_stopp:
        summ.append(f"**Gestoppt**: {grund_stopp} (Lauf bleibt pending).")
        summ.append("")
    for c in ergebnis["clips"]:
        extra = ""
        if c.get("status") == stand.STATUS_HOCHGELADEN:
            extra = f" - https://youtu.be/{c['video_id']}"
            if not c.get("untertitel"):
                extra += " (ohne Untertitel)"
        elif c.get("grund"):
            extra = f" - {c['grund']}"
        summ.append(f"- **{c.get('status')}** {c.get('streamer')}: \"{c.get('titel')}\"{extra}")
    if not ergebnis["clips"]:
        summ.append("Keine Clips in dieser Gruppe.")
    stand.summary("\n".join(summ))
    return 0


def main(argv):
    if not argv or argv[0] not in ("auswahl", "gruppe"):
        print(__doc__)
        return 2
    if argv[0] == "auswahl":
        return auswahl()
    datei = argv[1] if len(argv) > 1 else "gruppe.json"
    return gruppe(datei)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
