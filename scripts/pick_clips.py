"""Waehlt Clip-Kandidaten aus dem Transkript und den Chat-Spitzen aus (erste Runde).

Aufruf: python scripts/pick_clips.py data/latest.json clips.json [chat_status.json]

Ablauf:
1. Signale sammeln: laute Stellen (Audio), Chat-Spitzen und Zuschauer-Clips (chat_moments aus
   chat_peaks.py). Rund um jedes Signal entsteht eine Zone (+/- 45 Sekunden). Gemini bekommt nur die
   staerksten Zonen mit ihrem Transkript, nicht mehr das ganze Transkript. Gibt es gar keine
   Signale, bekommt Gemini wie frueher das ganze Transkript.
2. Gemini nennt Kandidaten und schreibt die ersten und letzten Woerter jedes Clips woertlich ab.
3. Hier wird nachgeprueft: Diese Woerter werden im Wort-Transkript gesucht, Start und Ende rasten
   auf die echten Wortgrenzen ein. Stimmt es nicht, gibt es Punktabzug (nicht bei starkem Signal).
4. Die Bewertung wird nachgerechnet. Rang: Zuschauer-Clips und Chat vorn, dann Lautstaerke, dann
   Gemini aus dem Transkript. punkte = text + clip + chat + laut - abzug.
5. Die 5 staerksten Zuschauer-Momente aus latest.json ("top_clip_moments") gehen immer in die
   Videopruefung, auch wenn Gemini sie nicht nennt oder sie als Gerede gelten. Sie zaehlen zu
   MAX_CLIPS. Erst danach kommen die besten uebrigen ab MIN_FINAL dazu, ohne Ueberschneidung.
   Gibt es gar nichts, ist die Liste leer (der Workflow meldet dann "Keine guten Clips gefunden").

Die zweite Runde (review_clips.py) schaut sich jeden Kandidaten danach als Video an.

Optional (Umgebungsvariablen):
  MAX_CLIPS         hoechstens so viele Kandidaten gehen in die zweite Runde, Standard 15
  MIN_FINAL         Mindestpunktzahl nach dem Nachrechnen, Standard 4.0
  EXTRA_BEFORE_SEC  Puffer VOR jedem Kandidaten fuer die zweite Runde, Standard 45 (der Chat
                    reagiert verzoegert, Gemini kuerzt echten Leerlauf am Anfang wieder)
  EXTRA_AFTER_SEC   Puffer NACH jedem Kandidaten, Standard 8
  MAX_ZONES         so viele Zonen gehen hoechstens an Gemini, Standard 40
  CHAT_MIN_RATIO    ab diesem Anstieg gilt eine Chat-Spitze als Beleg fuer Action, Standard 3
  STREAMER          Name des Streamers fuer die Titel (im Job "analyze" gesetzt). Fehlt er, werden
                    die Titel ohne Namen geschrieben; die Auswahl bleibt davon unberuehrt.
"""
import bisect
import difflib
import json
import math
import os
import re
import sys

from beispiele import hinweis
from gemini import ask
from sprachen import erkannter_code, titel_hinweis, titel_sprache
from titel import UMLAUTE_HINWEIS
import anzeigenamen

src, dst = sys.argv[1], sys.argv[2]
STATUS_PFAD = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("CHAT_STATUS_FILE", "chat_status.json")
MAX_CLIPS = int(os.environ.get("MAX_CLIPS", "15"))
MIN_FINAL = float(os.environ.get("MIN_FINAL", "4.0"))
EXTRA_BEFORE = int(os.environ.get("EXTRA_BEFORE_SEC", "45"))
EXTRA_AFTER = int(os.environ.get("EXTRA_AFTER_SEC", os.environ.get("EXTRA_SEC", "8")))
MAX_ZONES = int(os.environ.get("MAX_ZONES", "40"))
CHAT_MIN_RATIO = float(os.environ.get("CHAT_MIN_RATIO", "3"))
CHAT_WEIGHT = float(os.environ.get("CHAT_WEIGHT", "1.4"))
LAUT_WEIGHT = float(os.environ.get("LAUT_WEIGHT", "0.5"))
ZONE_PAD = 45  # Sekunden Kontext um jedes Signal
MIN_LEN, MAX_LEN, HARD_MAX_LEN = 15, 45, 90  # Sekunden, 90 nur mit braucht_ueberlaenge
LEAD, TAIL = 0.5, 1.0  # Luft vor dem ersten und nach dem letzten Wort
MIN_MATCH = 0.6  # so aehnlich muessen abgeschriebene Woerter und Transkript mindestens sein
SEARCH = 25  # Sekunden um die Zeitangabe von Gemini herum wird nach den Woertern gesucht
TALK_KINDS = {"story", "gespraech"}  # Erzaehlen und Reden: wird abgewertet
ACTION_KINDS = {"action", "reaktion"}
TOP_MAX_LEN = 45  # so lang ist der Zeitraum eines Top-Zuschauermoments hoechstens
STRONG_CLIP = 1.8  # ab so vielen Clip-Punkten gibt es keinen Abzug fuer ungepruefte Zeiten
STRONG_CHAT = 5.0  # ab so starker Chat-Spitze ebenfalls nicht

with open(src, encoding="utf-8") as f:
    d = json.load(f)

# Titel werden in der Sprache des VODs geschrieben, die analyze.py in latest.json erkannt hat.
# Ein Code ausserhalb von sprachen.SPRACHNAMEN gilt nicht als Deutsch: dann zaehlt die im
# Transkript gesprochene Sprache (siehe sprachen.titel_hinweis).
LANG_ERKANNT = erkannter_code(d.get("language"))
TITEL_HINWEIS = titel_hinweis(LANG_ERKANNT)
TITEL_SPRACHE = titel_sprache(LANG_ERKANNT)

