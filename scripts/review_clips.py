"""Zweite Runde: Gemini schaut sich den Kandidaten als Video an, entscheidet ueber Behalten oder
Aussortieren, korrigiert den Titel, erkennt das Spiel und legt Anfang und Ende (10 bis 45 Sekunden,
nur mit braucht_ueberlaenge bis 90) endgueltig fest. Echter Leerlauf am Anfang wird abgeschnitten;
vor dem Hoehepunkt bleiben hoechstens 8 Sekunden Aufbau stehen (Ziel etwa 6 Sekunden), nach dem
Hoehepunkt etwa 5 Sekunden (hoechstens 8 Sekunden). Dazu
vergibt Gemini vier Einzelnoten (hook,
verstaendlich, pointe, emotion); hook und verstaendlich muessen mindestens REVIEW_MIN_HOOK bzw.
REVIEW_MIN_VERSTAENDLICH erreichen, sonst wird der Clip aussortiert.

Aufruf: python scripts/review_clips.py raw.mp4 data/latest.json review.json trimmed.mp4

raw.mp4 ist der Ausschnitt mit Puffer um den Kandidaten (siehe pick_clips.py). Die Zeiten kommen
ueber Umgebungsvariablen, weil der Workflow sie aus der Matrix hat:
  SEG_START_SEC    Start von raw.mp4 im VOD (Sekunden)
  CLIP_START_SEC   vorgeschlagener Start im VOD
  CLIP_END_SEC     vorgeschlagenes Ende im VOD
  CLIP_TITLE       vorgeschlagener Titel
  CLIP_KIND        vorgeschlagene Art
  CLIP_STREAMER    Name des Streamers fuer den Titel (optional; fehlt er, entsteht der Titel ohne
                   Namen und das Skript bricht nicht ab)
  REVIEW_MIN       Mindestpunktzahl fuer "behalten", Standard 7
  REVIEW_MIN_HOOK  Mindestnote fuer den Hook, Standard 5
  REVIEW_MIN_VERSTAENDLICH  Mindestnote fuer Verstaendlichkeit ohne Vorwissen, Standard 5

Der Titel wird in der Sprache aus latest.json ("language") verlangt: der Name des Streamers
(CLIP_STREAMER) vorne, danach der konkrete Anlass, hoechstens 9 Woerter und 60 Zeichen. Ist
die Sprache dort nicht zugeordnet, gilt die im Transkript gesprochene Sprache, nie
stillschweigend Deutsch.
Schreibt review.json (mit "sprache" = Sprachcode aus latest.json; fehlt er, ist er leer oder
"unbekannt", bleibt das Feld leer und Whisper erkennt die Sprache selbst) und (nur wenn der Clip
behalten wird)
trimmed.mp4. Ebenso stehen in review.json das Spiel ("spiel", leer wenn unklar; wird nicht
geraten), das Event ("event"), der Situations-Tag ("situations_tag" aus fester Liste oder leer),
der Gemini-Titel roh ("title_roh"), der Hook-Satz ("hook_text", hoechstens 5 bis 6 Woerter),
der Hoehepunkt "peak_start" (Sekunden relativ zum geschnittenen Clip) und der Start des Hoehepunkts
fuer das Intro: "intro_start" = Sekunden im geschnittenen Clip,
"intro_start_abs" = Sekunden im VOD, "intro_quelle" = gemini|laut|zu_kurz. Liefert Gemini keinen
Hoehepunkt, wird die lauteste Stelle ueber die Introlaenge (INTRO_LEN) des Clips genommen. Ist Gemini
nicht erreichbar, bleibt "hook_text" leer (dann nimmt das Intro den Titel). Das Skript bricht
deswegen nicht ab.

Schnitte im Clip (Modul clipschnitt.py, Umschalter SCHNITT, Standard an): Gemini darf in "schnitte"
hoechstens 2 Leerlauf-Stellen nennen (auf der Zeitachse des Videos, also wie start/end/peak_start).
Der Code rechnet sie auf den Clip um, rastet die Grenzen auf Wortgrenzen/Sprechpausen ein und
prueft die Regeln (mindestens 2,0 s, Schutz um peak_start, letzte 3 s, Rest mindestens 8 s).
Danach wird das Video per ffmpeg geschnitten (kurze Audio-Blenden von 0,06 s) und ERST DANACH von
finalize.py transkribiert und mit Untertiteln gerendert. Alle Zeitwerte in review.json
(peak_start, intro_start, laenge) beziehen sich danach auf die neue Zeitachse; zusaetzlich stehen
"schnitte", "laenge_vor_schnitt" und "laenge_nach_schnitt" in review.json.
"""
from array import array
from itertools import accumulate

import json
import os
import shutil
import subprocess
import sys
import tempfile

