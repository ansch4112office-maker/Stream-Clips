"""Baut aus den Wortzeiten eine Untertitel-Datei (.ass) im Twitch-/Shorts-Stil: 2 bis 3 Woerter pro
Einblendung, gross, weiss mit dickem schwarzem Rand. Das gerade gesprochene Wort leuchtet in
Akzentfarbe (Standard gelb) und poppt kurz auf.

Aufruf: python scripts/subtitles.py data/latest.json review.json subs.ass

Die Zeiten werden auf den fertig zugeschnittenen Clip umgerechnet (Start = review.json start_abs).
Gibt es keine Wortzeiten oder keine Woerter im Clip, wird keine Datei geschrieben (der Clip bekommt
dann einfach keine Untertitel). Gibt es einen Hook-Text, entsteht die Datei trotzdem: der Hook steht
dann allein in den ersten Sekunden im Bild.

Einstellungen ueber Umgebungsvariablen (alle optional):
  SUB_Y       senkrechte Position der Untertitel im 1080x1920-Bild, Standard 1250
  SUB_SIZE    Schriftgroesse, Standard 88
  SUB_WORDS   hoechstens so viele Woerter pro Einblendung, Standard 3
  SUB_HL      Farbe des gerade gesprochenen Wortes als RRGGBB, Standard FFE100 (gelb),
              z. B. 00FF5A fuer gruen
  SUB_POP     Pop-Groesse in Prozent beim Einblenden eines Wortes, Standard 118 (100 = aus)
  FINAL_HOOK_TEXT  Hook-Satz fuer die ersten 2 Sekunden (kommt aus review.json, gesetzt von
              daily_publish.py und finalize.py). Leer oder nicht gesetzt = kein Hook.
"""
import json
import os
import re
import sys

words_json, out = sys.argv[1:3]

SUB_Y = int(os.environ.get("SUB_Y", "1250"))
SIZE = int(os.environ.get("SUB_SIZE", "88"))
MAX_WORDS = int(os.environ.get("SUB_WORDS", "3"))
HL = os.environ.get("SUB_HL", "FFE100").strip().lstrip("#")
POP = int(os.environ.get("SUB_POP", "118"))
PAUSE = 0.6  # ab dieser Pause (Sekunden) beginnt eine neue Einblendung
MAX_CHARS = 22  # laengere Einblendungen passen nicht mehr in die Bildbreite

# Hook oben im Bild, ueber der Facecam und weit weg von den Untertiteln (SUB_Y 1250).
HOOK_Y = 220       # Mitte des Textblocks im 1080x1920-Bild
HOOK_SIZE = 72     # Schriftgroesse
HOOK_ZEICHEN = 18  # nach etwa so vielen Zeichen wird umgebrochen
HOOK_ZEILEN = 2    # hoechstens so viele Zeilen
HOOK_ENDE = 2.5    # so lange steht der Hook im Bild (Sekunden)

if not re.fullmatch(r"[0-9A-Fa-f]{6}", HL):
    HL = "FFE100"
# ASS nutzt BGR statt RGB
HL_ASS = f"&H{HL[4:6]}{HL[2:4]}{HL[0:2]}&"

with open(words_json, encoding="utf-8") as f:
    d = json.load(f)

t0, t1 = 0.0, float(d.get("duration", 1e9))
words = [w for w in d.get("words", []) if w["word"].strip()]


def clean(w):
    w = w.replace("{", "").replace("}", "").replace("\\", "")
    return w.strip().upper()


# Hook-Text: derselbe Wortlaut wie in review.json, nur bereinigt und in Grossbuchstaben.
hook = clean(os.environ.get("FINAL_HOOK_TEXT", ""))
hook = re.sub(r"\s+", " ", hook)