# Eigene Beispiel-Clips als Hinweis fuer den Prompt; leer, wenn data/beispiele.jsonl fehlt.
VORBILDER = hinweis()

# Name des Streamers fuer den Titel (Umgebungsvariable STREAMER, im Workflow gesetzt). Fehlt er,
# bleiben die Titel ohne Namen; abgebrochen wird deswegen nicht. Fuer Titel und Beschreibung
# zaehlt der Anzeigename (data/anzeigenamen.json, sonst Twitch-API, sonst der Login).
STREAMER = os.environ.get("STREAMER", "").strip()
ANZEIGENAME = os.environ.get("ANZEIGENAME", "").strip() or anzeigenamen.anzeigename(STREAMER)
STREAMER_HINWEIS = (
    f'Der Anzeigename des Streamers ist "{ANZEIGENAME}" (Login "{STREAMER}" ist nicht der '
    f'Anzeigename). Der Titel beginnt mit "{ANZEIGENAME}: " und danach kommt die Situation. '
    f'Nur diesen Anzeigenamen verwenden, nie den Login.'
    if ANZEIGENAME else
    "Der Name des Streamers ist nicht bekannt. Nenne im Titel keinen Namen."
)

# VOD-Titel und Kategorie von Twitch (Helix /videos): Quelle fuer Spiel und Event im Titel.
VOD_INFO = anzeigenamen.vod_info(
    vod_id=os.environ.get("VOD_ID", ""), vod_url=os.environ.get("VOD_URL", "")
)
VOD_INFO_HINWEIS = (
    "Angaben von Twitch zu diesem VOD (duerfen als Quelle fuer Spiel und Event im Titel "
    "genutzt werden):\n"
    f"- VOD-Titel: {VOD_INFO.get('titel') or '(unbekannt)'}\n"
    f"- Kategorie: {VOD_INFO.get('kategorie') or '(unbekannt)'}"
)


offset = d.get("offset_sec", 0)
lo, hi = offset, offset + d["duration_sec"]
segs = [x for x in d["transcript"] if x["text"]]
loud_windows = d["loud_moments"]
chat = d.get("chat_moments", [])
top_clips = d.get("top_clip_moments", [])

# ---------- Datenqualitaet je Quelle (fuer Ranking und spaetere Auswertung) ----------
QUELLEN = ("transcript", "audio", "chat", "viewer_clips", "vision")
QUELLEN_WERTE = ("ok", "missing", "error", "disabled")


def _status_wert(wert, standard="missing"):
    s = str(wert or "").strip().lower()
    return s if s in QUELLEN_WERTE else standard


def _status_datei(pfad):
    if not pfad or not os.path.exists(pfad):
        return {}
    try:
        with open(pfad, encoding="utf-8") as f:
            roh = json.load(f)
    except (OSError, ValueError):
        return {}
    return roh if isinstance(roh, dict) else {}


def datenqualitaet(latest, status):
    """Status je Quelle: transcript, audio, chat, viewer_clips, vision (noch ausstehend).

    Alte latest.json ohne chat_status.json fallen auf die Felder chat_info/chat_moments und
top_clip_moments zurueck. Fehlende Quellen bleiben als missing/error/disabled stehen.
    """
    tr = latest.get("transcript")
    transcript = "ok" if isinstance(tr, list) and len(tr) > 0 else "missing"
    audio = "ok" if isinstance(latest.get("loud_moments"), list) else "missing"
    if str(status.get("chat") or "").strip():
        chat_status = _status_wert(status.get("chat"))
    elif "chat_info" in latest or "chat_moments" in latest:
        info = latest.get("chat_info") if isinstance(latest.get("chat_info"), dict) else {}
        try:
            nachrichten = int(info.get("messages", 0) or 0)
        except (TypeError, ValueError):
            nachrichten = 0
        chat_status = "ok" if nachrichten > 0 else "missing"
    else:
        chat_status = "missing"
    if str(status.get("viewer_clips") or "").strip():
        viewer_status = _status_wert(status.get("viewer_clips"))
    elif "top_clip_moments" in latest:
        viewer_status = "ok"
    else:
        viewer_status = "missing"
    return {
        "transcript": transcript, "audio": audio, "chat": chat_status,
        "viewer_clips": viewer_status, "vision": "missing",
    }


DATA_QUALITY = datenqualitaet(d, _status_datei(STATUS_PFAD))
_data_text = ", ".join(f"{q}={DATA_QUALITY[q]}" for q in QUELLEN)
if any(DATA_QUALITY[q] != "ok" for q in ("transcript", "audio", "chat", "viewer_clips")):
    print("WARNUNG: Datenqualitaet unvollstaendig: " + _data_text
          + " -> fehlende Quellen zaehlen nicht als 0, Gewichte werden neu normiert.")
else:
    print("Datenqualitaet: " + _data_text)


def hms(sec):
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def slug(text):
    text = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")[:40] or "clip"


def loudness(start, end):
    """Hoechster Lautstaerke-Faktor und Anzahl lauter 5-Sekunden-Fenster im Zeitraum."""
    inside = [w for w in loud_windows if w["start"] < end and w["end"] > start]
    if not inside:
        return 0.0, 0
    return max(w["factor"] for w in inside), len(inside)


