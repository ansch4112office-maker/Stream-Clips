"""Gemeinsamer Zugriff auf den gemerkten Stand im Repo.

pending-Dateien, Versuche pro VOD, Upload-Dateien, processed_vods.txt, uploads.jsonl und
Git-Operationen mit pull --rebase. Alle Taeglich-/Veroeffentlichen-Skripte benutzen diese Helfer,
damit Format, Ort und das Verhalten bei Konflikten ueberall gleich sind.

Das Repo ist oeffentlich: hier landen nur Run-IDs, VOD-IDs, Titel, Zeitstempel und YouTube-IDs,
keine Secrets.
"""
import glob
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import kanaele

BERLIN = ZoneInfo("Europe/Berlin")
# YouTube setzt das Upload-Kontingent um Mitternacht in Pacific Time zurueck (8 bzw. 9 Uhr UTC).
PACIFIC = ZoneInfo("America/Los_Angeles")

PENDING_DIR = "data/pending"
UPLOADS_DIR = "data/uploads"
AUSWAHL_DIR = "data/auswahl"
VERWORFEN_DIR = "data/verworfen"
GRUPPEN_DIR = "data/gruppen"
VERSUCHE = "data/versuche.json"
PROCESSED = "data/processed_vods.txt"
UPLOADS_JSONL = "data/uploads.jsonl"
# Taegliches Ranking: eine Zeile pro hochgeladenem Ranking-Video (data/ranking.jsonl) und eine
# Statusdatei pro Tag in data/ranking/ (wie data/uploads/ fuer normale Clips).
RANKING_JSONL = "data/ranking.jsonl"
RANKING_DIR = "data/ranking"
# Woechentliches Longform-Video: eine Zeile pro Clip in data/longform.jsonl (Woche, Clip-ID,
# video_id, Wiederholung) und eine Statusdatei pro Lauf in data/longform/ (wie data/ranking/).
LONGFORM_JSONL = "data/longform.jsonl"
LONGFORM_DIR = "data/longform"

# Letzter bekannter Upload-Stopp von YouTube (uploadLimitExceeded/quotaExceeded). Bis zum Ende
# der Sperre (siehe upload_limit_ende) wird weder ausgewaehlt noch gerendert.
# Die Sperre endet zur naechsten Mitternacht in Pacific Time, weil YouTube dort das Kontingent
# zuruecksetzt. UPLOAD_LIMIT_STUNDEN ist nur die Mindestdauer: ein Stopp kurz vor Mitternacht
# soll nicht nach zwei Minuten schon vorbei sein.
UPLOAD_LIMIT = "data/upload_limit.json"
UPLOAD_LIMIT_STUNDEN = 1

# Tage ohne Upload: eine Datei mit einem Datum (YYYY-MM-DD, Europe/Berlin) pro Zeile.
# Zeilen mit # sind Kommentare. An diesen Tagen wird nichts ausgewaehlt, gerendert oder
# hochgeladen (auch kein Ranking/Longform/TikTok) und kein Upload auf den Tag gelegt.
PAUSE_DATEI = "data/upload_pause.txt"
# TikTok-Pause: dieselbe Form wie PAUSE_DATEI, sperrt aber nur TikTok. YouTube (mit Ranking
# und Longform) laeuft an diesen Tagen normal weiter. Fuer einen sauberen TikTok-Test.
TIKTOK_PAUSE_DATEI = "data/tiktok_pause.txt"