from beispiele import hinweis
from gemini import ask, video_part
from sprachen import erkannter_code, titel_hinweis, titel_sprache
from titel import SITUATIONS_TAGS, UMLAUTE_HINWEIS, situations_tag
from pruefstatus import (
    NICHT_GEPRUEFT, darf_veroeffentlicht_werden, frage_mit_wiederholung, log_status,
    status_aus_keep,
)
import anzeigenamen
import clipschnitt

raw, latest, out_json, out_mp4 = sys.argv[1:5]

SEG_START = float(os.environ["SEG_START_SEC"])
CLIP_START = float(os.environ["CLIP_START_SEC"])
CLIP_END = float(os.environ["CLIP_END_SEC"])
TITLE = os.environ.get("CLIP_TITLE", "clip")
KIND = os.environ.get("CLIP_KIND", "")
# Name des Streamers fuer den Titel (aus dem Job-Env von auto_clips.yml). Fehlt er, wird der Titel
# ohne Namen geschrieben; das ist kein Grund abzubrechen.
STREAMER = os.environ.get("CLIP_STREAMER", "").strip()
# Anzeigename: Ueberschreib-Datei bzw. Twitch-API, sonst der uebergebene Name.
ANZEIGENAME = anzeigenamen.anzeigename(STREAMER) if STREAMER else ""
STREAMER_HINWEIS = (
    f'Der Anzeigename des Streamers ist "{ANZEIGENAME}" (nicht der Login). Der Titel beginnt mit '
    f'"{ANZEIGENAME}: " und danach kommt die Situation. Nur den Anzeigenamen verwenden.'
    if ANZEIGENAME else
    "Der Name des Streamers ist nicht bekannt. Nenne im Titel keinen Namen."
)
# VOD-Titel und Kategorie von Twitch (Helix /videos): Quelle fuer Spiel und Event im Titel.
VOD_INFO = anzeigenamen.vod_info(
    vod_id=os.environ.get("VOD_ID", ""), vod_url=os.environ.get("VOD_URL", "")
)
VOD_INFO_HINWEIS = (
    "Angaben von Twitch zu diesem VOD (duerfen als Quelle fuer Spiel und Event im Titel genutzt "
    "werden):\n"
    f"- VOD-Titel: {VOD_INFO.get('titel') or '(unbekannt)'}\n"
    f"- Kategorie: {VOD_INFO.get('kategorie') or '(unbekannt)'}"
)
TAGS_LISTE = ", ".join(SITUATIONS_TAGS)
HOOK_ARTEN = ("Frage", "Behauptung", "Cliffhanger", "Beschreibung")


def hook_art_wert(wert, hook_text=""):
    """Normalisierte hook_art (Frage/Behauptung/Cliffhanger/Beschreibung) oder leer."""
    text = str(wert or "").strip().lower()
    for art in HOOK_ARTEN:
        if text == art.lower():
            return art
    return "Beschreibung" if str(hook_text or "").strip() else ""
def _data_quality_aus_env():
    """Datenqualitaet der ersten Runde (CLIP_DATA_QUALITY als JSON) oder {}."""
    roh = os.environ.get("CLIP_DATA_QUALITY", "").strip()
    if not roh:
        return {}
    try:
        wert = json.loads(roh)
    except ValueError:
        return {}
    return wert if isinstance(wert, dict) else {}


CLIP_DATA_QUALITY = _data_quality_aus_env()
MIN_SCORE = float(os.environ.get("REVIEW_MIN", "7"))
MIN_HOOK = float(os.environ.get("REVIEW_MIN_HOOK", "5"))
MIN_VERSTAENDLICH = float(os.environ.get("REVIEW_MIN_VERSTAENDLICH", "5"))
MIN_LEN, MAX_LEN, HARD_MAX_LEN = 10.0, 45.0, 90.0
TALK_KINDS = {"story", "gespraech"}
INTRO_LEN = 2.5  # so lang ist das Intro vor jedem fertigen Clip
SCHNITT_AN = clipschnitt.schnitt_an()  # Leerlauf-Schnitte im Clip (Standard: an)
MAX_VORLAUF = 8.0  # hoechstens so viele Sekunden vor dem Hoehepunkt beginnen
ZIEL_VORLAUF = 6.0  # etwa so viele Sekunden vor dem Hoehepunkt beginnen
ZIEL_NACHLAUF = 5.0  # etwa so viele Sekunden nach dem Hoehepunkt enden
MAX_NACHLAUF = 8.0  # hoechstens so viele Sekunden nach dem Hoehepunkt enden