def chat_best(start, end):
    """Staerkste Chat-Spitze, deren vermuteter Anlass im Zeitraum liegt (oder None)."""
    inside = [
        m for m in chat
        if m.get("type") == "chat" and m["event_start"] < end and m["event_end"] > start
    ]
    return max(inside, key=lambda m: m.get("chat_factor", 0.0)) if inside else None


def clip_best(start, end):
    """Staerkster Zuschauer-Moment, dessen vermuteter Anlass im Zeitraum liegt (oder None)."""
    inside = [
        m for m in chat
        if m.get("clips", 0) > 0 and m["event_start"] < end and m["event_end"] > start
    ]
    return max(inside, key=lambda m: m.get("clip_points", 0.0)) if inside else None


def density(start, end):
    """Transkript-Zeilen pro 10 Sekunden. Viele kurze Zeilen = schnelles Hin und Her."""
    n = sum(1 for s in segs if s["start"] < end and s["end"] > start)
    return n / max(1.0, end - start) * 10


def silent(start, end):
    """True, wenn im Zeitraum nichts gesprochen wird."""
    return not any(s["start"] < end and s["end"] > start for s in segs)


# ---------- Woerter mit Zeitstempel (fuer das Einrasten) ----------
def norm_word(w):
    return re.sub(r"\W+", "", w.lower())


def build_tokens():
    toks = []
    if d.get("words"):
        for w in d["words"]:
            n = norm_word(w["word"])
            if n:
                toks.append((n, w["start"], w["end"]))
    else:  # aeltere latest.json ohne Wortzeiten: Zeiten gleichmaessig auf die Woerter verteilen
        for s in segs:
            ws = [n for n in (norm_word(x) for x in s["text"].split()) if n]
            if not ws:
                continue
            step = (s["end"] - s["start"]) / len(ws)
            for i, n in enumerate(ws):
                toks.append((n, s["start"] + i * step, s["start"] + (i + 1) * step))
    return toks


tokens = build_tokens()
starts = [t[1] for t in tokens]


def locate(quote, around):
    """Sucht die abgeschriebenen Woerter nahe 'around'. Gibt (Aehnlichkeit, erste Zeit, letzte Zeit)
    zurueck oder None."""
    q = [n for n in (norm_word(w) for w in str(quote).split()) if n]
    if len(q) < 2 or not tokens:
        return None
    k, qs = len(q), " ".join(q)
    i0 = bisect.bisect_left(starts, around - SEARCH)
    i1 = bisect.bisect_right(starts, around + SEARCH)
    best = None
    for i in range(i0, min(i1, len(tokens) - k + 1)):
        s = " ".join(t[0] for t in tokens[i : i + k])
        r = difflib.SequenceMatcher(None, qs, s).ratio()
        dist = abs(tokens[i][1] - around)
        # bei (fast) gleich guten Treffern, etwa bei Wiederholungen wie "nein nein nein",
        # gewinnt der, der naeher an der Zeitangabe von Gemini liegt
        if best is None or r > best[0] + 0.02 or (r >= best[0] - 0.02 and dist < best[2]):
            best = (r, i, dist)
    if best is None:
        return None
    r, i = best[0], best[1]
    return r, tokens[i][1], tokens[i + k - 1][2]


# ---------- Zonen: nur die Bereiche mit Signalen gehen an Gemini ----------
def clip_label(m):
    return f"ZUSCHAUER-CLIPS: {m.get('clip_creators', 0)} Personen, {m.get('views', 0)} Views"


def build_zones():
    """Zonen um die Signale. Gewichte: Zuschauer-Clips = clip_points * 1.0,
    Chat = chat_factor / CHAT_MIN_RATIO * CHAT_WEIGHT, Lautstaerke = min(1.0, factor / 4) * LAUT_WEIGHT.
    So stehen Clips und Chat vor der Lautstaerke."""
    sig = []
    for w in loud_windows:
        if w["factor"] >= 2.0:
            sig.append((w["start"], w["end"], min(1.0, w["factor"] / 4) * LAUT_WEIGHT, "LAUT", f"LAUT x{w['factor']:.1f}"))
    for m in chat:
        if m.get("clips", 0) > 0:
            sig.append((
                m["event_start"], m["event_end"], m.get("clip_points", 0.0),
                "ZUSCHAUER-CLIPS", clip_label(m),
            ))
        if m.get("type") == "chat":
            sig.append((
                m["event_start"], m["event_end"],
                m.get("chat_factor", 0.0) / CHAT_MIN_RATIO * CHAT_WEIGHT,
                "CHAT", f"CHAT x{m.get('chat_factor', 0.0):.1f}",
            ))
    sig.sort(key=lambda x: x[0])
    zones = []
    for s, e, w, label, text in sig:
        s, e = max(lo, s - ZONE_PAD), min(hi, e + ZONE_PAD)
        if e <= s:
            continue
        if zones and s <= zones[-1]["end"]:
            z = zones[-1]
            z["end"] = max(z["end"], e)
        else:
            z = {"start": s, "end": e, "w": [], "labels": {}}
            zones.append(z)
        z["w"].append(w)
        if label not in z["labels"] or w > z["labels"][label][0]:
            z["labels"][label] = (w, text)
    for z in zones:
        z["score"] = sum(sorted(z["w"], reverse=True)[:2]) + (0.3 if len(z["labels"]) > 1 else 0)
    zones.sort(key=lambda z: z["score"], reverse=True)
    zones = zones[:MAX_ZONES]
    zones.sort(key=lambda z: z["start"])
    return zones