# Reihenfolge der Felder in data/uploads.jsonl (wie bisher, damit die Datei kompatibel bleibt).
# Neue Felder kommen hinten dazu: publish_at = geplante Veroeffentlichung (UTC) oder leer,
# variante = Kennung der Titel-/Hook-Fassung, spiel = von Gemini erkanntes Spiel (oder leer).
# Pro Upload zusaetzlich: intro_angefordert, intro_gebaut (nur true, wenn das Intro wirklich im
# Video steckt), intro_fehler, peak_start/intro_start (Sekunden relativ zum Clip), vorlauf_s,
# nachlauf_s, hook_text, titel_roh (Gemini-Titel vor der Nachbearbeitung), anzeigename, event,
# situations_tag, transkript_anfang (erste 10 s nach dem Intro, hoechstens 300 Zeichen).
# Dazu: intro_modus (loop/klassisch/kein), schnitte (Liste {von,bis,grund} relativ zum Clip),
# laenge_vor_schnitt und laenge_nach_schnitt (Sekunden).
# Aeltere Zeilen haben diese Felder nicht; Leser behandeln das als "ohne (alt)" bzw.
# "nicht geplant" bzw. "Spiel unbekannt".
ROW_FIELDS = [
    "uploaded_at", "video_id", "streamer", "vod_url", "title", "kind", "laenge",
    "start_abs", "end_abs", "untertitel", "privacy", "score", "einzelnoten", "signale",
    "publish_at", "variante", "spiel",
    "intro_angefordert", "intro_gebaut", "intro_fehler", "peak_start", "intro_start",
    "vorlauf_s", "nachlauf_s", "hook_text", "titel_roh", "anzeigename", "event",
    "situations_tag", "transkript_anfang",
    "intro_modus", "schnitte", "laenge_vor_schnitt", "laenge_nach_schnitt",
    # Performance-Daten (Punkt 4): clip_id = "<run_id>/<clip>", veroeffentlicht_at = tatsaechlicher
    # Veroeffentlichungszeitpunkt (publish_at oder uploaded_at), hook_art, layout, data_quality und
    # pruefstatus. Aeltere Zeilen haben diese Felder nicht; Leser behandeln das als unbekannt.
    "clip_id", "veroeffentlicht_at", "hook_art", "layout", "data_quality", "pruefstatus",
    # Zuletzt dazu: kanal = Schluessel aus kanaele.json (z. B. "haupt" oder "astreamer").
    # Aeltere Zeilen ohne das Feld gehoeren zum Standardkanal.
    "kanal",
]

# Statuswerte an einer Stelle. Geschrieben werden sie in daily_publish.py, ausgewertet in
# abschluss.py und daily_publish.py; damit koennen die beiden Haelften nicht auseinanderlaufen.
STATUS_LAEUFT = "laeuft"          # Upload-Datei: unterwegs, Ausgang unklar
STATUS_FERTIG = "fertig"          # Upload-Datei: hochgeladen, video_id steht drin
STATUS_HOCHGELADEN = "hochgeladen"  # Gruppen-Ergebnis: hochgeladen
STATUS_ABGELEHNT = "abgelehnt"    # Gruppen-Ergebnis: YouTube hat den Inhalt abgelehnt
STATUS_FEHLER = "fehler"          # Gruppen-Ergebnis: nicht hochgeladen, Lauf bleibt offen
STATUS_UNKLAR = "unklar"          # Gruppen-Ergebnis/Clip: eventuell angekommen, nie wiederholen
STATUS_GERENDERT = "gerendert"    # nur Testlauf

# Clips von Laeufen, die aelter als VERFALL_TAGE Berliner Kalendertage sind, werden nicht mehr
# veroeffentlicht (heute und gestern zaehlen mit). abgelaufene Laeufe schliesst abschluss.py.
VERFALL_TAGE = 3

ERLEDIGT = "erledigt"
OFFEN = "offen"


def iso_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value):
    """ISO-Zeitstempel als datetime in UTC; None, wenn er fehlt oder unbrauchbar ist.

    Zeitzonenlose Werte gelten als UTC. "Z" und "+00:00" werden beide akzeptiert.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_utc(dt):
    """UTC-Zeitstempel im Format, das YouTube fuer status.publishAt erwartet ("...Z")."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def berlin_today():
    return datetime.now(BERLIN).date().isoformat()