def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def lauteste_stelle(path, s, e, fenster=INTRO_LEN):
    """Start der lautesten fenster-Sekunden-Stelle (Standard INTRO_LEN) in [s, e) - Rueckfall fuers Intro.

    Liest den Ton als rohe 16-bit-Werte (kein numpy noetig) und sucht das Fenster mit der meisten
    Energie in Schritten von 50 ms.
    """
    sr = 8000
    laenge = max(0.0, e - s)
    if laenge < fenster:
        return 0.0
    roh = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{s:.2f}", "-i", path, "-t", f"{laenge:.2f}",
         "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        check=True, capture_output=True,
    ).stdout
    werte = array("h")
    werte.frombytes(roh[: len(roh) // 2 * 2])
    n = int(fenster * sr)
    if len(werte) < n:
        return 0.0
    quadrate = list(accumulate((float(x) * x for x in werte), initial=0.0))
    schritt = max(1, sr // 20)
    bester, bester_i = -1.0, 0
    for i in range(0, len(werte) - n + 1, schritt):
        energie = quadrate[i + n] - quadrate[i]
        if energie > bester:
            bester, bester_i = energie, i
    return round(min(bester_i / sr, laenge - fenster), 2)


def intro_punkt(peak, s, e, path):
    """(Start des Intros im geschnittenen Clip, Quelle). Ohne Hoehepunkt die lauteste Stelle."""
    laenge = max(0.0, e - s)
    if laenge < INTRO_LEN:
        return 0.0, "zu_kurz"
    if peak is not None:
        return round(min(max(0.0, peak - s), laenge - INTRO_LEN), 2), "gemini"
    try:
        return lauteste_stelle(path, s, e), "laut"
    except (Exception, subprocess.SubprocessError) as ex:  # noqa: BLE001
        print("Lautstaerke fuer das Intro nicht messbar:", str(ex)[:200])
        return 0.0, "zu_kurz"


def fit_length(s, e, dur, erlaubt, seg_starts):
    """Bringt [s, e] in MIN_LEN bis erlaubt Sekunden und innerhalb von 0..dur. None, wenn es nicht geht."""
    s, e = max(0.0, s), min(dur, e)
    if e - s > erlaubt:
        # zu lang: Ende behalten und vorne kuerzen, sonst faellt die Pointe weg. Wenn moeglich auf
        # den naechsten Segmentanfang einrasten, solange die Mindestlaenge bleibt.
        s = e - erlaubt
        nxt = [x for x in seg_starts if s < x <= e - MIN_LEN]
        if nxt:
            s = min(nxt)
    if e - s < MIN_LEN:
        e = min(dur, s + MIN_LEN)
        if e - s < MIN_LEN:
            s = max(0.0, e - MIN_LEN)
    if e - s < MIN_LEN - 0.01:
        return None
    return s, e


def vorlauf_kuerzen(s, e, peak, seg_starts):
    """Kuerzt den Start auf hoechstens MAX_VORLAUF Sekunden vor peak, wenn peak im Clip liegt.

    Bevorzugt einen Segmentanfang zwischen peak-MAX_VORLAUF und peak-4.0 (moeglichst nah an
    ZIEL_VORLAUF davor), sonst genau peak-MAX_VORLAUF. Der Clip bleibt mindestens MIN_LEN lang:
    dafuer wird der Start notfalls frueher gelassen, nicht das Ende verlaengert. Ohne gueltiges
    peak keine Aenderung.
    """
    if peak is None or not (s <= peak <= e) or peak - s <= MAX_VORLAUF:
        return s
    # nicht unter MIN_LEN kuerzen; lieber den Start frueher lassen als das Ende verlaengern
    spaetestens = e - MIN_LEN
    kandidaten = [x for x in seg_starts if peak - MAX_VORLAUF <= x <= min(peak - 4.0, spaetestens)]
    if kandidaten:
        neu = min(kandidaten, key=lambda x: abs(x - (peak - ZIEL_VORLAUF)))
    else:
        neu = min(peak - MAX_VORLAUF, spaetestens)
    return max(0.0, neu)


def nachlauf_kuerzen(e, peak, seg_ends, s=0.0):
    """Kuerzt das Ende auf hoechstens MAX_NACHLAUF Sekunden nach peak, wenn peak im Clip liegt.

    Bevorzugt das letzte Segmentende zwischen peak+ZIEL_NACHLAUF und peak+MAX_NACHLAUF, sonst
    genau peak+MAX_NACHLAUF. s ist der Clipstart; der Clip darf durch das Kuerzen nicht unter
    MIN_LEN fallen, sonst bleibt das Ende unveraendert. Ohne gueltiges peak keine Aenderung.
    """
    if peak is None or not (s <= peak <= e) or e - peak <= MAX_NACHLAUF:
        return e
    kandidaten = [x for x in seg_ends if peak + ZIEL_NACHLAUF <= x <= peak + MAX_NACHLAUF]
    neu = max(kandidaten) if kandidaten else peak + MAX_NACHLAUF
    if neu - s < MIN_LEN:
        return e  # sonst wuerde der Clip unter MIN_LEN fallen
    return neu


dur = probe_duration(raw)

# Transkript-Ausschnitt mit Zeiten relativ zum Video (0 = Anfang von raw.mp4)
with open(latest, encoding="utf-8") as f:
    d = json.load(f)
# "sprache" geht nach review.json und von dort als FINAL_WHISPER_LANG an finalize.py. Ist in
# latest.json keine Sprache erkannt (Feld fehlt, leer oder "unbekannt"), bleibt der Wert leer und
# finalize.py laesst Whisper die Sprache selbst erkennen; "de" wird hier nie als Standard gesetzt.
# Fuer die Titel zaehlt derselbe Code: ein unbekannter Code wird nicht als Deutsch behandelt.
LANG_ERKANNT = erkannter_code(d.get("language"))
TITEL_HINWEIS = titel_hinweis(LANG_ERKANNT)
TITEL_SPRACHE = titel_sprache(LANG_ERKANNT)

# Eigene Beispiel-Clips als Hinweis fuer den Prompt; leer, wenn data/beispiele.jsonl fehlt.
VORBILDER = hinweis()
lines, seg_starts, seg_ends = [], [], []
for x in d["transcript"]:
    rs, re_ = x["start"] - SEG_START, x["end"] - SEG_START
    if x["text"] and re_ > 0 and rs < dur:
        lines.append(f"[{max(0, rs):.1f}-{min(dur, re_):.1f}] {x['text']}")
        if rs > 0:
            seg_starts.append(rs)
        seg_ends.append(min(dur, re_))
seg_starts.sort()
seg_ends.sort()
transcript = "\n".join(lines) or "(kein Text)"

# Der Vorschlag der ersten Runde ist der Rueckfallplan (Gemini nicht erreichbar oder Zeiten
# unbrauchbar) und bleibt bis HARD_MAX_LEN unveraendert.
plan_s, plan_e = CLIP_START - SEG_START, CLIP_END - SEG_START
plan = fit_length(plan_s, plan_e, dur, HARD_MAX_LEN, seg_starts) or (0.0, min(dur, HARD_MAX_LEN))

# kleine Vorschau fuer Gemini (niedrige Aufloesung, damit die Anfrage klein bleibt)
def make_preview(src, dst, height, crf):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", f"scale=-2:{height}", "-r", "12",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
         "-c:a", "aac", "-b:a", "48k", "-ac", "1", dst],
        check=True,
    )


tmp = tempfile.mkdtemp()
preview = os.path.join(tmp, "preview.mp4")
make_preview(raw, preview, 360, 32)
# Die Ausschnitte sind jetzt bis ca. 143 s lang, damit wird die Vorschau zu gross fuer inline
# (gemini.video_part erlaubt nur 15 MB). Dann kleiner neu kodieren und die Groesse erneut pruefen.
if os.path.getsize(preview) > 14 * 1024 * 1024:
    print(f"Vorschau zu gross ({os.path.getsize(preview) / 1024 / 1024:.1f} MB), kodiere kleiner")
    make_preview(raw, preview, 240, 36)
    print(f"Vorschau jetzt {os.path.getsize(preview) / 1024 / 1024:.1f} MB")

prompt = f"""Du bist ein sehr strenger Editor fuer YouTube Shorts und TikToks aus Twitch-Streams.
Du siehst ein Video von {dur:.0f} Sekunden (Sekunde 0 = Anfang des Videos) mit Ton.
{TITEL_HINWEIS}
{UMLAUTE_HINWEIS}
{VOD_INFO_HINWEIS}
Daraus soll EIN Short werden.
Eine erste Auswahl hat diesen Ausschnitt vorgeschlagen:
  Zeitraum: Sekunde {plan_s:.0f} bis {plan_e:.0f}
  Titel: {TITLE}
  Art: {KIND}
Die erste Auswahl hat nur das Transkript (und teils Chat-Daten) gesehen und kann falsch liegen.
Entscheide selbst, nachdem du Bild und Ton wirklich angesehen hast.

BEVOR du Titel und Hook schreibst, beantworte diese Fragen fuer dich intern (nicht als eigenes
Feld ausgeben):
1. Was ist das Interessanteste an der Situation?
2. Was weiss der Zuschauer am Anfang noch nicht?
3. Was soll erst spaeter aufgeloest werden?
Nutze diese Antworten fuer Titel und Hook. Der Hook soll Neugier erzeugen statt nur zu beschreiben
und darf die Pointe bzw. den Ausgang nicht verraten. Der Titel soll neugierig machen, aber ebenfalls
nichts verraten, was erst spaeter passiert.

WICHTIG ZUM ANFANG: Das Video hat viel Puffer vor dem vorgeschlagenen Start. Der eigentliche Anlass
kann VOR diesem Start liegen; such ihn auch dort. Der Clip soll etwa {ZIEL_VORLAUF:.0f} Sekunden vor
peak_start beginnen und hoechstens {MAX_VORLAUF:.0f} Sekunden vor peak_start. Der Aufbau, den ein
Fremder braucht, um die Pointe zu verstehen (Ausgangslage, Plan, Ansage, Anschleichen, Verfolgung,
steigende Spannung), gehoert nur insoweit in den Clip, wie er in diese hoechstens {MAX_VORLAUF:.0f}
Sekunden vor peak_start passt; er darf auch ruhiger sein. Was frueher liegt, bleibt draussen.
WICHTIG ZUM ENDE: Das Ende des Clips liegt etwa {ZIEL_NACHLAUF:.0f} Sekunden nach peak_start,
hoechstens {MAX_NACHLAUF:.0f} Sekunden, nie mitten im Satz. Der Clip soll nicht laenger auslaufen,
als die Pointe braucht.
Schneide nur echten Leerlauf ab, der nichts zur Pointe beitraegt (Menue, Ladebildschirm, Warten,
themenfremdes Reden). Der Clip soll in den ersten Sekunden neugierig machen. Setze start_langweilig
nur auf true, wenn du echten Leerlauf entfernt hast.

Transkript (Zeiten in Sekunden im Video):
{transcript}

{VORBILDER}Entscheide:
- keep: true nur, wenn im Video ein Moment ist, bei dem ein Fremder beim Scrollen haengen bleibt:
  echte Action im Bild, laute Reaktion, Lachen, Schreck, Chaos, eine klare Pointe. false, wenn der
  Streamer nur erzaehlt oder redet, wenn nichts Auffaelliges passiert, wenn der Moment nur mit
  Vorwissen funktioniert oder wenn das Bild leer oder langweilig ist (Menue, Ladebildschirm, Warten).
  Im Zweifel false. hook und verstaendlich muessen mindestens 5 sein, sonst wird der Clip aussortiert.
- score: 1 bis 10, wie sehr bleibt ein Fremder haengen. 8 bis 10 nur fuer Momente, die wirklich
  knallen. Ruhiges Reden hoechstens 4.
- Einzelnoten, jeweils 1 bis 10, streng und getrennt fuer den von dir gewaehlten Zeitraum beurteilt:
  hook = Interesse in den ersten 2,5 Sekunden. Ein spannender Aufbau (Anschleichen, Ansage, Plan) kann
  ein guter Hook sein, Menue oder Warten nicht. verstaendlich = ohne Vorwissen verstaendlich:
  erkennt ein Fremder, was passiert und warum es lustig oder spannend ist? 5 oder weniger, wenn man
  den Stream kennen muss. pointe = wie klar und befriedigend der Moment aufgeloest wird; ein Abbruch
  mitten im Satz ist eine schwache Pointe. emotion = wie stark die Reaktion in Bild und Ton ist
  (Lachen, Schreien, Schreck). Sei streng: 8 bis 10 nur, wenn es wirklich knallt.
- spiel: das Spiel, das im Video zu sehen ist, in ueblicher Schreibweise (zum Beispiel
  "Fortnite" oder "GTA V"). Wenn es aus Bild, Ton oder Transkript erkennbar ist, nenne es.
  Ist es wirklich unklar oder nicht zu sehen, gib einen leeren Text zurueck ("") und rate nichts
  dazu. Den VOD-Titel und die Kategorie von Twitch darfst du als Hinweis nutzen.
- event: Name des Events oder Formats, wenn es bekannt ist (z. B. "CraftAttack 14" oder
  "World Cup"). Den VOD-Titel von Twitch darfst du ausdruecklich als Quelle fuer Event-Namen
  nutzen. Keine erfundenen Events; wenn nichts bekannt ist, gib "" zurueck.
- situations_tag: genau einer aus dieser Liste {TAGS_LISTE} oder "" (leer), wenn keiner passt.
  Waehle den Tag, der am besten zu dem Moment passt, den du behaeltst.
- kind: genau eines von action, reaktion, witz, story, gespraech.
- title: Titel in {TITEL_SPRACHE}, reiner Text ohne Hashtags hoechstens 60 Zeichen. Regeln:
  - {STREAMER_HINWEIS}
  - Aufbau: "<Anzeigename>: <Situation>". Die Situation mit ein bis zwei starken Adjektiven oder
    Verben leicht uebertrieben, aber immer wahr sein: es muss wirklich im Clip passieren.
  - Spiel oder Event gehoert in den Titel, wenn es bekannt ist (z. B. "... bei CraftAttack 14").
    Keine erfundenen Namen, Spiele oder Events.
  - Echte Umlaute (ä, ö, ü, ß), nie ae/oe/ue/ss als Ersatz ("hört", nicht "hoert").
  - Keine reinen Adjektive wie "Epischer", "Unfassbarer", "Absoluter".
  - Keine Hashtags im title-Feld; die Hashtags kommen nur in die Beschreibung.
  - Er beschreibt genau das, was du in dem von dir gewaehlten Zeitraum siehst und hoerst. Wenn der
    vorgeschlagene Titel nicht passt oder in einer anderen Sprache ist, schreib einen neuen in
    {TITEL_SPRACHE}. Kein Titel, der etwas verspricht, was nicht kommt.
- hook_text: ein kurzer Satz in {TITEL_SPRACHE} (der Sprache des VODs), hoechstens 5 bis 6
  Woerter. Er soll Neugier erzeugen statt nur zu beschreiben, die Pointe und den Ausgang NICHT
  verraten und nichts versprechen, was nicht kommt. Er steht spaeter als Ueberschrift ueber der
  Video-Box (normale Gross-/Kleinschreibung, hoechstens zwei Zeilen).
- hook_art: genau eine Art aus {', '.join(HOOK_ARTEN)}: Frage = neugierige Frage, Behauptung =
  ueberraschende Aussage, Cliffhanger = bricht mitten in der Spannung ab, Beschreibung = beschreibt
  die Situation ohne Spoiler. Waehle die Art, die zu deinem hook_text passt.
- peak_start: Sekunde im Video, in der der Hoehepunkt beginnt (der Ausraster, der Schreck, das
  Lachen, der Treffer). Die Stelle muss in 2,5 Sekunden etwas zeigen, ohne die Aufloesung zu
  verraten. Nicht der Anfang der Vorgeschichte und nicht das Ende der Pointe.
- start, end: Sekunden im Video. Der Clip ist {MIN_LEN:.0f} bis {MAX_LEN:.0f} Sekunden lang (nur bei
  braucht_ueberlaenge bis {HARD_MAX_LEN:.0f}). Beginne etwa {ZIEL_VORLAUF:.0f} Sekunden vor peak_start
  und hoechstens {MAX_VORLAUF:.0f} Sekunden vor peak_start; der Aufbau, den ein Fremder fuer die
  Pointe braucht, gehoert nur insoweit in den Clip, wie er in dieses Zeitfenster passt. Kuerze
  lieber Leerlauf als diesen Aufbau, aber beginne nie mehr als {MAX_VORLAUF:.0f} Sekunden vor
  peak_start. Das Ende liegt etwa {ZIEL_NACHLAUF:.0f} Sekunden nach peak_start, hoechstens
  {MAX_NACHLAUF:.0f} Sekunden nach peak_start, nie mitten im Satz. Der Clip soll nicht laenger
  auslaufen, als die Pointe braucht.
- braucht_ueberlaenge: true nur, wenn die Pointe (oder was nach dem Hoehepunkt zu ihrem Verstaendnis
  noetig ist) laenger als {MAX_LEN:.0f} Sekunden braucht (bis {HARD_MAX_LEN:.0f}); sonst false.
  Laenger nie wegen Leerlauf, und der Anfang liegt trotzdem hoechstens {MAX_VORLAUF:.0f} Sekunden vor
  peak_start.
- start_langweilig: true, wenn der vorgeschlagene Anfang langweilig war und du ihn gekuerzt hast.
- schnitte: Liste von Stellen, die du aus dem Clip herausschneiden willst, weil sie echter
  Leerlauf sind: Warten, Fuellgeplauder ohne Handlung, Wiederholungen, Stille, Ladebildschirme.
  Keine Handlung, keine Pointe und keinen Aufbau hineinschneiden, den ein Fremder fuer die Pointe
  braucht. Jede Stelle ist ein Objekt {{"von": Sekunde, "bis": Sekunde, "grund": kurzer Text}}.
  "von" und "bis" sind Sekunden im Video (Sekunde 0 = Anfang des Videos, dieselbe Zeitachse wie
  start, end und peak_start). Hoechstens 2 Stellen, jede mindestens 2,0 Sekunden lang. Keine Stelle
  im Bereich peak_start minus 1,5 Sekunden bis peak_start plus 3 Sekunden und keine in den letzten
  3 Sekunden des Clips. Wenn nichts wirklich Leerlauf ist, gib eine leere Liste [] zurueck.
- reason: ein Satz, was im Clip passiert und warum du so entschieden hast.
"""

schema = {
    "type": "OBJECT",
    "properties": {
        "keep": {"type": "BOOLEAN"},
        "score": {"type": "INTEGER"},
        "kind": {"type": "STRING"},
        "spiel": {"type": "STRING"},
        "event": {"type": "STRING"},
        "situations_tag": {"type": "STRING"},
        "title": {"type": "STRING"},
        "hook_text": {"type": "STRING"},
        "hook_art": {"type": "STRING"},
        "peak_start": {"type": "NUMBER"},
        "start": {"type": "NUMBER"},
        "end": {"type": "NUMBER"},
        "start_langweilig": {"type": "BOOLEAN"},
        "braucht_ueberlaenge": {"type": "BOOLEAN"},
        "schnitte": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "von": {"type": "NUMBER"},
                    "bis": {"type": "NUMBER"},
                    "grund": {"type": "STRING"},
                },
                "required": ["von", "bis", "grund"],
            },
        },
        "hook": {"type": "INTEGER"},
        "verstaendlich": {"type": "INTEGER"},
        "pointe": {"type": "INTEGER"},
        "emotion": {"type": "INTEGER"},
        "reason": {"type": "STRING"},
    },
    "required": [
        "keep", "score", "kind", "spiel", "event", "situations_tag", "title", "hook_text",
        "hook_art", "peak_start", "start", "end", "start_langweilig",
        "braucht_ueberlaenge", "schnitte", "hook", "verstaendlich", "pointe", "emotion",
        "reason",
    ],
}