# ---------- Gemini ----------
def line(x):
    tags = ""
    peak, _ = loudness(x["start"], x["end"])
    if peak >= 2.0:
        tags += f" [LAUT x{peak:.1f}]"
    cb = chat_best(x["start"], x["end"])
    if cb:
        tags += f" [CHAT x{cb.get('chat_factor', 0.0):.1f}]"
    zb = clip_best(x["start"], x["end"])
    if zb:
        tags += f" [{clip_label(zb)}]"
    return f"[{int(x['start'])}-{int(math.ceil(x['end']))}]{tags} {x['text']}"


zones = build_zones()
if zones:
    parts = []
    for z in zones:
        body = [line(x) for x in segs if x["start"] < z["end"] and x["end"] > z["start"]]
        labels = ", ".join(text for _, text in sorted(z["labels"].values(), key=lambda v: v[1]))
        parts.append(
            f"=== Zone [{int(z['start'])}-{int(math.ceil(z['end']))}] Signale: {labels} ===\n"
            + ("\n".join(body) if body else "(in dieser Zone wird kaum gesprochen)")
        )
    transcript = "\n\n".join(parts)
    print(f"Modus Zonen: {len(zones)} Zonen, {sum(z['end'] - z['start'] for z in zones) / 60:.0f} Minuten von {(hi - lo) / 60:.0f}")
    intro = (
        "Unten stehen nicht alle Zeilen des VODs, sondern nur die Zonen, in denen Signale auftauchten "
        "(laut, Chat-Ausbruch, Zuschauer-Clips). Jede Zone beginnt mit '=== Zone [Start-Ende] ... ==='. "
        "Kandidaten liegen innerhalb einer Zone."
    )
else:
    transcript = "\n".join(line(x) for x in segs)
    print("Modus Volltext: keine Signale gefunden, Gemini bekommt das ganze Transkript")
    intro = "Unten steht das Transkript des VOD-Ausschnitts."

N = MAX_CLIPS + 5  # etwas mehr nennen lassen, ein Teil faellt beim Nachrechnen raus

prompt = f"""Du bist strenger Editor fuer YouTube Shorts und TikToks aus Twitch-Streams und suchst Momente,
bei denen fremde Zuschauer haengen bleiben. {intro}
In eckigen Klammern stehen Start und Ende jeder Zeile in Sekunden im VOD, zum Beispiel [3605-3609].
{TITEL_HINWEIS}
{UMLAUTE_HINWEIS}
{VOD_INFO_HINWEIS}

Markierungen an den Zeilen:
- [LAUT x3.2]: dort war es deutlich lauter als sonst (x3.2 = dreimal so laut wie ueblich). Starker
  Hinweis auf Geschrei, Lachen, Schreck und Chaos.
- [CHAT x4.2]: dort schrieb der Chat ploetzlich viel mehr als sonst (x4.2 = Staerke des Anstiegs,
  inklusive Emotes wie LUL/KEKW und Spam). Der Chat reagiert mit 5 bis 30 Sekunden Verzoegerung. Die
  Markierung sitzt schon an der Stelle, an der der Anlass vermutlich passiert ist. Starte den Clip
  lieber etwas frueher als zu spaet, damit der Anlass noch drin ist.
- [ZUSCHAUER-CLIPS: 3 Personen, 1200 Views]: drei verschiedene Zuschauer haben genau dort selbst
  einen Twitch-Clip erstellt, zusammen 1200 Aufrufe. Sehr starkes Zeichen, dass es ein Highlight war,
  gerade wenn es viele Personen sind.
Je mehr Markierungen zusammenkommen (laut UND Chat UND Zuschauer-Clips), desto wahrscheinlicher ein
guter Moment. Aber auch eine Markierung allein ist keine Garantie: Pruefe, ob im Text wirklich etwas
passiert.
Die Chat-Markierung ist das verlaesslichste Signal, die Lautstaerke-Markierung das
schwaechste. Ein Moment mit starker Chat-Markierung ist wichtiger als einer, der nur laut ist.

SUCHE ACTION UND REAKTIONEN, KEINE ERZAEHLUNGEN.
Gut, in dieser Reihenfolge:
1. Chaos und Action im Spiel mit lauter Reaktion: Schreien, Lachen, Fluchen, Panik, Jagd, Falle,
   knappe Rettung, Kill, Fail, Troll, Jumpscare. Bei Manhunt zum Beispiel: gejagt werden,
   ausgetrickst werden, im letzten Moment entkommen.
2. Schnelles Hin und Her zwischen mehreren Leuten, Lachanfaelle, Streit, Ueberraschung.
3. Eine Pointe mit sofortiger Reaktion.
Typisch dafuer: viele kurze Zeilen, Ausrufe, Wiederholungen, Lachen, Markierungen.

Schlecht, auch wenn es inhaltlich interessant klingt:
- Der Streamer erzaehlt, erklaert, redet ueber Themen, Smalltalk, Meinungen, Chat vorlesen
- lange ruhige Saetze ohne Reaktion, nichts passiert im Spiel
- Momente, die nur mit Vorwissen oder Kontext aus dem Stream funktionieren
{VORBILDER}
Aufgabe:
- Nenne bis zu {N} Kandidaten, die staerksten, nicht die ersten. Verteile sie ueber den ganzen
  Ausschnitt, wenn es an mehreren Stellen gute Momente gibt.
- WENN ES NICHTS WIRKLICH GUTES GIBT, GIB EINE LEERE LISTE ZURUECK. Das ist ausdruecklich erlaubt
  und besser als langweilige Clips. Fuelle nie auf.
- Laenge {MIN_LEN} bis {MAX_LEN} Sekunden. Nur wenn Aufbau UND Pointe sonst nicht verstaendlich
  sind, bis {HARD_MAX_LEN} Sekunden; dann braucht_ueberlaenge=true, sonst false. Laenger nie wegen
  Leerlauf. Klarer Einstieg in den ersten Sekunden, Ende kurz nach der Pointe, nicht mitten im Satz.
- start und end sind Sekunden im VOD, nur zwischen {lo} und {hi}. Kandidaten ueberschneiden sich nicht.
- first_words: die ersten 4 bis 8 Woerter, die im Clip gesprochen werden, WOERTLICH aus dem
  Transkript abgeschrieben. last_words: die letzten 4 bis 8 Woerter des Clips, ebenfalls woertlich.
  Damit wird ueberprueft, dass Zeit und Inhalt zusammenpassen. Schreib nur ab, was wirklich im
  Transkript steht, und nimm die Zeilen, die zu start und end gehoeren. Wird am Anfang oder Ende
  nichts gesprochen, lass das Feld leer.
- title: Titel in {TITEL_SPRACHE}. Auch wenn das Transkript in einer anderen Sprache ist: der
  Titel muss in {TITEL_SPRACHE} sein. Regeln:
  - {STREAMER_HINWEIS}
  - Aufbau: "<Anzeigename>: <Situation>". Die Situation mit ein bis zwei starken Adjektiven oder
    Verben leicht uebertrieben, aber immer wahr sein: es muss wirklich im Clip passieren.
  - Spiel oder Event gehoert in den Titel, wenn es bekannt ist (z. B. "... bei CraftAttack 14").
    Den VOD-Titel von Twitch darfst du ausdruecklich als Quelle fuer Event-Namen nutzen.
    Keine erfundenen Namen, Spiele oder Events.
  - Echte Umlaute (ä, ö, ü, ß), nie ae/oe/ue/ss als Ersatz ("hört", nicht "hoert").
  - Keine reinen Adjektive wie "Epischer", "Unfassbarer", "Absoluter".
  - Reiner Text ohne Hashtags: hoechstens 60 Zeichen. Keine Hashtags im title-Feld.
  - Der Titel beschreibt genau das, was in diesem Zeitraum passiert. Kein Titel, der Vorwissen
    braucht, und keiner, der etwas verspricht, was nicht kommt.
- kind: genau eines von action, reaktion, witz, story, gespraech.
  action = Geschehen im Spiel, reaktion = lautes Reagieren, witz = Pointe,
  story = der Streamer erzaehlt etwas, gespraech = ruhiges Reden.
- score: 1 bis 10, wie sehr wuerde ein Fremder beim Scrollen haengen bleiben. Streng sein:
  8 bis 10 nur fuer Momente, die wirklich knallen, ruhiges Reden hoechstens 4.
- reason: ein Satz, was passiert.

Transkript:
{transcript}
"""

