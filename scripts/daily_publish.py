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
  hoechstens 5 Gruppen verteilt (je hoechstens 10).   Die Upload-Zeit wird hier EINMAL fuer alle
  Gewinner vergeben (nach Rang, siehe SLOT_ZEITEN bzw. SLOT_STUNDEN) und steht als "publish_at" in jedem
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
  bei Fehler Rueckfall auf den Clip ohne Untertitel) und laedt ihn sofort hoch. Titel und
  Titel und Hashtags: Titel ist "<Anzeigename>: <Situation>" (reiner Text hoechstens 60 Zeichen,
  ohne Hashtags). Die Hashtags (#Anzeigename, #SpielOderEvent wenn bekannt, Situations-Tag aus
  fester Liste) stehen nur in der Beschreibung, nicht im Titel; generische Hashtags fliegen raus.
  Die Beschreibung beginnt mit "<Anzeigename> <Situation> in <Spiel/Event> – Twitch Clip", danach
  der ganze Stream mit Sprungmarke aus start_abs und der Kanal, am Ende die Hashtags.
  API-Tags: Anzeigename, Spiel/Event, Situations-Tag, Twitch, Clip.
  Pro Tag hoechstens NORMAL_MAX_UPLOADS (Standard 9) normale Clips; das taegliche Ranking
  (scripts/ranking.py) ist der 10. Upload. Am Montag kommt das woechentliche Longform-Video
  (scripts/longform.py, 14:00 Europe/Berlin) dazu, deshalb waehlt der Code montags hoechstens 8
  normale Clips (MAX_UPLOADS bleibt 10 als Gesamtgrenze, normale_clips_max berechnet den Rest).
  Fuer weitere Kanaele gilt dieselbe Gesamtgrenze MAX_UPLOADS (10) pro Tag, ohne Ranking und
  Longform; die Slots sind fuer alle Kanaele gleich (Standard 14 Uhr 4, 16 Uhr 3, 18 Uhr 3 =
  10 Plaetze pro Tag), damit jeder Kanal bis zu 10 Videos am Tag hochladen kann.
  Montags reserviert der 14-Uhr-Slot 14:00 fuer das Longform; normale Clips starten dort ab 14:01
  im ueblichen Minutenabstand.
  Die Haelfte der Clips bekommt ein Intro, die andere nicht (fest per Hash aus Lauf und Clipname).
  Fuer Clips mit Intro waehlt finalize.py per LOOP_ANTEIL (Standard 0,5, Hash der Clip-ID) zwischen
  Loop-Intro und klassischem Intro; _info.json nennt intro_modus ("loop", "klassisch", "kein"),
  passend zu dem, was wirklich im Video steckt. Die Variante ist "v4-loop", "v4-klassisch"
  bzw. "v4-ohne-intro" (Grundkennung VARIANTE) und bekommt zusaetzlich "-schnitt" wenn
  Leerlauf-Schnitte angewendet wurden, sonst "-ohne-schnitt". Pro Upload werden
  intro_angefordert, intro_gebaut, intro_modus, intro_fehler, peak_start, intro_start, vorlauf_s,
  nachlauf_s, hook_text, titel_roh, anzeigename, spiel, event, situations_tag, kind,
  transkript_anfang sowie schnitte, laenge_vor_schnitt und laenge_nach_schnitt gespeichert.
  Fuer das Ranking wird der volle Hauptteil (<clip>_haupt.mp4) als Workflow-Artefakt gesichert
  (Name in der Upload-Datei: haupt_artefakt, render_run_id); der Ranking-Job holt ihn von dort.
  Vor jedem Rendern wird git pull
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
  finalize.py das Intro (2,5 s im Box-Layout) und die Ueberschrift oben; ohne Hook-Text steht der
  Titel als Ueberschrift oben.
  data/uploads.jsonl schreibt nur der Job abschluss.
  TikTok: Direkt nach einem erfolgreichen YouTube-Upload (Status fertig) geht dieselbe Endfassung
  zusaetzlich ueber Zernio auf TikTok (tiktok.py), mit demselben Titel.
  Auf TikTok gehen nur die besten Clips des Tages: je Kanal und Veroeffentlichungstag (Europe/
  Berlin) hoechstens TIKTOK_MAX_PRO_TAG (Standard 2) Clips, in der Rangfolge der Auswahl (bester
  zuerst). Der Rest bekommt "tiktok": false im Gruppen-Eintrag und wird fuer TikTok uebersprungen
  (tiktok_status "uebersprungen"), nie nachgeholt. Die TikTok-Uhrzeiten sind fest (TIKTOK_ZEITEN,
  Standard "14:07,18:37", Europe/Berlin): der 1. TikTok-Clip des Tages geht um die 1. Uhrzeit
  raus, der 2. um die 2.; Gruppen-Eintrag "tiktok_zeit" traegt die Zeit als UTC-ISO. Gibt es
  fuer den Index keine feste Uhrzeit, gilt die YouTube-Slot-Zeit. Zusaetzlich prueft
  tiktok_nach_youtube vor dem Post, wie viele TikTok-Posts der Kanal an dem Tag schon hat
  (data/uploads/, data/ranking/, inklusive geplanter Clips mit tiktok_geplant); ist das Limit
  erreicht, wird uebersprungen.
  Vorher wird "tiktok_status": "laeuft" in die Upload-Datei geschrieben und gepusht; klappt der
  Push nicht, wird nicht gepostet. Danach "tiktok_status": "fertig" und "tiktok_post_id".
  Steht schon laeuft oder fertig drin, wird nie erneut gepostet. TikTok-Fehler aendern nie den
  YouTube-Status. TIKTOK_AKTIV=false oder fehlendes ZERNIO_API_KEY ueberspringen TikTok.

Kanaele: kanaele.json ordnet Streamer einem Kanal zu (Standard "haupt"; weitere z. B.
          "astreamer"). Jeder Kanal hat eigene YouTube-Zugangsdaten, eigene TikTok-Account-ID,
          eigenes Tageskontingent und eigene Slots, aber dieselben Regeln; das Upload-Limit ist
          fuer alle Kanaele gemeinsam (data/upload_limit.json, siehe stand.py).
          Fehlt die Zuordnung, gilt der Standardkanal (wie vorher ein Kanal).

Secrets als Umgebungsvariablen: YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, GEMINI_API_KEY,
          ZERNIO_API_KEY (optional fuer TikTok; fehlt er, wird TikTok uebersprungen).
          Fuer weitere Kanaele die in kanaele.json genannten Variablen (z. B. YT2_CLIENT_ID,
          YT2_CLIENT_SECRET, YT2_REFRESH_TOKEN, ZERNIO_TIKTOK_ACCOUNT_ID_2).