def berlin_date(value):
    """Datum (Europe/Berlin) aus einem ISO-Zeitstempel; None, wenn er fehlt oder kaputt ist."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BERLIN).date().isoformat()


def tag(value):
    """Tag (YYYY-MM-DD) aus einem reinen Datum oder einem Zeitstempel; None wenn unbrauchbar.

    Ein reines Datum wird nicht umgerechnet (es steht schon fuer einen Berliner Tag), ein
    Zeitstempel wird nach Europe/Berlin umgesetzt.
    """
    s = str(value or "").strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-" and s.replace("-", "").isdigit():
        return s
    return berlin_date(s)


def verfallsgrenze():
    """Aeltester Tag, der noch zaehlt: heute und gestern (Europe/Berlin)."""
    return (datetime.now(BERLIN).date() - timedelta(days=VERFALL_TAGE - 1)).isoformat()


def lauf_datum(run_id):
    """Tag (Europe/Berlin), an dem ein Lauf entstanden ist.

    Zuerst "erstellt" aus data/auswahl/<run_id>.json, sonst started_at aus
    data/pending/<run_id>.json. None, wenn beides fehlt oder unlesbar ist.
    """
    auswahl = read_json(os.path.join(AUSWAHL_DIR, f"{run_id}.json"), None)
    if isinstance(auswahl, dict) and auswahl.get("erstellt"):
        datum = tag(auswahl.get("erstellt"))
        if datum:
            return datum
    pending = read_json(os.path.join(PENDING_DIR, f"{run_id}.json"), None)
    if isinstance(pending, dict):
        return tag(pending.get("started_at"))
    return None


def abgelaufen(run_id):
    """True, wenn ein Lauf keine Kandidaten mehr liefert: aelter als heute und gestern oder ohne Datum."""
    datum = lauf_datum(run_id)
    return datum is None or datum < verfallsgrenze()


def repo():
    return os.environ.get("GITHUB_REPOSITORY") or ""


def sh(cmd, timeout=180):
    """subprocess.run ohne Ausnahmen: fehlende Programme und Zeitueberschreitungen werden zu
    einem Ergebnis mit Rueckgabecode, damit ein einzelner Fehler nie das ganze Skript abbricht."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]} nicht gefunden")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: Zeitueberschreitung")