schema = {
    "type": "OBJECT",
    "properties": {
        "clips": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "start": {"type": "INTEGER"},
                    "end": {"type": "INTEGER"},
                    "first_words": {"type": "STRING"},
                    "last_words": {"type": "STRING"},
                    "title": {"type": "STRING"},
                    "kind": {"type": "STRING"},
                    "score": {"type": "INTEGER"},
                    "reason": {"type": "STRING"},
                    "braucht_ueberlaenge": {"type": "BOOLEAN"},
                },
                "required": [
                    "start", "end", "first_words", "last_words",
                    "title", "kind", "score", "reason", "braucht_ueberlaenge",
                ],
            },
        }
    },
    "required": ["clips"],
}

answer = ask([{"text": prompt}], schema)


# ---------- Einrasten, Laenge, Nachbewerten ----------
def snap_and_fit(start, end, c):
    """Rastet Start und Ende auf das Transkript ein und bringt die Laenge in die Grenzen.

    Gibt None zurueck, wenn der Kandidat unbrauchbar ist. sonst Zeiten, Hinweise und die
    Abzuege fuer nicht gefundene Zeiten (die zaehlen nur ohne starkes Signal).
    """
    start, end = max(lo, start), min(hi, end)
    if end <= start:
        return None
    notes, pen_start, pen_end = [], 0.0, 0.0

    first_words = str(c.get("first_words", "")).strip()
    a = locate(first_words, start)
    start_ok = bool(a and a[0] >= MIN_MATCH)
    if start_ok:
        start = max(lo, a[1] - LEAD)
    elif len(first_words.split()) < 2 and silent(start, start + 4):
        start_ok = True  # Anfang ohne Sprache: nichts zum Einrasten, aber auch kein Fehler
        notes.append("Anfang ohne Sprache")
    else:
        pen_start = 1.0
        notes.append("Anfang nicht im Transkript gefunden")

    last_words = str(c.get("last_words", "")).strip()
    b = locate(last_words, end)
    end_ok = False
    if b and b[0] >= MIN_MATCH and b[2] > start:
        end = min(hi, b[2] + TAIL)
        end_ok = True
    elif len(last_words.split()) < 2 and silent(max(lo, end - 4), end):
        end_ok = True
        notes.append("Ende ohne Sprache")
    else:
        pen_end = 0.5
        notes.append("Ende nicht im Transkript gefunden")

    if end <= start:
        return None
    erlaubt = HARD_MAX_LEN if c.get("braucht_ueberlaenge") else MAX_LEN
    # Nur bei Gemini-Kandidaten entscheidet Geminis braucht_ueberlaenge, ob 60 oder 90 s erlaubt
    # sind. Aus der Laenge wird hier nichts abgeleitet.
    if end - start > erlaubt:
        if end_ok:  # zu lang: Ende behalten und vorne kuerzen, sonst faellt die Pointe weg
            s_min = end - erlaubt
            early = [s["start"] for s in segs if s_min <= s["start"] <= end - MIN_LEN]
            start = max(s_min, min(early) - LEAD) if early else s_min
            notes.append("vorne gekuerzt")
        else:  # kein brauchbares Ende: am letzten Satzende kappen, das noch reinpasst
            ends = [s["end"] for s in segs if start + MIN_LEN <= s["end"] <= start + erlaubt]
            end = min(max(ends) + 0.3, start + erlaubt) if ends else start + erlaubt
    if end - start < MIN_LEN:
        return None
    return {
        "start": start, "end": end, "start_ok": start_ok, "end_ok": end_ok,
        "braucht_ueberlaenge": bool(c.get("braucht_ueberlaenge")),
        "notes": notes, "pen_start": pen_start, "pen_end": pen_end,
    }