checked = True
pruefstatus_wert = NICHT_GEPRUEFT
slow_start = False
noten = {}
hook_text = ""
hook_art_gewaehlt = ""
spiel = ""
event = ""
situations_tag_gewaehlt = ""
peak = None
schnitte_roh = []
try:
    # Zentrale Wiederholung mit Backoff (pruefstatus.frage_mit_wiederholung): API-Fehler,
    # Timeout, leere oder ungueltige Antworten werden bis zu VERSUCHE Mal probiert.
    teile = [{"text": prompt}, video_part(preview)]
    ans, pruef_fehler = frage_mit_wiederholung(ask, teile, schema)
    if ans is None:
        raise RuntimeError(pruef_fehler or "Gemini-Pruefung fehlgeschlagen")
    score = float(ans["score"])
    kind = str(ans.get("kind", KIND)).strip().lower()
    title = str(ans.get("title") or TITLE).strip() or TITLE
    hook_text = str(ans.get("hook_text") or "").strip()
    hook_art_gewaehlt = hook_art_wert(ans.get("hook_art"), hook_text)
    spiel = str(ans.get("spiel") or "").strip()
    if spiel.lower() in ("unbekannt", "unklar", "keine", "keins", "n/a", "?", "-"):
        spiel = ""
    spiel = spiel[:60]
    event = str(ans.get("event") or "").strip()
    if event.lower() in ("unbekannt", "unklar", "keine", "keins", "n/a", "?", "-"):
        event = ""
    event = event[:60]
    situations_tag_gewaehlt = situations_tag(ans.get("situations_tag"))
    try:
        peak = float(ans["peak_start"])
    except (KeyError, TypeError, ValueError):
        peak = None  # dann nimmt intro_punkt die lauteste Stelle in Introlaenge
    reason = str(ans.get("reason", ""))
    slow_start = bool(ans.get("start_langweilig"))
    roh = ans.get("schnitte")
    schnitte_roh = roh if isinstance(roh, list) else []
    noten = {
        name: min(10, max(1, int(ans[name])))
        for name in ("hook", "verstaendlich", "pointe", "emotion")
    }
    keep = (
        bool(ans.get("keep")) and score >= MIN_SCORE and kind not in TALK_KINDS
        and noten["hook"] >= MIN_HOOK and noten["verstaendlich"] >= MIN_VERSTAENDLICH
    )
    erlaubt = HARD_MAX_LEN if ans.get("braucht_ueberlaenge") else MAX_LEN
    fit = fit_length(float(ans["start"]), float(ans["end"]), dur, erlaubt, seg_starts)
    if fit is None:
        fit = plan  # Gemini-Zeiten unbrauchbar: erste Auswahl behalten
    s, e = fit
    s = vorlauf_kuerzen(s, e, peak, seg_starts)
    e = nachlauf_kuerzen(e, peak, seg_ends, s)
    pruefstatus_wert = status_aus_keep(keep)