def hook_zeilen(text):
    """Zeilen fuer den Hook: Umbruch nach etwa HOOK_ZEICHEN Zeichen, hoechstens HOOK_ZEILEN.

    Wird der Text laenger, werden die Woerter auf zwei moeglichst gleich lange Zeilen verteilt,
    damit nichts abgeschnitten wird.
    """
    woerter = text.split()
    if not woerter:
        return []
    zeilen, cur = [], ""
    for w in woerter:
        if cur and len(cur) + 1 + len(w) > HOOK_ZEICHEN:
            zeilen.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        zeilen.append(cur)
    if len(zeilen) > HOOK_ZEILEN:
        beste = None
        for k in range(1, len(woerter)):
            links, rechts = " ".join(woerter[:k]), " ".join(woerter[k:])
            laenge = max(len(links), len(rechts))
            if beste is None or laenge < beste[0]:
                beste = (laenge, [links, rechts])
        zeilen = beste[1] if beste else zeilen[:HOOK_ZEILEN]
    return zeilen


if not words and not hook:
    print("Keine Wortzeiten im Clip, keine Untertitel.")
    sys.exit(0)


# Woerter zu kurzen Gruppen zusammenfassen
groups, cur = [], []
for w in words:
    text = clean(w["word"])
    if not text:
        continue
    if cur:
        gap = w["start"] - cur[-1]["end"]
        joined = " ".join(x["text"] for x in cur) + " " + text
        ends_sentence = re.search(r"[.!?]$", cur[-1]["text"]) is not None
        if gap > PAUSE or len(cur) >= MAX_WORDS or len(joined) > MAX_CHARS or ends_sentence:
            groups.append(cur)
            cur = []
    cur.append({"text": text, "start": w["start"], "end": w["end"]})
if cur:
    groups.append(cur)


def ts(sec):
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


# Der Hook bekommt einen eigenen Style: weiss, dicker schwarzer Rand, fett, mittig.
hook_style = (
    f"Style: Hook,DejaVu Sans,{HOOK_SIZE},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
    f"-1,0,0,0,100,100,0,0,1,6,0,5,40,40,0,1\n"
)

header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,{SIZE},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,5,60,60,0,1
{hook_style}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def render(g, active):
    """Text der Gruppe, Wort 'active' leuchtet und poppt kurz auf, der Rest bleibt weiss."""
    parts = []
    for k, x in enumerate(g):
        if k == active:
            pop = (
                f"\\fscx{POP}\\fscy{POP}\\t(0,120,\\fscx100\\fscy100)" if POP != 100 else ""
            )
            parts.append(f"{{\\1c{HL_ASS}{pop}}}{x['text']}{{\\r}}")
        else:
            parts.append(x["text"])
    return " ".join(parts)


NL = "\\N"  # ASS-Zeilenumbruch
lines = [header]
n_events = 0
hook_text = ""
if hook:
    hook_text = NL.join(hook_zeilen(hook))
    # \\an5 = mittig, \\pos setzt die Mitte des Blocks auf HOOK_Y (oben, ueber der Facecam).
    lines.append(
        f"Dialogue: 0,{ts(0.0)},{ts(HOOK_ENDE)},Hook,,0,0,0,,{{\\an5\\pos(540,{HOOK_Y})}}{hook_text}\n"
    )
    n_events += 1

for i, g in enumerate(groups):
    group_end = g[-1]["end"] - t0 + 0.25
    if i + 1 < len(groups):  # nicht in die naechste Einblendung hineinragen
        group_end = min(group_end, groups[i + 1][0]["start"] - t0)
    group_end = min(group_end, t1 - t0)

    for k, x in enumerate(g):
        start = x["start"] - t0
        # Wort leuchtet bis das naechste beginnt, das letzte bis zum Ende der Einblendung
        end = g[k + 1]["start"] - t0 if k + 1 < len(g) else group_end
        if k == 0:
            start = max(start, 0.0)
        if end - start < 0.08:
            end = start + 0.08
        text = render(g, k)
        lines.append(
            f"Dialogue: 0,{ts(start)},{ts(end)},Default,,0,0,0,,{{\\pos(540,{SUB_Y})}}{text}\n"
        )
        n_events += 1

with open(out, "w", encoding="utf-8") as f:
    f.write("".join(lines))
print(f"Untertitel: {len(groups)} Einblendungen ({n_events} Wort-Schritte) aus {len(words)} Woertern -> {out}")
if hook:
    print(f"Hook: {hook_text.replace(NL, ' / ')} ({HOOK_ENDE:.1f} s, y={HOOK_Y})")