def signal_values(start, end):
    """clip (0..4), chat_factor und chat (0..3,5 * CHAT_WEIGHT) fuer einen Zeitraum."""
    zb = clip_best(start, end)
    cb = chat_best(start, end)
    clip_p = zb.get("clip_points", 0.0) if zb else 0.0
    chat_f = cb.get("chat_factor", 0.0) if cb else 0.0
    chat_p = min(3.5 * CHAT_WEIGHT,
                 (1.0 + (chat_f - CHAT_MIN_RATIO) * 0.5) * CHAT_WEIGHT) if chat_f >= CHAT_MIN_RATIO else 0.0
    return clip_p, chat_f, max(0.0, chat_p), zb, cb


def build_cand(start, end, text_score, meta, ver, garantiert=False, ueberlaenge=None):
    """Baut einen Kandidaten mit allen Punkten und Signalen fuer die Datenhaltung.

    ueberlaenge=None heisst: Geminis Feld aus ver uebernehmen (Gemini-Kandidat). Fuer garantierte
    Momente wird es explizit gesetzt: reine Zuschauer-Momente false, zusammengefuehrte true nur
    ab mehr als 60 s.
    """
    if ueberlaenge is None:
        ueberlaenge = bool(ver.get("braucht_ueberlaenge", False))
    else:
        ueberlaenge = bool(ueberlaenge)
    kind = str(meta.get("kind", "")).strip().lower()
    title = str(meta.get("title") or "clip")
    reason = str(meta.get("reason", ""))
    peak, n_loud = loudness(start, end)
    clip_p, chat_f, chat_p, zb, cb = signal_values(start, end)
    laut_p = (min(1.5, max(0.0, (peak - 1.5) * 0.5)) + min(0.5, n_loud * 0.125)) * LAUT_WEIGHT
    text_p = (text_score - 1) * 0.5 if text_score else 0.0

    abzug = 0.0
    if kind in TALK_KINDS:
        abzug += 2.5
    # Starkes Signal entfaellt NUR die Abzuege fuer nicht gefundene Zeiten. start_ok/end_ok und
    # das Vorne-Kuerzen bleiben davon unberuehrt (end_ok wird in snap_and_fit entschieden).
    signal = clip_p >= STRONG_CLIP or chat_f >= STRONG_CHAT
    if not signal:
        abzug += ver["pen_start"] + ver["pen_end"]
    if kind in ACTION_KINDS and peak < 1.8 and chat_f < CHAT_MIN_RATIO and clip_p == 0:
        abzug += 1.0  # behauptet Action, aber weder laut noch im Chat und ohne Zuschauer-Clip etwas los

    punkte = round(text_p + clip_p + chat_p + laut_p - abzug, 2)
    return {
        "start": round(start, 1),
        "end": round(end, 1),
        "title": title,
        "kind": kind,
        "score": text_score,
        "reason": reason,
        "braucht_ueberlaenge": ueberlaenge,
        "loud_peak": round(peak, 2),
        "loud_windows": n_loud,
        "chat_factor": round(chat_f, 2),
        "clips": zb.get("clips", 0) if zb else 0,
        "clip_creators": zb.get("clip_creators", 0) if zb else 0,
        "views": zb.get("views", 0) if zb else 0,
        "clip_points": round(clip_p, 2),
        "punkte_text": round(text_p, 2),
        "punkte_clip": round(clip_p, 2),
        "punkte_chat": round(chat_p, 2),
        "punkte_laut": round(laut_p, 2),
        "abzug": round(abzug, 2),
        "dichte": round(density(start, end), 1),
        "start_geprueft": ver["start_ok"],
        "end_geprueft": bool(ver.get("end_ok", False)),
        "hinweise": list(ver["notes"]),
        "garantiert": garantiert,
        "data_quality": dict(DATA_QUALITY),
        "final": punkte,
    }


def set_clip_points(c, clip_p):
    """Setzt Clip-Punkte und rechnet die Gesamtpunkte neu (fuer garantierte Momente)."""
    c["clip_points"] = round(float(clip_p), 2)
    c["punkte_clip"] = c["clip_points"]
    c["final"] = round(
        c["punkte_text"] + c["punkte_clip"] + c["punkte_chat"] + c["punkte_laut"] - c["abzug"], 2
    )