except (Exception, SystemExit) as ex:  # SystemExit kommt aus gemini.ask
    key = os.environ.get("GEMINI_API_KEY")
    msg = f"Pruefung fehlgeschlagen: {ex}"
    if key:
        msg = msg.replace(key, "***")
    print(msg[:300])
    checked = False
    pruefstatus_wert = NICHT_GEPRUEFT
    kept_msg = "Pruefung fehlgeschlagen (NICHT_GEPRUEFT), Zeiten und Titel der ersten Auswahl"
    # NICHT_GEPRUEFT wird NIE veroeffentlicht: keep bleibt false, die Metadaten bleiben stehen.
    keep, score, kind, title, reason = False, 0.0, KIND, TITLE, kept_msg
    s, e = plan
    hook_text = ""  # ohne Gemini kein Hook; finalize.py nimmt dann den Titel als Ueberschrift
    hook_art_gewaehlt = ""
    spiel = ""      # ohne Gemini kein Spiel (nichts raten)
    event = ""
    situations_tag_gewaehlt = ""
    peak = None     # ohne Gemini die lauteste Stelle in Introlaenge fuer das Intro
    schnitte_roh = []
    noten = {}

if checked:
    log_status(pruefstatus_wert)
else:
    log_status(pruefstatus_wert, "Gemini-Pruefung nach Wiederholungen fehlgeschlagen")