def gh(args, timeout=180):
    return sh(["gh"] + list(args), timeout=timeout)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    ordner = os.path.dirname(path)
    if ordner:
        os.makedirs(ordner, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def testlauf():
    return os.environ.get("TESTLAUF", "").strip().lower() == "true"


# ---------- Upload-Limit: Zeitstempel in data/upload_limit.json ----------

def upload_limit_ende(zeit):
    """Ende der Upload-Sperre: naechste Mitternacht in Pacific Time, mindestens
    UPLOAD_LIMIT_STUNDEN nach dem Stopp."""
    pazifik = zeit.astimezone(PACIFIC)
    mitternacht = (pazifik + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    ende = mitternacht.astimezone(timezone.utc)
    return max(ende, zeit + timedelta(hours=UPLOAD_LIMIT_STUNDEN))


def upload_limit_pfad(kanal=None):
    """Datei fuer das Upload-Limit. Fuer alle Kanaele dieselbe data/upload_limit.json.

    Die Upload-Grenze gilt gemeinsam: setzt ein Kanal sie (oder stellt sie jemand um), sind
    automatisch alle Kanaele gleich betroffen. kanal bleibt nur fuer die Signatur.
    """
    return UPLOAD_LIMIT


def _upload_limit_grund_datei(pfad, jetzt=None):
    d = read_json(pfad, None)
    if not isinstance(d, dict):
        return ""
    zeit = parse_iso(d.get("zeit") or d.get("timestamp"))
    if not zeit:
        return ""
    jetzt = jetzt or datetime.now(timezone.utc)
    ende = upload_limit_ende(zeit)
    if ende <= jetzt:
        return ""
    rest = (ende - jetzt).total_seconds() / 3600
    return (f"Upload-Limit seit {zeit.isoformat(timespec='seconds')} gesetzt, "
            f"noch {rest:.1f} h gesperrt (bis {ende.isoformat(timespec='seconds')})")


def upload_limit_grund(jetzt=None, kanal=None):
    """Text, solange das Upload-Limit gilt, sonst "".

    Die Sperre gilt fuer alle Kanaele gleich (eine gemeinsame Datei, siehe upload_limit_pfad).
    kanal bleibt nur fuer die Signatur. Die Datei entsteht, wenn YouTube uploadLimitExceeded
    oder quotaExceeded meldet. Die Sperre gilt bis upload_limit_ende (naechste Mitternacht
    Pacific Time). Fehlt die Datei, ist sie kaputt oder liegt das Ende in der Vergangenheit,
    ist das Limit vorbei (dann "").
    """
    grund = _upload_limit_grund_datei(upload_limit_pfad(kanal), jetzt)
    if grund:
        return grund
    # Alte Dateien je Kanal (upload_limit_<kanal>.json) gelten ebenfalls als gemeinsame Sperre.
    ordner = os.path.dirname(UPLOAD_LIMIT) or "."
    for pfad in sorted(glob.glob(os.path.join(ordner, "upload_limit_*.json"))):
        grund = _upload_limit_grund_datei(pfad, jetzt)
        if grund:
            return grund
    return ""


def upload_limit_setzen(grund, kanal=None):
    """Schreibt die gemeinsame Upload-Limit-Datei mit dem aktuellen Zeitstempel.

    Die Sperre gilt dadurch fuer alle Kanaele. Committen macht der Aufrufer. Gibt den Pfad
    der Datei zurueck.
    """
    zeit = datetime.now(timezone.utc)
    pfad = upload_limit_pfad(kanal)
    daten = {
        "zeit": zeit.isoformat(timespec="seconds"),
        "ende": upload_limit_ende(zeit).isoformat(timespec="seconds"),
        "grund": kurz(grund, 300),
    }
    if kanal is not None:
        daten["kanal"] = kanal
    write_json(pfad, daten)
    return pfad


# ---------- Upload-Pause: Tage ohne jeden Upload in data/upload_pause.txt ----------

def _pausentage(pfad):
    """Menge der Pausentage (YYYY-MM-DD, Europe/Berlin) aus einer Pausen-Datei.

    Ein Datum pro Zeile; alles ab # ist Kommentar. Fehlt die Datei oder steht nur Kommentar
    drin, ist die Menge leer (keine Pause).
    """
    tage = set()
    try:
        with open(pfad, encoding="utf-8") as f:
            for zeile in f:
                s = zeile.split("#", 1)[0].strip()
                if len(s) == 10 and s[4] == "-" and s[7] == "-" and s.replace("-", "").isdigit():
                    tage.add(s)
    except OSError:
        pass
    return tage


def pause_tage():
    """Menge der Pausentage (YYYY-MM-DD, Europe/Berlin) aus data/upload_pause.txt."""
    return _pausentage(PAUSE_DATEI)


def tiktok_pause_tage():
    """Menge der TikTok-Pausentage (YYYY-MM-DD, Europe/Berlin) aus data/tiktok_pause.txt."""
    return _pausentage(TIKTOK_PAUSE_DATEI)


def _tag_oder_heute(datum=None, jetzt=None):
    """Tag (YYYY-MM-DD, Europe/Berlin) fuer die Pausen-Pruefung; None, wenn datum unbrauchbar ist.

    datum darf ein reines Datum (YYYY-MM-DD) oder ein ISO-Zeitstempel sein; fehlt es, gilt
    der heutige Tag in Europe/Berlin. So sperrt derselbe Pausentag auch geplante Slots
    (publish_at), die auf diesen Tag fallen.
    """
    if datum is None:
        jetzt = jetzt or datetime.now(timezone.utc)
        return jetzt.astimezone(BERLIN).date().isoformat()
    return tag(datum) or None


def pause_grund(datum=None, jetzt=None):
    """Text, wenn an dem Tag (Europe/Berlin) kein Upload sein darf, sonst "".

    Gilt fuer alles: YouTube, Ranking, Longform und TikTok (data/upload_pause.txt).
    """
    tag_wert = _tag_oder_heute(datum, jetzt)
    if not tag_wert:
        return ""
    if tag_wert in pause_tage():
        return f"Upload-Pause am {tag_wert} (data/upload_pause.txt)"
    return ""


def tiktok_pause_grund(datum=None, jetzt=None):
    """Text, wenn an dem Tag (Europe/Berlin) nur TikTok pausiert, sonst "".

    Liest data/tiktok_pause.txt (gleiche Form wie data/upload_pause.txt). YouTube, Ranking
    und Longform laufen an diesen Tagen normal weiter.
    """
    tag_wert = _tag_oder_heute(datum, jetzt)
    if not tag_wert:
        return ""
    if tag_wert in tiktok_pause_tage():
        return f"TikTok-Pause am {tag_wert} (data/tiktok_pause.txt)"
    return ""


def git_pull(timeout=180):
    """Holt den neuesten main-Stand (pull --rebase). Gibt True zurueck, wenn es geklappt hat."""
    _git_config_once()
    r = sh(["git", "pull", "--rebase", "--autostash", "origin", "main"], timeout=timeout)
    if r.returncode != 0:
        sh(["git", "rebase", "--abort"])
        print("git pull fehlgeschlagen:", kurz(r.stderr or r.stdout))
        return False
    return True


def summary(markdown):
    """Schreibt in die Zusammenfassung des Workflow-Laufs (lokal einfach nichts)."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n")
    except OSError:
        pass


def _ohne_secret(text):
    """Fehlermeldungen von Zugangsdaten befreien, bevor sie ins Log oder in die Zusammenfassung
    gehen. Das Repo und die Logs sind oeffentlich. Sehr kurze Werte werden nicht ersetzt, sonst
    wuerden normale Woerter zerstoert."""
    text = str(text)
    namen = set(("YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "GEMINI_API_KEY", "GH_TOKEN",
                 "ZERNIO_API_KEY"))
    # Auch zusaetzliche Kanaele (z. B. YT2_CLIENT_SECRET, YT2_REFRESH_TOKEN) und kuenftige
    # Secrets mit denselben Endungen werden entfernt.
    namen.update(n for n in os.environ
                 if n.endswith(("_CLIENT_SECRET", "_REFRESH_TOKEN", "_API_KEY")))
    for name in sorted(namen):
        wert = os.environ.get(name)
        if wert and len(wert) >= 8:
            text = text.replace(wert, "***")
    return text


def kurz(text, laenge=300):
    return _ohne_secret(text).strip()[:laenge]


# ---------- pending: eine Datei pro gestartetem Lauf ----------

def pending_files():
    return sorted(glob.glob(os.path.join(PENDING_DIR, "*.json")))


def load_pending():
    out = []
    for path in pending_files():
        d = read_json(path, None)
        if isinstance(d, dict) and d.get("run_id"):
            d["_path"] = path
            out.append(d)
    return out


def pending_vods():
    return {str(p.get("vod_id")) for p in load_pending() if p.get("vod_id")}


# ---------- Versuche pro VOD (bleiben erhalten, wenn eine pending-Datei entfernt wird) ----------

def load_versuche():
    d = read_json(VERSUCHE, {})
    return d if isinstance(d, dict) else {}


def save_versuche(d):
    write_json(VERSUCHE, d)


# ---------- data/processed_vods.txt ----------

def processed_ids():
    try:
        with open(PROCESSED, encoding="utf-8") as f:
            return {x for x in f.read().split() if x}
    except OSError:
        return set()


def add_processed(vod_id):
    """Traegt ein VOD ein. Gibt False zurueck, wenn es schon drin stand."""
    vod_id = str(vod_id)
    ids = processed_ids()
    if not vod_id or vod_id in ids:
        return False
    ids.add(vod_id)
    os.makedirs(os.path.dirname(PROCESSED), exist_ok=True)
    with open(PROCESSED, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(ids)) + "\n")
    return True


# ---------- data/uploads: eine Datei pro Upload(-Versuch) ----------

def upload_files():
    out = []
    for path in sorted(glob.glob(os.path.join(UPLOADS_DIR, "*.json"))):
        d = read_json(path, None)
        if isinstance(d, dict):
            d["_path"] = path
            out.append(d)
    return out


def upload_key(d):
    """Eindeutiger Schluessel eines Uploads: video_id, sonst Lauf + Clipname."""
    if d.get("video_id"):
        return f"video:{d['video_id']}"
    return f"datei:{os.path.basename(d.get('_path', ''))}"


def versuch_nummer(g):
    """attempt eines Gruppen-Ergebnisses als ganze Zahl; unbrauchbare Werte zaehlen als 1."""
    try:
        return int(g.get("attempt") or 1)
    except (TypeError, ValueError):
        return 1


def gruppen_clips():
    """Alle Clip-Ergebnisse aus data/gruppen/ (aeltere Versuche werden von spaeteren ueberschrieben)."""
    ergebnisse = []
    for path in glob.glob(os.path.join(GRUPPEN_DIR, "*.json")):
        g = read_json(path, None)
        if isinstance(g, dict):
            ergebnisse.append(g)
    ergebnisse.sort(key=lambda g: (
        str(g.get("workflow_run", "")),
        versuch_nummer(g),
        str(g.get("gruppe", "")),
    ))
    out = []
    for g in ergebnisse:
        out.extend(c for c in (g.get("clips") or []) if isinstance(c, dict))
    return out


def endgueltige_clip_keys():
    """(run_id, clip) aller Clips, die hochgeladen oder endgueltig abgelehnt sind."""
    keys = set()
    for d in upload_files():
        if d.get("status") == STATUS_FERTIG and d.get("run_id") and d.get("clip"):
            keys.add((str(d["run_id"]), str(d["clip"])))
    for c in gruppen_clips():
        if c.get("status") in (STATUS_HOCHGELADEN, STATUS_ABGELEHNT) and c.get("run_id") and c.get("clip"):
            keys.add((str(c["run_id"]), str(c["clip"])))
    return keys


def clip_zustand(upload, gruppe):
    """Zustand eines gewaehlten Clips aus Upload-Datei und Gruppen-Ergebnis.

    erledigt: hochgeladen oder endgueltig abgelehnt (blockiert den Lauf nicht)
    unklar:   "laeuft" steht noch (blockiert nicht, wird aber gemeldet)
    offen:    nie versucht oder mit Fehler abgebrochen (Lauf bleibt pending)
    """
    # Das Gruppen-Ergebnis zuerst: "fertig" und "hochgeladen" werden zwar zusammen committet,
    # aber wenn nur das Ergebnis durchkam, ist der Clip trotzdem erledigt.
    if isinstance(gruppe, dict) and gruppe.get("status") in (STATUS_HOCHGELADEN, STATUS_ABGELEHNT):
        return ERLEDIGT
    if isinstance(upload, dict):
        if upload.get("status") == STATUS_FERTIG:
            return ERLEDIGT
        if upload.get("status") == STATUS_LAEUFT:
            return STATUS_UNKLAR
    return OFFEN


def row_of(d):
    """Die Zeile fuer data/uploads.jsonl aus einer Upload-Datei (nur die festen Felder)."""
    return {name: d.get(name) for name in ROW_FIELDS}


def jsonl_rows():
    rows = []
    try:
        with open(UPLOADS_JSONL, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def write_jsonl(rows):
    os.makedirs(os.path.dirname(UPLOADS_JSONL) or ".", exist_ok=True)
    with open(UPLOADS_JSONL, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def ranking_rows():
    """Zeilen aus data/ranking.jsonl (kaputte Zeilen und fehlende Datei werden toleriert)."""
    rows = []
    try:
        with open(RANKING_JSONL, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def append_ranking_row(row):
    os.makedirs(os.path.dirname(RANKING_JSONL) or ".", exist_ok=True)
    with open(RANKING_JSONL, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def ranking_files():
    out = []
    for path in sorted(glob.glob(os.path.join(RANKING_DIR, "*.json"))):
        d = read_json(path, None)
        if isinstance(d, dict):
            d["_path"] = path
            out.append(d)
    return out


def longform_rows():
    """Zeilen aus data/longform.jsonl (kaputte Zeilen und fehlende Datei werden toleriert)."""
    rows = []
    try:
        with open(LONGFORM_JSONL, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def append_longform_rows(rows):
    """Haengt mehrere Zeilen an data/longform.jsonl an (eine JSON-Zeile pro Clip)."""
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return
    os.makedirs(os.path.dirname(LONGFORM_JSONL) or ".", exist_ok=True)
    with open(LONGFORM_JSONL, "a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def append_longform_row(row):
    append_longform_rows([row])


def longform_files():
    out = []
    for path in sorted(glob.glob(os.path.join(LONGFORM_DIR, "*.json"))):
        d = read_json(path, None)
        if isinstance(d, dict):
            d["_path"] = path
            out.append(d)
    return out


def append_upload_row(row):
    """Haengt eine Upload-Zeile (z. B. Longform) an data/uploads.jsonl an, falls die video_id fehlt."""
    if not isinstance(row, dict):
        return False
    vid = row.get("video_id")
    if vid and any(str(r.get("video_id")) == str(vid) for r in jsonl_rows()):
        return False
    os.makedirs(os.path.dirname(UPLOADS_JSONL) or ".", exist_ok=True)
    with open(UPLOADS_JSONL, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


# ---------- Git: committen und pushen, bei Konflikt pull --rebase und erneut ----------

def _git_config_once():
    if sh(["git", "config", "user.name"]).stdout.strip():
        return
    sh(["git", "config", "user.name", "github-actions"])
    sh(["git", "config", "user.email", "actions@github.com"])


def _git_pfad_ok(path):
    """True, wenn git den Pfad kennt: er existiert oder es gibt getrackte Dateien darunter.
    Sonst wuerde `git add` mit einem pathspec-Fehler den ganzen Aufruf abbrechen."""
    if os.path.exists(path):
        return True
    return bool(sh(["git", "ls-files", "--", path]).stdout.strip())


def commit_push(paths, message, retries=6):
    """Commits die genannten Pfade und pusht sie.

    Wird der Push abgelehnt, wird mit pull --rebase der neueste main geholt und erneut versucht.
    Es wird nie force-gepusht. Gibt True zurueck, wenn der Stand im Remote liegt.
    """
    _git_config_once()
    paths = [p for p in paths if p and _git_pfad_ok(p)]
    if not paths:
        return True
    add = sh(["git", "add", "-A", "--"] + paths)
    if add.returncode != 0:
        print("git add fehlgeschlagen:", kurz(add.stderr or add.stdout))
        return False
    if sh(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        return True
    c = sh(["git", "commit", "-m", message])
    if c.returncode != 0:
        print("git commit fehlgeschlagen:", kurz(c.stderr or c.stdout))
        return False
    for versuch in range(retries):
        # HEAD:main statt nur push: haengt nicht davon ab, ob der Branch einen Upstream hat.
        if sh(["git", "push", "origin", "HEAD:main"], timeout=180).returncode == 0:
            return True
        pr = sh(["git", "pull", "--rebase", "--autostash", "origin", "main"], timeout=180)
        if pr.returncode != 0:
            sh(["git", "rebase", "--abort"])
            print("pull --rebase fehlgeschlagen:", kurz(pr.stderr or pr.stdout))
        time.sleep(2 * (versuch + 1))
    print(f"git push nach {retries} Versuchen fehlgeschlagen: {message}")
    return False


# ---------- gh: Laeufe abfragen und starten ----------

def list_runs(workflow, limit=100, event=None):
    """Laeufe eines Workflows als Liste; None, wenn die Abfrage scheitert."""
    args = [
        "run", "list", "--workflow", workflow, "--limit", str(limit),
        "--json", "databaseId,status,conclusion,displayTitle,createdAt,event",
    ]
    if event:
        args += ["--event", event]
    r = gh(args)
    if r.returncode != 0:
        print("gh run list fehlgeschlagen:", kurz(r.stderr or r.stdout))
        return None
    try:
        data = json.loads(r.stdout or "[]")
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def active_runs(workflow, limit=100):
    """Laeufe, die noch laufen, warten oder in der Warteschlange stehen."""
    runs = list_runs(workflow, limit=limit)
    if runs is None:
        return None
    return [x for x in runs if (x.get("status") or "").lower() != "completed"]


def start_workflow(workflow):
    args = ["workflow", "run", workflow, "--ref", "main"]
    if repo():
        args += ["-R", repo()]
    r = gh(args)
    return r.returncode == 0, kurz(r.stderr or r.stdout)


def run_state(run_id):
    """Status und Ergebnis eines Laufs; None, wenn die Abfrage scheitert."""
    r = gh(["run", "view", str(run_id), "--json", "status,conclusion"])
    if r.returncode != 0:
        return None
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def artifacts_of(run_id):
    """dict Name -> abgelaufen (True/False); None, wenn die Abfrage scheitert."""
    if not repo():
        return None
    r = gh([
        "api", f"repos/{repo()}/actions/runs/{run_id}/artifacts", "--paginate",
        "--jq", '.artifacts[] | "\\(.name)\\t\\(.expired)"',
    ])
    if r.returncode != 0:
        print("Artefakt-Abfrage fehlgeschlagen:", kurz(r.stderr or r.stdout))
        return None
    out = {}
    for line in r.stdout.splitlines():
        if "\t" in line:
            name, abgelaufen = line.split("\t", 1)
            out[name] = abgelaufen.strip().lower() == "true"
    return out