Upload-Pause: data/upload_pause.txt enthaelt Pausentage (YYYY-MM-DD, Europe/Berlin, ein Datum
          pro Zeile, # = Kommentar). An einem Pausentag wird nichts ausgewaehlt, gerendert oder
          hochgeladen (auch Ranking/Longform/TikTok nicht) und kein Slot auf den Tag gelegt.
          TikTok-Pause: data/tiktok_pause.txt hat dieselbe Form und sperrt nur TikTok. YouTube,
          Ranking und Longform laufen an diesen Tagen weiter; der TikTok-Schritt wird wie bei
          TIKTOK_AKTIV=false uebersprungen (tiktok_status bleibt "uebersprungen") und nie
          nachgeholt.
Optional: MAX_UPLOADS (Standard 10, Gesamtgrenze), NORMAL_MAX_UPLOADS (Standard 9 fuer normale
          Clips pro Tag), MAX_PER_STREAMER (Standard 3),
          TIKTOK_AKTIV (Standard "true"; "false" schaltet TikTok ab),
          TIKTOK_MAX_PRO_TAG (Standard 2; hoechstens so viele TikTok-Posts pro Kanal und Tag),
          TIKTOK_PRIVACY (Standard "public"; "privat" wird zu SELF_ONLY),
          ZERNIO_TIKTOK_ACCOUNT_ID (nur bei mehreren TikTok-Accounts in Zernio noetig),
          PRIVACY (Standard public),
          SLOT_ZEITEN (Europe/Berlin, HH:MM, kommagetrennt, z. B. "14:07,14:41,..."): feste
          Upload-Zeiten fuer die Gewinner, je Zeit ein Clip, bester Clip zuerst (20:03 gehoert
          dem Ranking und steht nicht in der Liste). Ist SLOT_ZEITEN leer, gilt die alte Logik
          mit SLOT_STUNDEN/SLOT_KAPAZITAET/SLOT_VERSATZ_MIN.
          TIKTOK_ZEITEN (Standard "14:07,18:37", Europe/Berlin): feste TikTok-Uhrzeiten fuer den
          1. und 2. TikTok-Clip des Tages (Reihenfolge wie angegeben).
          SLOT_STUNDEN (Standard "14,16,18", Europe/Berlin): Uhrzeiten der Upload-Slots fuer die
          Gewinner (nur wenn SLOT_ZEITEN leer ist).
          SLOT_KAPAZITAET (Standard "4,3,3", kommagetrennt in derselben Reihenfolge wie
          SLOT_STUNDEN): hoechstens so viele Clips je Slot. Fehlende oder unbrauchbare Werte
          bekommen 1, mit einer Warnung im Log. Ein Platz, der weniger als 20 Minuten in der
          Zukunft liegt oder laut data/uploads/ schon belegt ist, gilt als vorbei (dann der
          naechste, notfalls am Folgetag); ist ein Slot voll, geht es zum naechsten Slot.
          SLOT_VERSATZ_MIN (Standard 1): jeder weitere Clip im selben Slot rueckt um so viele
          Minuten weiter (18:00, 18:01, 18:02, ...). Unbrauchbare Werte (keine ganze Zahl, kleiner
          als 0) bekommen 1, mit einer Warnung im Log.
          VARIANTE (Standard "v4"): Grundkennung der Fassung. Dazu kommt der Intro-Modus
          ("-loop", "-klassisch" oder "-ohne-intro") und "-schnitt" bzw. "-ohne-schnitt". Der
          Wert landet in der Upload-Datei und in der Zeile fuer data/uploads.jsonl.
          LOOP_ANTEIL (Standard "0.5"): Anteil der Clips mit Intro, die ein Loop-Intro bekommen
          (stabile Zufallsentscheidung per Hash der Clip-ID, siehe finalize.py).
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

import kanaele
import stand
import tiktok
import anzeigenamen
import titel as titel_regeln
from pruefstatus import ALLE as PRUEFSTATUS_WERTE, BESTANDEN, NICHT_GEPRUEFT
from sprachen import erkannter_code

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_UPLOADS = int(os.environ.get("MAX_UPLOADS", "10"))
NORMAL_MAX_UPLOADS = int(os.environ.get("NORMAL_MAX_UPLOADS", "9"))
MAX_PER = int(os.environ.get("MAX_PER_STREAMER", "3"))
PRIVACY = os.environ.get("PRIVACY", "public")
VARIANTE = os.environ.get("VARIANTE", "v4").strip() or "v4"
# Longform-Slot: jeden Montag 14:00 Europe/Berlin. Er zaehlt als ein Upload des Tages und
# reserviert an Montagen 14:00, damit normale Clips sich nicht mit ihm ueberschneiden.
LONGFORM_WOCHENTAG = 0         # date.weekday(): 0 = Montag
LONGFORM_SLOT_STUNDE = 14
LONGFORM_SLOT_MINUTE = 0
RANKING_UPLOADS_PRO_TAG = 1
LONGFORM_UPLOADS_PRO_TAG = 1
# Feste Upload-Zeiten (Europe/Berlin, HH:MM, kommagetrennt): je Zeit ein Clip. Ist SLOT_ZEITEN
# gesetzt und enthaelt brauchbare Werte, gilt diese Liste und SLOT_STUNDEN/SLOT_KAPAZITAET/
# SLOT_VERSATZ_MIN werden nicht benutzt. Ist SLOT_ZEITEN leer, gilt die alte Stunden-Logik.
SLOT_ZEITEN = os.environ.get("SLOT_ZEITEN", "")
SLOT_STUNDEN = os.environ.get("SLOT_STUNDEN", "14,16,18")
SLOT_KAPAZITAET = os.environ.get("SLOT_KAPAZITAET", "4,3,3")
SLOT_KAPAZITAET_STANDARD = 1  # gilt fuer fehlende oder unbrauchbare Kapazitaets-Werte
SLOT_VERSATZ_MIN = os.environ.get("SLOT_VERSATZ_MIN", "1")
SLOT_VERSATZ_STANDARD = 1  # gilt fuer fehlende oder unbrauchbare Versatz-Werte
SLOT_VORLAUF_MIN = 20   # ein Clip-Termin muss so weit vorn liegen, sonst ist der Platz vorbei
# YouTube zaehlt Uploads ueber 24 Stunden, nicht pro Kalendertag: ein Clip von gestern Abend
# belegt das Kontingent heute noch.
KONTINGENT_STUNDEN = 24
PUBLISH_VORLAUF_MIN = 10  # weniger Vorlauf beim Upload = sofort oeffentlich statt geplant
YT_TITLE_MAX = 100  # laenger darf ein YouTube-Titel nicht sein
INTRO_LEN = 2.5  # so lang ist das Intro vor dem Hauptteil (nur fuer vorlauf_s)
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
    """Ein brauchbarer YouTube-Hashtag aus Anzeigename, Spiel/Event oder Tag, oder "".

    YouTube erlaubt in Hashtags keine Leerzeichen und keine Sonderzeichen. Aus "Montana Black"
    wird deshalb "#MontanaBlack", aus "GTA V" wird "#GTAV".
    """
    return titel_regeln.hashtag(wert)


def youtube_titel(titel, anzeigename="", spiel="", situations_tag=""):
    """Titel fuer YouTube: "<Anzeigename>: <Situation>" ohne Hashtags, hoechstens 60 Zeichen.

    Vorhandene (auch generische) Hashtags fliegen raus. Die Hashtags fuer die Beschreibung
    (Anzeigename, Spiel/Event wenn bekannt, Situations-Tag wenn einer passt) kommen aus
    titel_regeln.titel_mit_tags und stehen nicht im Titel.
    """
    _text, voll, _tags = titel_regeln.titel_mit_tags(
        titel, anzeigename=anzeigename, spiel_oder_event=spiel, situation_tag=situations_tag
    )
    return voll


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


def beschreibung(hook_text, anzeigename, situation="", spiel_event="", vod_url="", start_abs=None,
                 tags=None, login=""):
    """Beschreibung fuer YouTube mit Suchbegriffen in der ersten Zeile.

    Format:
      <Anzeigename> <Situation> in <Spiel/Event> – Twitch Clip

      Ganzer Stream: {vod_url}?t={marke}   (aus start_abs)
      Kanal: twitch.tv/{login}

      #Anzeigename #SpielOderEvent #SituationsTag   (nur in der Beschreibung, nicht im Titel)

    hook_text bleibt im Aufruf, steht aber nicht mehr in der Beschreibung. Fehlende Werte lassen
    die Zeile bzw. den Hashtag weg.
    """
    anzeigename = str(anzeigename or "").strip()
    situation = str(situation or "").strip()
    spiel_event = str(spiel_event or "").strip()
    login = str(login or "").strip() or anzeigename
    bloecke = [titel_regeln.suchsatz(anzeigename, situation, spiel_event)]

    zeilen = []
    url = str(vod_url or "").strip()
    if url:
        marke = zeitmarke(start_abs)
        zeilen.append(f"Ganzer Stream: {url}" + (f"?t={marke}" if marke else ""))
    if login:
        zeilen.append(f"Kanal: twitch.tv/{login}")
    if zeilen:
        bloecke.append("\n".join(zeilen))

    if tags is None:
        tags = titel_regeln.tags_fuer(anzeigename, spiel_event)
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


def varianten_name(mit_intro, intro_modus="kein", geschnitten=False):
    """Kennung der Fassung: "<VARIANTE>-loop|klassisch|ohne-intro" plus Schnitt-Status.

    "-schnitt" steht dafuer, dass Leerlauf-Schnitte wirklich angewendet wurden, "-ohne-schnitt"
    fuer Clips ohne Schnitte (oder mit abgeschaltetem SCHNITT).
    """
    if mit_intro:
        modus = intro_modus if intro_modus in ("loop", "klassisch") else "klassisch"
    else:
        modus = "ohne-intro"
    return f"{VARIANTE}-{modus}-{'schnitt' if geschnitten else 'ohne-schnitt'}"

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
    return sorted(out) or [14, 16, 18]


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


def belegte_slots(jetzt, kanal=None):
    """(Tag, Stunde) -> was laut data/uploads/ in der Zukunft schon belegt ist.

    Mit kanal zaehlen nur Uploads dieses Kanals: jeder YouTube-Kanal hat seine eigenen Slots
    (14:00 auf Kanal 1 und 14:00 auf Kanal 2 sind kein Konflikt).

    Belegt heisst: eine Upload-Datei mit Status "laeuft" oder "fertig" hat dort schon ein
    publish_at in der Zukunft. Solche Uploads zaehlen mit ihrer Anzahl gegen die Kapazitaet ihres
    Slots, damit ein spaeterer Auswahl-Lauf am selben Tag nicht dieselbe Zeit doppelt vergibt und
    den Slot nicht ueberfuellt. Die Zuordnung zum Slot geht allein ueber Datum und Stunde in
    Europe/Berlin: 18:02 gehoert zum Slot 18 Uhr, und ein alter Termin mit 12-Minuten-Versatz
    (18:12, 18:24) genauso.

    Rueckgabe: (Tag, Stunde) -> {"anzahl": n, "zeiten": {"HH:MM", ...}}.
    """
    belegt = {}
    for d in stand.upload_files():
        if d.get("status") not in (stand.STATUS_LAEUFT, stand.STATUS_FERTIG):
            continue
        if kanal is not None and kanaele.kanal_fuer_eintrag(d) != kanal:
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


def slot_uhrzeiten():
    """Feste Slot-Uhrzeiten (Europe/Berlin) aus SLOT_ZEITEN als Liste (Stunde, Minute).

    Ein Wert pro Durchgang im Format HH:MM (z. B. "14:07"), ein Clip je Zeit. Unbrauchbare
    Werte fallen mit einer Warnung weg. Ist SLOT_ZEITEN leer, ist die Liste leer und es gilt
    die alte Stunden-Logik (SLOT_STUNDEN, SLOT_KAPAZITAET, SLOT_VERSATZ_MIN).
    """
    out = []
    for teil in str(SLOT_ZEITEN).split(","):
        s = teil.strip()
        if not s:
            continue
        stunde_s, _, minute_s = s.partition(":")
        try:
            stunde, minute = int(stunde_s), int(minute_s)
        except ValueError:
            stunde, minute = -1, -1
        if not (0 <= stunde <= 23 and 0 <= minute <= 59):
            print(f"WARNUNG: SLOT_ZEITEN-Wert {s!r} ist keine Uhrzeit HH:MM, wird ignoriert.")
            continue
        if (stunde, minute) not in out:
            out.append((stunde, minute))
    return sorted(out)


def belegte_zeiten(jetzt, kanal=None):
    """(Tag, "HH:MM")-Menge der Slots, die laut data/uploads/ in der Zukunft belegt sind.

    Fuer feste Uhrzeiten aus SLOT_ZEITEN: jeder Upload mit Status laeuft oder fertig und
    publish_at in der Zukunft (Europe/Berlin) belegt seinen Platz (Tag und Uhrzeit auf die
    Minute). Mit kanal zaehlen nur Uploads dieses Kanals.
    """
    belegt = set()
    for d in stand.upload_files():
        if d.get("status") not in (stand.STATUS_LAEUFT, stand.STATUS_FERTIG):
            continue
        if kanal is not None and kanaele.kanal_fuer_eintrag(d) != kanal:
            continue
        zeit = stand.parse_iso(d.get("publish_at"))
        if not zeit or zeit <= jetzt:
            continue
        berlin = zeit.astimezone(stand.BERLIN)
        belegt.add((berlin.date().isoformat(), berlin.strftime("%H:%M")))
    return belegt


def _slot_zeiten_fest(anzahl, uhrzeiten, jetzt, kanal):
    """publish_at fuer feste Uhrzeiten (SLOT_ZEITEN): je Zeit ein Clip, fruehester freier Platz.

    Belegte Zeiten (data/uploads/, kuenftige Uploads) und Zeiten weniger als SLOT_VORLAUF_MIN
    Minuten in der Zukunft sind vorbei; Pausentage (data/upload_pause.txt) werden uebersprungen.
    """
    fruehstens = jetzt + timedelta(minutes=SLOT_VORLAUF_MIN)
    belegt = belegte_zeiten(jetzt, kanal)
    zeiten, tag = [], jetzt.astimezone(stand.BERLIN).date()
    for _ in range(30):  # genug Tage im Voraus, auch fuer viele Clips
        if stand.pause_grund(tag.isoformat()):  # Pausentag: kein Slot an diesem Tag
            tag += timedelta(days=1)
            continue
        for stunde, minute in uhrzeiten:
            zeit = datetime(tag.year, tag.month, tag.day, stunde, minute, tzinfo=stand.BERLIN)
            if zeit < fruehstens or (tag.isoformat(), zeit.strftime("%H:%M")) in belegt:
                continue
            if len(zeiten) >= anzahl:
                return zeiten
            zeiten.append(stand.iso_utc(zeit))
        tag += timedelta(days=1)
    return zeiten


def normale_clips_max(jetzt=None, kanal=None):
    """So viele normale Clips darf veroeffentlichen heute hoechstens auswaehlen.

    Fuer alle Kanaele gleich: Gesamtgrenze MAX_UPLOADS (Standard 10) minus Ranking (1) und am
    Montag minus Longform (1): montags also 8, sonst 9, hoechstens NORMAL_MAX_UPLOADS.
    Das wird im Code berechnet, nicht von Hand in der Workflow-Datei gesetzt. Jeder Kanal hat
    sein eigenes Ranking und sein eigenes Longform, deshalb gilt die Rechnung ueberall gleich.
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    tag = jetzt.astimezone(stand.BERLIN).date()
    extra = RANKING_UPLOADS_PRO_TAG
    if tag.weekday() == LONGFORM_WOCHENTAG:
        extra += LONGFORM_UPLOADS_PRO_TAG
    return max(0, min(NORMAL_MAX_UPLOADS, MAX_UPLOADS - extra))


def _longform_slot_reserviert(zeit):
    """True fuer Montag 14:00 Europe/Berlin (Longform-Slot, nur fuer normale Clips gesperrt)."""
    return (zeit.weekday() == LONGFORM_WOCHENTAG
            and zeit.hour == LONGFORM_SLOT_STUNDE and zeit.minute == LONGFORM_SLOT_MINUTE)


def slot_zeiten(anzahl, jetzt=None, kanal=None):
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
    uhrzeiten = slot_uhrzeiten()
    if uhrzeiten:
        return _slot_zeiten_fest(anzahl, uhrzeiten, jetzt, kanal)
    kapazitaeten = slot_kapazitaeten()
    versatz_minuten = slot_versatz_minuten()
    belegt = belegte_slots(jetzt, kanal)
    # Montag 14:00 ist auf jedem Kanal dem Longform vorbehalten.
    montag_reserviert = True
    fruehstens = jetzt + timedelta(minutes=SLOT_VORLAUF_MIN)
    zeiten, tag = [], jetzt.astimezone(stand.BERLIN).date()
    for _ in range(30):  # genug Tage im Voraus, auch fuer viele Clips
        if stand.pause_grund(tag.isoformat()):  # Pausentag: kein Slot an diesem Tag
            tag += timedelta(days=1)
            continue
        for stunde in slot_stunden():
            basis = datetime(tag.year, tag.month, tag.day, stunde, tzinfo=stand.BERLIN)
            kapazitaet = kapazitaeten.get(stunde, SLOT_KAPAZITAET_STANDARD)
            eintrag = belegt.get((tag.isoformat(), stunde)) or {}
            schon = eintrag.get("zeiten", set())
            plaetze = kapazitaet - int(eintrag.get("anzahl", 0))  # belegte zaehlen mit
            versatz = 0
            # Am Montag ist 14:00 vom Longform belegt; normale Clips ruecken im Minutenabstand
            # dahinter (14:01, 14:02, ...). Deshalb ein paar Stellen mehr durchsuchen.
            while plaetze > 0 and versatz <= kapazitaet + 2:
                zeit = basis + timedelta(minutes=versatz_minuten * versatz)
                versatz += 1
                if zeit < fruehstens or zeit.strftime("%H:%M") in schon:
                    continue
                if montag_reserviert and _longform_slot_reserviert(zeit):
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
            streamer_login = lauf.get("streamer") or ""
            cands.append({
                "id": len(cands),
                "clip": os.path.basename(base),
                "run_id": run_id,
                "streamer": streamer_login,
                "kanal": kanaele.kanal_fuer(streamer_login),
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


def quota_rest(jetzt=None, kanal=None):
    """(Uploads in den letzten KONTINGENT_STUNDEN, davon pro Streamer).

    Zaehlt data/uploads/ (Zeit aus uploaded_at, bei Status "laeuft" aus datum) und
    data/uploads.jsonl als Absicherung, falls dort eine Zeile steht, deren Datei fehlt.
    Mit kanal zaehlen nur Uploads dieses Kanals (YouTube-Limit gilt pro Kanal).
    """
    jetzt = jetzt or datetime.now(timezone.utc)
    grenze = jetzt - timedelta(hours=KONTINGENT_STUNDEN)
    # laeuft-Dateien haben keinen Zeitstempel; sie gelten als frisch, solange ihr datum nicht
    # aelter als gestern ist.
    alt = (jetzt.astimezone(stand.BERLIN).date() - timedelta(days=1)).isoformat()
    gesehen, gesamt, pro = set(), 0, {}

    def zaehle(d):
        nonlocal gesamt
        if kanal is not None and kanaele.kanal_fuer_eintrag(d) != kanal:
            return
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
    """Wendet das restliche Tageskontingent auf eine Rangliste (Liste von ids) an.

    frei ist eine Zahl (Gesamtkontingent) oder ein dict Kanal -> freie Plaetze. Beim dict gilt
    das Kontingent fuer jeden Kanal einzeln (YouTube zaehlt pro Kanal).
    """
    pro_kanal = isinstance(frei, dict)
    out, gewaehlt, gewaehlt_pro_kanal = [], {}, {}
    for i in ids:
        if pro_kanal:
            kanal = cands[i].get("kanal") or kanaele.kanal_fuer(cands[i].get("streamer", ""))
            if int(frei.get(kanal, 0)) - gewaehlt_pro_kanal.get(kanal, 0) <= 0:
                continue
        elif len(out) >= frei:
            break
        c = cands[i]
        rest_streamer = MAX_PER - int(pro_streamer.get(c["streamer"], 0)) - int(gewaehlt.get(c["streamer"], 0))
        if rest_streamer <= 0:
            continue
        gewaehlt[c["streamer"]] = gewaehlt.get(c["streamer"], 0) + 1
        if pro_kanal:
            gewaehlt_pro_kanal[kanal] = gewaehlt_pro_kanal.get(kanal, 0) + 1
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


def zeiten_fuer_auswahl(chosen, cands, jetzt=None):
    """Slot-Zeit fuer jeden gewaehlten Clip, getrennt nach Kanal (Rueckgabe: id -> ISO-Zeit).

    Jeder Kanal hat seine eigenen Upload-Slots und sein eigenes Tageskontingent. Innerhalb
    eines Kanals bekommt der beste Clip den fruehesten freien Platz.
    """
    pro_kanal = {}
    for i in chosen:
        kanal = cands[i].get("kanal") or kanaele.kanal_fuer(cands[i].get("streamer", ""))
        pro_kanal.setdefault(kanal, []).append(i)
    zeiten = {}
    for kanal, ids in pro_kanal.items():
        slots = slot_zeiten(len(ids), jetzt=jetzt, kanal=kanal)
        for nr, i in enumerate(ids):
            zeiten[i] = slots[nr] if nr < len(slots) else None
    return zeiten


def verteile(ids, cands, zeiten=None):
    """Gewinner reihum nach Rang auf min(5, ceil(Clips/2)) Gruppen verteilen.

    Die Upload-    Zeit wird hier EINMAL fuer alle Gewinner vergeben (nach Rang, fruehester freier
    Slot zuerst), damit die parallelen Gruppen keine Zeit doppelt belegen. Sie steht als
    publish_at in jedem Eintrag, dazu der Kanal (kanal), "tiktok" (True nur fuer die besten
    Clips des Tages, je Kanal und Tag hoechstens tiktok.max_pro_tag(), siehe
    tiktok_gewaehlte_ids) und "tiktok_zeit" (die feste TikTok-Uhrzeit fuer diesen Clip als
    UTC-ISO-Zeit; leer, wenn keine feste Uhrzeit passt oder der Clip nicht auf TikTok geht).
    """
    if not ids:
        return []
    if zeiten is None:
        zeiten = zeiten_fuer_auswahl(ids, cands)
    anzahl = gruppen_anzahl(len(ids))
    # TikTok: nur die besten Clips des Tages, je Kanal und Tag hoechstens max_pro_tag().
    tiktok_plan = tiktok_gewaehlte_ids(ids, cands, zeiten)
    # Intro-Test: feste Haelfte mit Intro, die andere ohne. Die Entscheidung steht im Eintrag,
    # damit alle Gruppen sie gleich lesen.
    mit_intro = intro_verteilung([(cands[i]["run_id"], cands[i]["clip"]) for i in ids])
    gruppen = [[] for _ in range(anzahl)]
    for rang, i in enumerate(ids):
        c = cands[i]
        if isinstance(zeiten, dict):
            zeit = zeiten.get(i)
        else:
            zeit = zeiten[rang] if rang < len(zeiten) else None
        plan = tiktok_plan.get(i)
        gruppen[rang % anzahl].append({
            "run_id": int(c["run_id"]),
            "clip": c["clip"],
            "streamer": c["streamer"],
            "kanal": c.get("kanal") or kanaele.kanal_fuer(c["streamer"]),
            "vod_id": c["vod_id"],
            "vod_url": c["vod_url"],
            "publish_at": zeit,
            "intro": (str(c["run_id"]), c["clip"]) in mit_intro,
            "tiktok": plan is not None,
            "tiktok_zeit": (tiktok.tiktok_zeit_fuer(plan["tag"], plan["index"])
                            if plan else ""),
        })
    return [{"nr": nr, "clips": clips} for nr, clips in enumerate(gruppen, 1)]


def auswahl():
    # Vor der Auswahl den neuesten Stand holen: andere Gruppen koennen das Upload-Limit gesetzt
    # haben, waehrend dieser Lauf lief.
    if not stand.git_pull():
        print("git pull fehlgeschlagen, Auswahl laeuft mit dem lokalen Stand weiter.")
    pause = stand.pause_grund(None)
    if pause:
        print("Upload-Pause:", pause)
        stand.write_json(AUSWAHL_JSON, {"anzahl": 0, "gruppen": [], "gewaehlt": [],
                                       "pause": pause})
        stand.summary(
            "## Auswahl\n\nKeine Auswahl: " + pause + ".\n\n"
            "An diesem Tag wird nichts gerendert und nichts hochgeladen. Die Laeufe bleiben pending.\n"
        )
        return 0
    kanaele_alle = kanaele.kanaele()
    gesperrt = {}
    for k in kanaele_alle:
        grund_k = stand.upload_limit_grund(None, k)
        if grund_k:
            gesperrt[k] = grund_k
    if gesperrt and len(gesperrt) == len(kanaele_alle):
        # Kein Upload moeglich: nichts waehlen, damit die Laeufe pending bleiben und die Clips
        # beim naechsten Lauf (nach Ablauf der Sperre) noch da sind.
        gesperrt_text = "; ".join(f"{kanaele.name(k)}: {g}" for k, g in gesperrt.items())
        print("Keine Auswahl:", gesperrt_text)
        stand.write_json(AUSWAHL_JSON, {"anzahl": 0, "gruppen": [], "gewaehlt": [],
                                       "upload_limit": gesperrt_text})
        stand.summary(
            "## Auswahl\n\nKeine Auswahl: " + gesperrt_text + ".\n\n"
            "Die Laeufe bleiben pending, es wird nichts gerendert und nichts hochgeladen.\n"
        )
        return 0
    if gesperrt:
        print("Upload-Limit aktiv fuer:", ", ".join(gesperrt), "- diese Kanaele werden uebersprungen.")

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

    # Kontingent pro Kanal: jeder Kanal hat sein eigenes Tageslimit, aber dieselben Regeln.
    # Platz 10 bleibt fuer das Ranking, montags zusaetzlich fuer das Longform (normale_clips_max).
    gesamt_heute, frei_pro_kanal, pro_heute = 0, {}, {}
    for k in kanaele_alle:
        gesamt_k, pro_heute_k = quota_rest(kanal=k)
        normal_grenze_k = normale_clips_max(kanal=k)
        frei_pro_kanal[k] = 0 if k in gesperrt else max(0, normal_grenze_k - gesamt_k)
        gesamt_heute += gesamt_k
        # Pro Streamer zaehlen alle Kanaele zusammen (MAX_PER gilt pro Streamer).
        for streamer, anzahl in (pro_heute_k or {}).items():
            pro_heute[streamer] = pro_heute.get(streamer, 0) + int(anzahl or 0)
    frei = sum(frei_pro_kanal.values())

    if not cands:
        print("Keine geprueften Clips, nichts auszuwaehlen.")
        stand.write_json(AUSWAHL_JSON, {"anzahl": 0, "gruppen": [], "gewaehlt": []})
        stand.summary(
            "## Auswahl\n\nKeine neuen geprueften Clips. Nichts zu veroeffentlichen.\n"
            + (f"\n{len(skipped)} Clips ohne Pruefung uebersprungen.\n" if skipped else "")
        )
        return 0

    ranking, quelle = gemini_ranking(cands, frei)
    chosen = limit(ranking, cands, frei_pro_kanal, pro_heute)
    # Slots einmal hier vergeben (pro Kanal), nicht in den Gruppen-Jobs.
    slots = zeiten_fuer_auswahl(chosen, cands)
    gruppen = verteile(chosen, cands, slots)
    print(f"Auswahl ({quelle}):", [(cands[i]["streamer"], cands[i]["title"]) for i in chosen])
    print("Upload-Slots:", [(cands[i]["clip"], slots.get(i)) for i in chosen])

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
    if len(kanaele_alle) > 1:
        for k in kanaele_alle:
            zusatz = ", Upload-Limit aktiv" if k in gesperrt else ""
            summ.append(f"  - Kanal {kanaele.name(k)}: {frei_pro_kanal.get(k, 0)} frei{zusatz}")
    summ.append(f"- Kandidaten: {len(cands)}" + (f" ({len(skipped)} ohne Pruefung uebersprungen)" if skipped else ""))
    if verfallen:
        summ.append(f"- {len(verfallen)} Laeufe aelter als {stand.VERFALL_TAGE} Kalendertage: nicht mehr waehlbar")
    summ.append(f"- Gewaehlt: {len(chosen)} ({quelle}), auf {len(gruppen)} Gruppe(n) verteilt "
                f"(min(5, Clips/2))")
    uhrzeiten = slot_uhrzeiten()
    if uhrzeiten:
        summ.append("- Upload-Slots: " + ", ".join(
            f"{h:02d}:{m:02d}" for h, m in uhrzeiten
        ) + " (Europe/Berlin, je 1 Clip)")
    else:
        kapazitaeten = slot_kapazitaeten()
        summ.append("- Upload-Slots: " + ", ".join(
            f"{stunde} Uhr {kapazitaeten.get(stunde, SLOT_KAPAZITAET_STANDARD)} Clips"
            for stunde in slot_stunden()
        ) + f" (Europe/Berlin), +{slot_versatz_minuten()} Minuten Versatz")
    summ.append(f"- TikTok: hoechstens {tiktok.max_pro_tag()} pro Tag und Kanal, "
                f"Uhrzeiten {tiktok.zeiten_text()} (Europe/Berlin)")
    if chosen:
        summ.append("")
        for nr, i in enumerate(chosen):
            c = cands[i]
            faellig = stand.parse_iso(slots.get(i))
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
                   start_abs=None, anzeigename="", situation="", spiel_event="",
                   situations_tag="", titel_voll=None, beschreibung_text=None, tags_liste=None,
                   kanal=None):
    """Laedt hoch. Gibt (status, video_id, grund) zurueck:
       hochgeladen | abgelehnt | quota | auth | unklar | pause

    Titel und Beschreibung entstehen aus Gemini-Titel (titel), Anzeigename, Situation,
    Spiel/Event, Situations-Tag, VOD-Link und start_abs (Sprungmarke). API-Tags: Anzeigename,
    Spiel/Event, Situations-Tag, Twitch, Clip. publish_at ist die Slot-Zeit aus auswahl.json.
    Liegt sie weit genug in der Zukunft, wird der Clip privat hochgeladen und von YouTube zur
    Slot-Zeit veroeffentlicht; sonst gilt PRIVACY.

    Fuer das Ranking koennen titel_voll, beschreibung_text und tags_liste fertig uebergeben
    werden; dann gelten genau diese Texte (gleiche Quota-, Token- und Slot-Logik).

    kanal ist der Schluessel aus kanaele.json (Standard: Hauptkanal). Die Zugangsdaten kommen
    aus den Variablennamen, die kanaele.youtube_env(kanal) nennt (Hauptkanal: YT_CLIENT_ID,
    YT_CLIENT_SECRET, YT_REFRESH_TOKEN; weitere Kanaele z. B. YT2_*).

    Nur "hochgeladen" ist ein Erfolg. "abgelehnt" heisst, YouTube hat den Inhalt endgueltig
    abgelehnt (400/422). "quota" heisst Kontingent/Rate-Limit, "auth" heisst fehlende oder
    abgelehnte Zugangsdaten; beides hoert die Gruppe auf und laesst den Lauf pending.
    "unklar" heisst, es ist nicht sicher, ob der Upload ankam. "pause" heisst Upload-Pause
    (data/upload_pause.txt) an heute oder am Slot-Tag; dann wird nicht hochgeladen."""
    kanal_key = kanal or kanaele.standard()
    pause = stand.pause_grund(None) or stand.pause_grund(publish_at)
    if pause:
        return "pause", None, pause
    yt_env = kanaele.youtube_env(kanal_key)
    fehlend = kanaele.youtube_fehlt(kanal_key)
    if fehlend:
        return "auth", None, "Zugangsdaten fehlen: " + ", ".join(fehlend)
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except Exception as e:  # noqa: BLE001
        return "auth", None, "YouTube-Bibliothek fehlt: " + stand.kurz(e, 200)

    geplant = planbare_zeit(publish_at)
    status = {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False}
    if geplant:
        # Geplant: privat hochladen, YouTube veroeffentlicht zur Slot-Zeit.
        status.update({"privacyStatus": "private", "publishAt": geplant})
    if titel_voll is not None or beschreibung_text is not None or tags_liste is not None:
        voll = str(titel_voll or titel or "").strip()[:YT_TITLE_MAX]
        beschreibung_text = str(beschreibung_text or "")
        tags = [str(x).strip() for x in (tags_liste or []) if str(x).strip()]
    else:
        name = str(anzeigename or "").strip() or str(streamer or "").strip()
        spiel_event = str(spiel_event or spiel or "").strip()
        tag = titel_regeln.situations_tag(situations_tag)
        text, voll, hashtags = titel_regeln.titel_mit_tags(
            titel, anzeigename=name, login=streamer, spiel_oder_event=spiel_event, situation_tag=tag
        )
        if not situation:
            situation = titel_regeln.situation_aus_titel(text, name, streamer)
        tags = titel_regeln.api_tags(name, spiel_event, tag)
        beschreibung_text = beschreibung(hook_text, name, situation, spiel_event, vod_url, start_abs,
                                         tags=hashtags, login=streamer)
    body = {
        "snippet": {
            "title": voll,
            "description": beschreibung_text,
            "tags": tags,
            "categoryId": "20",
        },
        "status": status,
    }
    try:
        creds = Credentials(
            None,
            refresh_token=os.environ[yt_env["refresh_token"]],
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ[yt_env["client_id"]],
            client_secret=os.environ[yt_env["client_secret"]],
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


def pruefstatus_aus_meta(meta):
    """Pruefstatus aus review.json/NAME.json; alte Dateien ohne Feld werden abgeleitet."""
    wert = str((meta or {}).get("pruefstatus") or "").strip()
    if wert in PRUEFSTATUS_WERTE:
        return wert
    return BESTANDEN if (meta or {}).get("geprueft") is True else NICHT_GEPRUEFT


def tiktok_publish_tag(publish_at=""):
    """Veroeffentlichungstag (YYYY-MM-DD, Europe/Berlin) fuer die TikTok-Zaehlung.

    Wird der Clip geplant (planbare_zeit), gilt der Tag seines Slots, sonst der heutige Tag.
    """
    geplant = planbare_zeit(publish_at)
    return (stand.tag(geplant) if geplant else "") or stand.berlin_today()


def tiktok_anzahl_am_tag(kanal, tag_wert):
    """So viele TikTok-Posts (Status laeuft, fertig oder unklar) hat ein Kanal am Tag (Berlin).

    Gelesen werden data/uploads/ und data/ranking/; gezaehlt wird ueber publish_at, sonst
    uploaded_at, sonst datum. So zaehlen auch geplante Posts fuer ihren Slot-Tag mit.
    """
    anzahl = 0
    for d in stand.upload_files() + stand.ranking_files():
        if str(d.get("tiktok_status") or "") not in ("laeuft", "fertig", "unklar"):
            continue
        if kanaele.kanal_fuer_eintrag(d) != kanal:
            continue
        wann = d.get("publish_at") or d.get("uploaded_at") or d.get("datum")
        if stand.tag(wann) == tag_wert:
            anzahl += 1
    return anzahl


def tiktok_belegt_am_tag(kanal, tag_wert):
    """Wie tiktok_anzahl_am_tag, zusaetzlich zaehlen vorgemerkte Clips (tiktok_geplant) mit.

    Ein Clip mit tiktok_geplant true und noch leerem tiktok_status ist fuer TikTok vorgemerkt
    (der TikTok-Schritt kommt erst nach dem YouTube-Upload) und belegt damit schon einen Platz.
    """
    anzahl = tiktok_anzahl_am_tag(kanal, tag_wert)
    for d in stand.upload_files():
        if d.get("tiktok_geplant") is not True:
            continue
        if str(d.get("tiktok_status") or ""):
            continue  # Status schon gesetzt: oben gezaehlt oder endgueltig nicht gepostet
        if kanaele.kanal_fuer_eintrag(d) != kanal:
            continue
        wann = d.get("publish_at") or d.get("uploaded_at") or d.get("datum")
        if stand.tag(wann) == tag_wert:
            anzahl += 1
    return anzahl


def tiktok_gewaehlte_ids(ids, cands, zeiten):
    """ids (bester zuerst) -> {id: {"tag": "YYYY-MM-DD", "index": n}} fuer die TikTok-Clips.

    Je Kanal und Tag (Europe/Berlin) hoechstens tiktok.max_pro_tag() Clips (Standard 2). Schon
    gepostete oder vorgemerkte TikTok-Clips des Tages zaehlen mit; index ist die Nummer des
    TikTok-Posts an dem Tag (0 = erster, 1 = zweiter, ...) und bestimmt die TikTok-Uhrzeit
    (tiktok.tiktok_zeit_fuer). Die Reihenfolge in ids ist die Rangfolge der Auswahl (bester
    zuerst), also bekommen die besten Clips des Tages den Platz.
    """
    def zeit_von(i, rang):
        if isinstance(zeiten, dict):
            return zeiten.get(i)
        return zeiten[rang] if rang < len(zeiten) else None

    max_pro_tag = tiktok.max_pro_tag()
    naechste, gewaehlt = {}, {}
    for rang, i in enumerate(ids):
        c = cands[i]
        kanal = c.get("kanal") or kanaele.kanal_fuer(c.get("streamer", ""))
        zeit = zeit_von(i, rang)
        tag_wert = stand.tag(zeit) if zeit else stand.berlin_today()
        schluessel = (kanal, tag_wert)
        if schluessel not in naechste:
            naechste[schluessel] = tiktok_belegt_am_tag(kanal, tag_wert)
        index = naechste[schluessel]
        if index < max_pro_tag:
            gewaehlt[i] = {"tag": tag_wert, "index": index}
            naechste[schluessel] = index + 1
    return gewaehlt


def tiktok_upload(datei, titel, streamer, publish_at="", spiel="", kanal=None):
    """Laedt die Endfassung zusaetzlich zu TikTok (Zernio) hoch, analog zu youtube_upload.

    Gibt (status, post_id, grund) zurueck: hochgeladen | abgelehnt | quota | auth | unklar | pause.
    Geplant wird nur mit derselben Slot-Zeit, die planbare_zeit() fuer YouTube liefert;
    sonst wird sofort veroeffentlicht. kanal waehlt die TikTok-Account-ID des Kanals
    (kanaele.json: tiktok_account_id); ohne kanal gilt der Hauptkanal.
    """
    kanal_key = kanal or kanaele.standard()
    pause = (stand.pause_grund(None) or stand.pause_grund(publish_at)
             or stand.tiktok_pause_grund(None) or stand.tiktok_pause_grund(publish_at))
    if pause:
        return "pause", None, pause
    return tiktok.upload(
        datei, titel, streamer, spiel=spiel, geplant=planbare_zeit(publish_at),
        account_id=kanaele.tiktok_account_id(kanal_key),
        account_env=kanaele.tiktok_env_name(kanal_key),
    )


def tiktok_nach_youtube(up_pfad, datei, titel, streamer, publish_at="", spiel="",
                        lauf_test=False, gestoppt="", kanal=None, tiktok_gewaehlt=True,
                        tiktok_zeit=""):
    """TikTok-Schritt direkt nach einem erfolgreichen YouTube-Upload.

    Schreibt vor dem Post "tiktok_status": "laeuft" in die Upload-Datei und pusht sie; klappt
    der Push nicht, wird nicht gepostet. Steht schon "laeuft" oder "fertig" drin, wird nie
    erneut gepostet. tiktok_gewaehlt False (Feld "tiktok": false im Gruppen-Eintrag) heisst:
    der Clip ist nicht unter den besten TikTok-Clips des Tages und wird uebersprungen. Ebenso,
    wenn der Kanal am Veroeffentlichungstag schon tiktok.max_pro_tag() TikTok-Posts hat.
    tiktok_zeit ist die feste TikTok-Uhrzeit aus dem Gruppen-Eintrag (Feld "tiktok_zeit",
    UTC-ISO); fehlt sie, gilt wie bisher die Slot-Zeit publish_at.
    Gibt ein dict mit tiktok_status, tiktok_id, grund, stoppt und datei_geaendert zurueck.
    Der Aufrufer schreibt das Gruppen-Ergebnis und committet es.
    """
    out = {"tiktok_status": "uebersprungen", "tiktok_id": None, "grund": "",
           "stoppt": "", "datei_geaendert": False}
    if lauf_test or stand.testlauf():
        print("würde zu TikTok hochladen (Testlauf)")
        out["grund"] = "Testlauf"
        return out
    tiktok_termin = str(tiktok_zeit or "").strip() or publish_at
    pause = (stand.pause_grund(None) or stand.pause_grund(tiktok_termin)
             or stand.tiktok_pause_grund(None) or stand.tiktok_pause_grund(tiktok_termin))
    if pause:
        print("TikTok uebersprungen:", pause)
        out["grund"] = pause
        return out
    if not tiktok_gewaehlt:
        grund = f"nicht unter den besten {tiktok.max_pro_tag()} des Tages"
        print("TikTok uebersprungen:", grund)
        out["grund"] = grund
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
    kanal_key = kanal or kanaele.standard()
    tag_wert = tiktok_publish_tag(tiktok_termin)
    if tiktok_anzahl_am_tag(kanal_key, tag_wert) >= tiktok.max_pro_tag():
        grund = (f"TikTok-Tageslimit erreicht: hoechstens {tiktok.max_pro_tag()} pro Tag "
                 f"und Kanal ({tag_wert})")
        print("TikTok uebersprungen:", grund)
        out["grund"] = grund
        return out

    d["tiktok_status"] = "laeuft"
    stand.write_json(up_pfad, d)
    if not stand.commit_push([up_pfad], f"TikTok vormerken: {d.get('streamer', '?')} {d.get('clip', '?')}"):
        print("Stand (TikTok laeuft) konnte nicht gepusht werden, kein TikTok-Post.")
        d.pop("tiktok_status", None)
        stand.write_json(up_pfad, d)
        out.update(tiktok_status="fehler", grund="Stand (laeuft) konnte nicht gepusht werden, kein TikTok-Post")
        return out

    status, post_id, fehler = tiktok_upload(datei, titel, streamer, tiktok_termin, spiel=spiel,
                                             kanal=kanal)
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
    gesperrte_kanale = {}  # kanal -> Grund: dieser Kanal wird im Rest der Gruppe uebersprungen
    tiktok_stopp = {}      # kanal -> auth/quota bei TikTok: fuer den Rest der Gruppe ueberspringen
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
        kanal_key = str(e.get("kanal") or "").strip()
        if kanal_key not in kanaele.kanaele():
            kanal_key = kanaele.kanal_fuer(streamer)
        print(f"\n=== {streamer}: {clip} (Lauf {run_id}, Kanal {kanal_key}) ===")

        def ergebnis_eintrag(status, titel, untertitel=False, video_id=None, grund=""):
            return {"run_id": run_id, "clip": clip, "streamer": streamer, "kanal": kanal_key,
                    "titel": titel, "status": status, "untertitel": bool(untertitel),
                    "video_id": video_id, "grund": grund}

        # Vor jedem Rendern den neuesten Stand holen und pruefen, ob YouTube fuer den Kanal
        # dieses Clips das Upload-Limit gemeldet hat. Dann wird der Clip (und der Rest dieses
        # Kanals) uebersprungen; Clips anderer Kanaele laufen weiter, der Lauf bleibt pending.
        if kanal_key in gesperrte_kanale:
            print(f"Kanal {kanal_key} ist gesperrt, Clip wird uebersprungen:",
                  gesperrte_kanale[kanal_key])
            continue
        if not stand.git_pull():
            print("git pull fehlgeschlagen, pruefe das Upload-Limit am lokalen Stand.")
        gesperrt = stand.upload_limit_grund(None, kanal_key)
        if gesperrt:
            print("Upload-Limit aktiv, Kanal hoert auf:", kanal_key, gesperrt)
            gesperrte_kanale[kanal_key] = gesperrt
            continue

        # Upload-Pause: heute oder am Slot-Tag (publish_at) kein Upload. Dann wird der Clip
        # nicht gerendert und der Lauf bleibt pending.
        pause = stand.pause_grund(None) or stand.pause_grund(publish_at)
        if pause:
            print("Upload-Pause aktiv, Kanal hoert auf:", pause)
            gesperrte_kanale[kanal_key] = pause
            continue

        # Kontingent vor jedem Clip neu pruefen (pro Kanal): parallele Gruppen und mehrere Laeufe
        # sehen sonst denselben freien Platz und schieben zusammen mehr Uploads raus, als YouTube
        # erlaubt. Dann wird gar nicht erst gerendert, der Lauf bleibt pending.
        belegt, _ = quota_rest(kanal=kanal_key)
        normal_grenze = normale_clips_max(None, kanal_key)
        if belegt >= normal_grenze:
            grund = (f"Kontingent erschoepft: {belegt} von {normal_grenze} normalen Uploads in "
                     f"den letzten {KONTINGENT_STUNDEN} h (Kanal {kanal_key})")
            gesperrte_kanale[kanal_key] = grund
            print(grund + ", Kanal hoert auf.")
            continue

        meta, grund = read_meta(base)
        if grund:
            print(f"wird nicht hochgeladen ({grund}): {base}")
            merken(ergebnis_eintrag(stand.STATUS_FEHLER, "", grund=grund))
            continue
        # Anzeigename (data/anzeigenamen.json, sonst Twitch-API, sonst Login) fuer Titel, Hashtags
        # und Beschreibung. titel_roh ist der Gemini-Titel vor der Nachbearbeitung.
        anzeigename = anzeigenamen.anzeigename(streamer) or streamer or ""
        titel_roh = str(meta.get("titel_roh") or meta.get("title") or "").strip() \
            or title_of(base, meta)
        spiel = str(meta.get("spiel") or "").strip()
        event = str(meta.get("event") or "").strip()
        spiel_event = spiel or event
        situations_tag = titel_regeln.situations_tag(meta.get("situations_tag"))
        titel_plain, titel, _titel_tags = titel_regeln.titel_mit_tags(
            titel_roh, anzeigename=anzeigename, login=streamer,
            spiel_oder_event=spiel_event, situation_tag=situations_tag,
        )
        situation = titel_regeln.situation_aus_titel(titel_plain, anzeigename, streamer)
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
        hook_text = str(meta.get("hook_text") or "").strip()
        hook_art = str(meta.get("hook_art") or "").strip()
        meta_pruefstatus = pruefstatus_aus_meta(meta)
        meta_data_quality = meta.get("data_quality") if isinstance(meta.get("data_quality"), dict) else None
        layout_wert = ""
        intro_angefordert = bool(mit_intro)
        intro_gebaut = False
        intro_modus = "kein"
        intro_fehler = ""
        transkript_anfang = ""
        info_peak = info_intro_start = None
        # Leerlauf-Schnitte aus review.json (= NAME.json); Zeiten beziehen sich auf den geschnittenen Clip.
        schnitte = meta.get("schnitte") if isinstance(meta.get("schnitte"), list) else []
        laenge_vor_schnitt = meta.get("laenge_vor_schnitt")
        laenge_nach_schnitt = meta.get("laenge_nach_schnitt")
        geschnitten = bool(schnitte)
        if not os.path.exists(src):
            intro_fehler = "Quelldatei fehlt"
            print(f"Keine Quelldatei fuer die Endfassung ({src}), nehme den Clip ohne Untertitel.")
        else:
            print(f"Endfassung: {titel} (Sprache {sprache or 'automatisch'}, "
                  f"{'mit' if mit_intro else 'ohne'} Intro)")
            env = dict(os.environ)
            env["FINAL_WHISPER_LANG"] = sprache
            # Hook-Text und Hoehepunkt aus NAME.json (= review.json): der Hook-Text wird die
            # Ueberschrift oben auf dem Canvas, der Hoehepunkt bestimmt das Intro (2,5 s im
            # Box-Layout). Fehlt der Hook-Text, nimmt finalize.py den Titel; fehlt der Hoehepunkt,
            # beginnt das Intro am Clippanfang.
            env["FINAL_HOOK_TEXT"] = hook_text
            env["FINAL_TITLE"] = titel_plain
            env["FINAL_INTRO_PEAK"] = str(meta.get("intro_start") or "")
            env["FINAL_PEAK_START"] = str(meta.get("peak_start") or "")
            # Stabile Clip-Kennung fuer die Loop-Zufallsentscheidung (Hash der Clip-ID).
            env["FINAL_CLIP_ID"] = f"{run_id}/{clip}"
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
                if isinstance(info, dict):
                    if "untertitel" in info:
                        untertitel = bool(info.get("untertitel"))
                    intro_gebaut = bool(info.get("intro_gebaut"))
                    intro_modus = str(info.get("intro_modus") or
                                      ("klassisch" if intro_gebaut else "kein"))
                    info_peak = info.get("peak_start")
                    info_intro_start = info.get("intro_start")
                    if intro_angefordert:
                        intro_fehler = str(info.get("intro_fehler") or "")
                    transkript_anfang = str(info.get("transkript_anfang") or "")[:300]
                    layout_wert = str(info.get("layout") or "").strip()
                if not intro_angefordert:
                    intro_gebaut = False
                    intro_modus = "kein"
                    intro_fehler = ""
                elif not intro_gebaut:
                    intro_modus = "kein"
                    if not intro_fehler:
                        intro_fehler = "Intro nicht in der Endfassung"
                elif intro_modus not in ("loop", "klassisch"):
                    intro_modus = "klassisch"
            else:
                intro_gebaut = False
                intro_modus = "kein"
                intro_fehler = f"finalize.py fehlgeschlagen (Rueckgabewert {r.returncode})"
                print("Endfassung fehlgeschlagen, nehme den Clip ohne Untertitel:", titel)
        if not os.path.exists(datei):
            merken(ergebnis_eintrag(stand.STATUS_FEHLER, titel, untertitel, grund="Videodatei fehlt"))
            continue

        # peak_start und intro_start kommen aus review.json (Sekunden relativ zum Clip), bei
        # gebautem Loop/Intro aus _info.json (tatsaechlich benutzte, ggf. gezogene Zeitmarke).
        # vorlauf_s: Introende ist in der Endfassung der Beginn des Hauptteils; von dort bis zum
        # Hoehepunkt sind es peak_start Sekunden (ohne Intro vom Clipanfang aus genauso).
        # nachlauf_s: Ende des Clips minus peak_start.
        peak_start = info_peak if info_peak is not None else meta.get("peak_start")
        if peak_start is None:
            peak_start = meta.get("intro_start")
        intro_start = info_intro_start if info_intro_start is not None else meta.get("intro_start")
        vorlauf_s = nachlauf_s = None
        try:
            if peak_start is not None:
                intro_ende = INTRO_LEN if intro_gebaut else 0.0  # Ende des Intros = Beginn Hauptteil
                peak_im_final = intro_ende + float(peak_start)
                vorlauf_s = round(peak_im_final - intro_ende, 1)
                if meta.get("laenge") is not None:
                    nachlauf_s = round(float(meta["laenge"]) - float(peak_start), 1)
        except (TypeError, ValueError):
            vorlauf_s = nachlauf_s = None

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
            "clip_id": f"{run_id}/{clip}",
            "streamer": streamer,
            "kanal": kanal_key,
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
            "variante": varianten_name(intro_gebaut, intro_modus, geschnitten),
            "spiel": spiel or None,
            "intro_angefordert": intro_angefordert,
            "intro_gebaut": bool(intro_gebaut),
            "intro_modus": intro_modus,
            "intro_fehler": intro_fehler or "",
            "peak_start": peak_start,
            "intro_start": intro_start,
            "vorlauf_s": vorlauf_s,
            "nachlauf_s": nachlauf_s,
            "hook_text": hook_text or None,
            "titel_roh": titel_roh,
            "anzeigename": anzeigename or None,
            "event": event or None,
            "situations_tag": situations_tag or None,
            "transkript_anfang": transkript_anfang or None,
            "schnitte": schnitte,
            "laenge_vor_schnitt": laenge_vor_schnitt,
            "laenge_nach_schnitt": laenge_nach_schnitt,
            # Performance-Daten (Punkt 3/4): Hook-Art, tatsaechliches Layout, Datenqualitaet,
            # Pruefstatus und Veroeffentlichungszeitpunkt (wird nach Erfolg gesetzt).
            "hook_art": hook_art or None,
            "layout": layout_wert or None,
            "data_quality": meta_data_quality,
            "pruefstatus": meta_pruefstatus,
            "veroeffentlicht_at": None,
        }
        upload_datei = dict(zeile)
        # Arbeitslauf und Artefaktname fuer den Ranking-Job (Hauptteil als Workflow-Artefakt).
        arbeits_run = os.environ.get("GITHUB_RUN_ID", "").strip()
        arbeits_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1").strip() or "1"
        upload_datei.update({
            "status": stand.STATUS_LAEUFT,
            "datum": stand.berlin_today(),
            "youtube_id": None,
            "run_id": int(run_id),
            "clip": clip,
            "vod_id": vod_id,
            "haupt_artefakt": (f"haupt-clips-{arbeits_run}-{arbeits_attempt}-{nr}"
                               if arbeits_run else None),
            "render_run_id": arbeits_run or None,
            # Fuer TikTok vorgemerkt (bester Clip des Tages, siehe verteile). Zaehlt in
            # tiktok_belegt_am_tag mit, damit eine spaetere Auswahl den Platz nicht doppelt vergibt.
            "tiktok_geplant": bool(e.get("tiktok", True)),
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
            datei, titel_roh, streamer, publish_at, spiel=spiel, hook_text=hook_text,
            vod_url=vod_url, start_abs=meta.get("start_abs"), anzeigename=anzeigename,
            situation=situation, spiel_event=spiel_event, situations_tag=situations_tag,
            kanal=kanal_key,
        )

        if status == stand.STATUS_HOCHGELADEN:
            upload_ab = stand.iso_now()
            upload_datei.update({
                "status": stand.STATUS_FERTIG,
                "uploaded_at": upload_ab,
                "video_id": video_id,
                "youtube_id": video_id,
                "datum": stand.berlin_today(),
                # Geplant: Slot-Zeit ist die Veroeffentlichung, sonst der Upload-Zeitpunkt.
                "veroeffentlicht_at": upload_datei.get("publish_at") or upload_ab,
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
                tr = tiktok_nach_youtube(up_pfad, datei, titel_plain, streamer, publish_at,
                                         spiel=spiel, lauf_test=lauf_test,
                                         gestoppt=tiktok_stopp.get(kanal_key, ""),
                                         kanal=kanal_key,
                                         tiktok_gewaehlt=bool(e.get("tiktok", True)),
                                         tiktok_zeit=str(e.get("tiktok_zeit") or ""))
                res["tiktok_status"] = tr.get("tiktok_status", "uebersprungen")
                res["tiktok_id"] = tr.get("tiktok_id")
                if tr.get("stoppt"):
                    tiktok_stopp[kanal_key] = tr["stoppt"]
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
        elif status in ("quota", "auth", "pause"):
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
                pfade.append(stand.upload_limit_setzen(f"{streamer} {clip}: {fehler}", kanal_key))
            stand.commit_push(pfade, f"Upload gestoppt: {streamer} {clip}")
            gesperrte_kanale[kanal_key] = f"{status}: {fehler}"
            continue
        else:
            print("Unklar, ob der Upload ankam. laeuft bleibt stehen, kein zweiter Versuch:", fehler)
            merken(ergebnis_eintrag(stand.STATUS_UNKLAR, titel, untertitel, grund=fehler), mit_commit=False)
            stand.commit_push([ergebnis_pfad], f"Upload unklar: {streamer} {clip}")

    summ = [f"## Gruppe {nr}", ""]
    if lauf_test:
        summ.append("**Testlauf**: nichts hochgeladen, nichts am Stand geaendert.")
        summ.append("")
    if gesperrte_kanale:
        text = "; ".join(f"{kanaele.name(k)}: {g}" for k, g in gesperrte_kanale.items())
        summ.append(f"**Gestoppt**: {text} (Lauf bleibt pending).")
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