# Sicherheitsnetz: ohne BESTANDEN-Status wird nie ein Clip zum Veroeffentlichen behalten.
if not darf_veroeffentlicht_werden(pruefstatus_wert):
    keep = False

intro_start_alt, intro_quelle_alt = intro_punkt(peak, s, e, raw)
laenge_vor = max(0.0, e - s)
# peak_start relativ zum geschnittenen Clip (Sekunde 0 = Clipanfang), None ohne Gemini-Hoehepunkt.
peak_clip = None if peak is None else min(max(0.0, peak - s), laenge_vor)

# Wortzeitstempel relativ zum Clip (fuer das Einrasten der Schnittgrenzen); latest.json enthaelt
# die Zeiten im VOD, deshalb SEG_START und Clipstart s abziehen.
woerter_clip = []
for w in d.get("words") or []:
    if not isinstance(w, dict):
        continue
    try:
        ws = float(w["start"]) - SEG_START - s
        we = float(w["end"]) - SEG_START - s
    except (KeyError, TypeError, ValueError):
        continue
    if we > 0 and ws < laenge_vor:
        woerter_clip.append({"word": w.get("word", ""), "start": ws, "end": we})

# Geminis Schnitte liegen auf der Zeitachse des Videos; auf den Clip umrechnen und pruefen.
schnitte_kandidaten = []
for x in schnitte_roh:
    if not isinstance(x, dict):
        continue
    try:
        von, bis = float(x.get("von")) - s, float(x.get("bis")) - s
    except (TypeError, ValueError):
        continue
    schnitte_kandidaten.append({"von": round(von, 3), "bis": round(bis, 3),
                                "grund": str(x.get("grund") or "")})