def same_moment(a0, a1, b0, b1):
    """True, wenn sich zwei Zeitraeume um mindestens die Haelfte des kuerzeren ueberschneiden."""
    shorter = min(a1 - a0, b1 - b0)
    if shorter <= 0:
        return False
    return min(a1, b1) - max(a0, b0) >= 0.5 * shorter


def overlaps_any(c, others):
    return any(c["start"] < o["end"] and c["end"] > o["start"] for o in others)


# ---------- Kandidaten von Gemini ----------
cands = []
for c in answer.get("clips", []):
    try:
        start, end, score = float(c["start"]), float(c["end"]), float(c["score"])
    except (KeyError, TypeError, ValueError):
        continue
    ver = snap_and_fit(start, end, c)
    if ver is None:
        print("verworfen (Zeiten unbrauchbar oder zu kurz):", c.get("title", "clip"))
        continue
    cands.append(build_cand(ver["start"], ver["end"], min(10.0, max(1.0, score)), c, ver))

def stronger_guaranteed(a, b):
    """Staerker: mehr clip_points, bei Gleichstand mehr views."""
    return (a["clip_points"], a["views"]) > (b["clip_points"], b["views"])


def merged_edge_checked(a, b, edge, value):
    """Prueft eine Kante nach dem Zusammenfuehren. True, wenn die resultierende Kante exakt von
    einem geprueften Kandidaten stammt und sich damit nicht geaendert hat. Eine neu entstandene
    Kante oder eine Kante, die nur von ungeprueften Kandidaten stammt, ist false."""
    sources = [x for x in (a, b) if x[edge] == value]
    return any(bool(x[edge + "_geprueft"]) for x in sources)


def merge_pair(o, c):
    """Vergleicht zwei garantierte Momente.

    Rueckgabe: "merged" (o wurde vereinigt), "replace" (c ist staerker und ersetzt o),
    "keep_o" (o ist staerker und c entfaellt) oder "separate" (beide bleiben getrennt).
    Es wird nie hinten abgeschnitten.
    """
    if not (o["start"] < c["end"] and c["start"] < o["end"]):
        return "separate"
    start, end = min(o["start"], c["start"]), max(o["end"], c["end"])
    if end - start <= HARD_MAX_LEN:
        winner = c if stronger_guaranteed(c, o) else o
        start_ok = merged_edge_checked(o, c, "start", start)
        end_ok = merged_edge_checked(o, c, "end", end)
        for key in (
            "title", "kind", "reason", "score", "punkte_text", "punkte_chat",
            "punkte_laut", "abzug", "loud_peak", "loud_windows", "chat_factor", "dichte",
        ):
            o[key] = winner[key]
        o["start"], o["end"] = start, end
        o["start_geprueft"], o["end_geprueft"] = start_ok, end_ok
        o["clips"] = max(o["clips"], c["clips"])
        o["clip_creators"] = max(o["clip_creators"], c["clip_creators"])
        o["views"] = max(o["views"], c["views"])
        o["hinweise"] = list(dict.fromkeys(o["hinweise"] + c["hinweise"]))
        set_clip_points(o, max(o["clip_points"], c["clip_points"]))
        return "merged"
    if same_moment(o["start"], o["end"], c["start"], c["end"]):
        return "replace" if stronger_guaranteed(c, o) else "keep_o"
    return "separate"


def merge_guaranteed(items):
    """Fasst garantierte Momente zusammen, ohne hinten abzuschneiden.

    - Vereinigung hoechstens 90 s: zusammenfassen (start = min, end = max).
    - Sonst, wenn same_moment: nur den staerkeren behalten, Zeiten unveraendert.
    - Sonst: beide unveraendert getrennt behalten.
    Verglichen wird mit allen bisher behaltenen Momenten, nicht nur mit dem letzten.
    """
    kept = []
    for c in items:
        c = dict(c)
        merged = False
        for i, o in enumerate(kept):
            action = merge_pair(o, c)
            if action == "merged":
                merged = True
                break
            if action == "replace":
                kept[i] = c
                merged = True
                break
            if action == "keep_o":
                merged = True
                break
        if not merged:
            kept.append(c)
    return kept


# ---------- Top-Zuschauermomente: immer in die Videopruefung ----------
# Zeitraum: Start der Situation bis hoechstens 60 s danach, mindestens 15 s.
guaranteed = []
for t in top_clips:
    ts = max(lo, float(t.get("start", 0)))
    te = min(hi, float(t.get("end", ts)), ts + TOP_MAX_LEN)
    if te - ts < MIN_LEN:
        te = min(hi, ts + MIN_LEN)
    if te - ts < MIN_LEN:
        ts = max(lo, te - MIN_LEN)
    if te - ts < MIN_LEN:
        continue
    # Reiner Zuschauer-Moment als Basis: hoechstens 60 s, nie braucht_ueberlaenge.
    basis_titel = "Zuschauer-Highlight" if LANG_ERKANNT == "de" else "Stream Highlight"
    # Der Streamer-Name kommt davor, wenn er bekannt ist. Passt der Name nicht mehr in die
    # 60 Zeichen, bleibt der allgemeine Titel stehen (abgeschnitten wird nie).
    mit_streamer = f"{ANZEIGENAME}: {basis_titel}" if ANZEIGENAME else ""
    meta = {
        "title": mit_streamer if 0 < len(mit_streamer) <= 60 else basis_titel,
        "kind": "unbekannt",
        "reason": (
            f"{int(t.get('clips', 0))} Zuschauer-Clips von "
            f"{int(t.get('creators', 0))} Personen, {int(t.get('views', 0))} Views"
        ),
    }
    ver = {"start_ok": False, "end_ok": False, "pen_start": 0.0, "pen_end": 0.0,
           "notes": ["garantierter Zuschauer-Moment"]}
    base = build_cand(ts, te, 0.0, meta, ver, garantiert=True, ueberlaenge=False)
    base["clips"] = int(t.get("clips", 0))
    base["clip_creators"] = int(t.get("creators", 0))
    base["views"] = int(t.get("views", 0))
    set_clip_points(base, max([base["clip_points"], float(t.get("clip_points", 0.0))]))

    mates = [c for c in cands if same_moment(c["start"], c["end"], ts, te)]
    consumed = []
    for mate in mates:
        action = merge_pair(base, mate)
        if action in ("merged", "replace", "keep_o"):
            consumed.append(mate)
            if action == "replace":
                # Der staerkere Gemini-Kandidat bleibt mit unveraenderten Zeiten.
                base = mate
                base["garantiert"] = True
                base["clips"] = max(base["clips"], int(t.get("clips", 0)))
                base["clip_creators"] = max(base["clip_creators"], int(t.get("creators", 0)))
                base["views"] = max(base["views"], int(t.get("views", 0)))
                set_clip_points(base, max(base["clip_points"], float(t.get("clip_points", 0.0))))
        # "separate": der Kandidat bleibt in cands und wird spaeter normal behandelt.
    if consumed:
        cands = [c for c in cands if not any(c is m for m in consumed)]
    guaranteed.append(base)