schnitte = []
if keep and SCHNITT_AN:
    schnitte = clipschnitt.planen(schnitte_kandidaten, laenge_vor, peak_clip, woerter_clip)

if keep:
    roh_mp4 = os.path.join(tmp, "trim.mp4")
    # -ss vor -i bei Neu-Kodierung schneidet bildgenau
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{s:.2f}", "-i", raw, "-t", f"{laenge_vor:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", roh_mp4],
        check=True,
    )
    if schnitte:
        try:
            clipschnitt.anwenden(roh_mp4, out_mp4, schnitte, laenge_vor)
        except (Exception, subprocess.SubprocessError) as ex:  # noqa: BLE001
            print("Schnitte fehlgeschlagen, Clip bleibt ungeschnitten:", str(ex)[:200])
            schnitte = []
            shutil.copyfile(roh_mp4, out_mp4)
    else:
        shutil.copyfile(roh_mp4, out_mp4)

# Alle Zeiten danach auf die neue Zeitachse umrechnen (peak_start, intro_start, Laenge).
laenge_nach = round(max(0.0, laenge_vor - sum(c["bis"] - c["von"] for c in schnitte)), 3)
if peak is not None:
    peak_start_rel = round(min(max(0.0, clipschnitt.zeit_neu(peak_clip, schnitte)), laenge_nach), 2)
    intro_start_alt = clipschnitt.zeit_neu(intro_start_alt, schnitte)
else:
    peak_start_rel = None
if laenge_nach < INTRO_LEN:
    intro_start, intro_quelle = 0.0, "zu_kurz"
elif peak is not None:
    intro_start = round(min(max(0.0, peak_start_rel),
                             max(0.0, laenge_nach - INTRO_LEN)), 2)
    intro_quelle = "gemini"
else:
    intro_start = round(max(0.0, min(intro_start_alt, max(0.0, laenge_nach - INTRO_LEN))), 2)
    intro_quelle = intro_quelle_alt

data_quality = dict(CLIP_DATA_QUALITY)
data_quality["vision"] = "ok" if checked else "error"

result = {
    "sprache": LANG_ERKANNT,
    "keep": keep,
    "geprueft": checked,
    "pruefstatus": pruefstatus_wert,
    "data_quality": data_quality,
    "score": score,
    "kind": kind,
    "einzelnoten": noten,
    "spiel": spiel,
    "event": event,
    "situations_tag": situations_tag_gewaehlt,
    "title": title,
    "title_roh": title,
    "hook_text": hook_text,
    "hook_art": hook_art_gewaehlt,
    "title_vorher": TITLE,
    "reason": reason,
    "start_langweilig": slow_start,
    "start_verschoben": round(s - plan_s, 1),  # positiv = Anfang wurde gekuerzt
    "peak_start": peak_start_rel,
    "intro_start": intro_start,
    "intro_start_abs": round(SEG_START + s + intro_start, 2),
    "intro_quelle": intro_quelle,
    "start_rel": round(s, 2),
    "end_rel": round(e, 2),
    "start_abs": round(SEG_START + s, 2),
    "end_abs": round(SEG_START + e, 2),
    "laenge": round(laenge_nach, 1),
    "schnitte": schnitte,
    "laenge_vor_schnitt": round(laenge_vor, 1),
    "laenge_nach_schnitt": round(laenge_nach, 1),
}
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=1)
print(json.dumps(result, ensure_ascii=False))

if keep:
    if schnitte:
        print(f"geschnitten: {len(schnitte)} Stelle(n), {laenge_vor:.1f} -> {laenge_nach:.1f} s")
    print("zugeschnitten:", out_mp4, f"({laenge_nach:.1f} s)")
else:
    print("aussortiert:", title, f"(Score {score:.0f}, Art {kind}, Status {pruefstatus_wert})")