guaranteed.sort(key=lambda c: c["start"])
guaranteed = merge_guaranteed(guaranteed)
# Fuer alle garantierten Momente gilt die Ausnahme: hoechstens 90 s, Flag true nur ueber 60 s.
for c in guaranteed:
    c["braucht_ueberlaenge"] = bool(c["end"] - c["start"] > MAX_LEN)

# Garantierte zuerst und nach Staerke, nicht nach Startzeit. So werden die staerksten zuerst geprueft.
guaranteed.sort(key=lambda c: (c["clip_points"], c["views"]), reverse=True)

# ---------- Auswahl: garantierte zuerst, dann die besten uebrigen ----------
rest = sorted(cands, key=lambda c: c["final"], reverse=True)
chosen = guaranteed[:MAX_CLIPS]
for c in rest:
    if len(chosen) >= MAX_CLIPS:
        break
    if c["final"] < MIN_FINAL:
        break  # Liste ist sortiert, der Rest liegt ebenfalls darunter
    if overlaps_any(c, chosen):
        continue
    chosen.append(c)

print("Kandidaten (beste zuerst):")
for c in sorted(cands + guaranteed, key=lambda c: (c["garantiert"], c["final"]), reverse=True):
    flag = "" if c["start_geprueft"] else "  (Anfang ungeprueft)"
    extra = " GARANTIERT" if c["garantiert"] else ""
    print(
        f"  {c['final']:5.2f}  text {c['punkte_text']:.1f} clip {c['punkte_clip']:.1f} "
        f"chat {c['punkte_chat']:.1f} laut {c['punkte_laut']:.1f} abzug {c['abzug']:.1f}  "
        f"{hms(c['start'])}-{hms(c['end'])}  {c['title']}{extra}{flag}"
    )

result = []
used_names = set()
for i, c in enumerate(chosen, 1):
    s, e = int(c["start"]), int(math.ceil(c["end"]))
    seg_s, seg_e = max(lo, s - EXTRA_BEFORE), min(hi, e + EXTRA_AFTER)
    base = f"{i}_{slug(c['title'])}"
    name, k = base, 2
    while name in used_names:  # Dateinamen muessen eindeutig bleiben
        name, k = f"{base}_{k}", k + 1
    used_names.add(name)
    result.append(
        {
            "name": name,
            "title": c["title"],
            "kind": c["kind"],
            "punkte": c["final"],
            "reason": c["reason"],
            "braucht_ueberlaenge": c["braucht_ueberlaenge"],
            "garantiert": c["garantiert"],
            "data_quality": dict(c.get("data_quality") or DATA_QUALITY),
            "start": hms(s),
            "end": hms(e),
            "start_sec": s,
            "end_sec": e,
            "seg_start": hms(seg_s),
            "seg_end": hms(seg_e),
            "seg_start_sec": seg_s,
            "signale": {
                "gemini_text_score": c["score"] if c["score"] else None,
                "punkte": c["final"],
                "punkte_text": c["punkte_text"],
                "punkte_clip": c["punkte_clip"],
                "punkte_chat": c["punkte_chat"],
                "punkte_laut": c["punkte_laut"],
                "abzug": c["abzug"],
                "clips": c["clips"],
                "clip_creators": c["clip_creators"],
                "views": c["views"],
                "chat_factor": c["chat_factor"],
                "loud_peak": c["loud_peak"],
                "loud_windows": c["loud_windows"],
                "start_geprueft": c["start_geprueft"],
                "end_geprueft": c["end_geprueft"],
                "kind_erste_runde": c["kind"],
                "garantiert": c["garantiert"],
            },
        }
    )

with open(dst, "w", encoding="utf-8") as f:
    json.dump({"clips": result, "alle_kandidaten": cands, "garantiert": guaranteed}, f, ensure_ascii=False, indent=1)

if not result:
    print(f"Keine guten Clips gefunden (kein Kandidat mit mindestens {MIN_FINAL} Punkten).")
else:
    print("Weiter in die zweite Runde:")
    for c in result:
        print(f"  {c['name']}: {c['start']} bis {c['end']}  ({c['kind']}, {c['punkte']}) {c['reason']}")
