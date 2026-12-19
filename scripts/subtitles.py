r"""Baut aus den Wortzeiten eine Untertitel-Datei (.ass) im Shorts-Stil: 2 bis 3 Woerter pro
Einblendung, alle Woerter weiss, Montserrat ExtraBold. Hinter dem gerade gesprochenen Wort liegt
ein helllila Kasten (#B26BFF) mit runden Ecken, das Wort selbst bleibt weiss.

Der Kasten wird als ASS-Zeichnung (\p1, abgerundetes Rechteck) auf einer Ebene unter dem Text
gelegt. Seine Lage wird aus der Breite der Woerter berechnet (gemessen mit derselben Schriftdatei
ueber Pillow), damit er genau hinter dem gesprochenen Wort sitzt.

Aufruf: python scripts/subtitles.py data/latest.json review.json subs.ass

Die Zeiten werden auf den fertig zugeschnittenen Clip umgerechnet (Start = review.json start_abs).
Gibt es keine Wortzeiten oder keine Woerter im Clip, wird keine Datei geschrieben (der Clip bekommt
dann einfach keine Untertitel). Die Untertitel liegen in Box-Koordinaten (1000x1200) und werden
von to_split.py bzw. to_vertical.py ins Box-Video eingebrannt. Die Ueberschrift steht separat oben
auf dem Canvas (karte.py).

Einstellungen ueber Umgebungsvariablen (alle optional):
  SUB_Y       senkrechte Position der Untertitel in der 1000x1200-Box, Standard 1000
  SUB_SIZE    Schriftgroesse, Standard 76
  SUB_WORDS   hoechstens so viele Woerter pro Einblendung, Standard 3
  SUB_BOX     Farbe des Kastens hinter dem gesprochenen Wort als RRGGBB, Standard B26BFF
  SUB_BOX_PAD Innenabstand des Kastens in Pixeln, Standard 18

Der Pop-Effekt ist aus: Wird das Wort beim Einblenden skaliert, verrutscht der Kasten dahinter.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

import layout

words_json, out = sys.argv[1:3]
HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = layout.FONTS_DIR
FONT = layout.FONT_FILE
FONTNAME = layout.FONT_NAME

SUB_Y = int(os.environ.get("SUB_Y", "1000"))
SIZE = int(os.environ.get("SUB_SIZE", "76"))
MAX_WORDS = int(os.environ.get("SUB_WORDS", "3"))
BOX = os.environ.get("SUB_BOX", "B26BFF").strip().lstrip("#")
BOX_PAD = int(os.environ.get("SUB_BOX_PAD", "18"))
PAUSE = 0.6  # ab dieser Pause (Sekunden) beginnt eine neue Einblendung
MAX_CHARS = 16  # laengere Einblendungen passen nicht mehr in die Bildbreite
MAX_BREITE = 880  # so breit darf eine Einblendung hoechstens werden (1000 px Boxbreite)
BILD_W = layout.BOX_W
BILD_H = layout.BOX_H

if not re.fullmatch(r"[0-9A-Fa-f]{6}", BOX):
    BOX = "B26BFF"
# ASS nutzt BGR statt RGB
BOX_ASS = f"&H{BOX[4:6]}{BOX[2:4]}{BOX[0:2]}&"

# Schrift fuer die Breitenmessung; fehlt sie, bleiben die Woerter weiss, aber ohne Kasten.
try:
    from PIL import Image, ImageFont

    ImageFont.truetype(FONT, SIZE)  # nur pruefen, ob die Datei da ist
except Exception as e:  # noqa: BLE001 - ohne Schrift kein Kasten, Untertitel laufen weiter
    Image = None
    print("Kasten aus: Schrift nicht messbar:", str(e)[:200])


def kalibrierung():
    """Faktor zwischen Schriftgroesse und tatsaechlicher Renderbreite von libass.

    libass gibt die Schriftgroesse je nach Bauart und fontconfig etwas kleiner oder groesser aus,
    als die Schriftdatei misst. Damit der Kasten trotzdem genau hinter dem Wort sitzt, wird einmal
    ein Kontrollbild gerendert und die gemalte Breite mit der gemessenen verglichen. Der Faktor
    landet in R; die Schriftgroesse wird so gewaehlt, dass die Woerter wie gewuenscht aussehen.
    """
    if Image is None:
        return 1.0
    text = "HHWWOO"
    probe = tempfile.mkdtemp()
    ass_pfad, png = os.path.join(probe, "p.ass"), os.path.join(probe, "p.png")
    with open(ass_pfad, "w", encoding="utf-8") as f:
        f.write(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {BILD_W}
PlayResY: {BILD_H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Probe,{FONTNAME},{SIZE},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:00.10,Probe,,0,0,0,,{{\\pos({BILD_W // 2},600)}}{text}
""")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", f"color=c=black:s={BILD_W}x{BILD_H}:d=0.1",
             "-vf", f"ass={ass_pfad}:fontsdir={FONT_DIR}", "-frames:v", "1", png],
            check=True,
        )
        img = Image.open(png).convert("L").point(lambda v: 255 if v > 40 else 0)
        box = img.getbbox()
        gerendert = box[2] - box[0] if box else 0
        gemessen = ImageFont.truetype(FONT, SIZE).getlength(text)
        faktor = gerendert / gemessen if gemessen and gerendert else 1.0
    except Exception as e:  # noqa: BLE001 - ohne Messung bleibt der Faktor 1
        print("Kalibrierung fehlgeschlagen, nehme 1.0:", str(e)[:200])
        return 1.0
    if not 0.4 <= faktor <= 1.6:
        print(f"Kalibrierung unplausibel ({faktor:.2f}), nehme 1.0")
        return 1.0
    return faktor


R = kalibrierung() if SIZE > 0 else 1.0
# Schriftgroesse so waehlen, dass die Woerter trotz Skalierung wie SIZE aussehen.
GROESSE = max(20, int(round(SIZE / R)))
if abs(R - 1.0) > 0.02:
    print(f"Schrift-Skalierung von libass: {R:.3f} -> Fontsize {GROESSE}")
try:
    schrift = ImageFont.truetype(FONT, GROESSE) if Image is not None else None
except Exception as e:  # noqa: BLE001
    schrift = None
    print("Kasten aus: Schrift nicht messbar:", str(e)[:200])

with open(words_json, encoding="utf-8") as f:
    d = json.load(f)

t0, t1 = 0.0, float(d.get("duration", 1e9))
words = [w for w in d.get("words", []) if w["word"].strip()]


def clean(w):
    w = w.replace("{", "").replace("}", "").replace("\\", "")
    return w.strip().upper()


def breite(text):
    """Tatsaechliche Breite des Textes in Pixeln (wie libass ihn malt), 0 ohne Schriftmessung."""
    if schrift is None:
        return 0.0
    return schrift.getlength(text) * R


def zu_breit(text):
    """True, wenn eine Einblendung zu viele Zeichen hat oder breiter als MAX_BREITE waere.

    Die Zeichenzahl ist die grobe Grenze; die gemessene Breite bricht frueher um, wenn breite
    Buchstaben (W, M) zusammenkommen. Beides gilt auch fuer ein einzelnes langes Wort.
    """
    if len(text) > MAX_CHARS:
        return True
    b = breite(text)
    return b > 0 and b > MAX_BREITE


if not words:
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
        if gap > PAUSE or len(cur) >= MAX_WORDS or zu_breit(joined) or ends_sentence:
            groups.append(cur)
            cur = []
    cur.append({"text": text, "start": w["start"], "end": w["end"]})
if cur:
    groups.append(cur)


def gruppen_groesse(g):
    """Schriftgroesse fuer eine Einblendung.

    Normal ist es GROESSE. Ist eine Einblendung mit nur einem Wort trotz Umbruch breiter als
    MAX_BREITE, wird genau dieses Wort kleiner gesetzt, damit nichts aus dem Bild laeuft.
    """
    if len(g) != 1:
        return GROESSE
    b = breite(g[0]["text"])
    if b <= MAX_BREITE or not b:
        return GROESSE
    groesse = int(GROESSE * MAX_BREITE / b)
    return max(40, min(GROESSE, groesse))


def ts(sec):
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {BILD_W}
PlayResY: {BILD_H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{FONTNAME},{GROESSE},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,7,2,5,60,60,0,1
Style: Kasten,{FONTNAME},{GROESSE},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def runde_ecken(w, h, r):
    """ASS-Zeichenanweisung fuer ein Rechteck w x h mit Eckenradius r (Ursprung links oben)."""
    r = max(0.0, min(r, w / 2, h / 2))
    return (
        f"m {r:.1f} 0 l {w - r:.1f} 0 b {w:.1f} 0 {w:.1f} 0 {w:.1f} {r:.1f} "
        f"l {w:.1f} {h - r:.1f} b {w:.1f} {h:.1f} {w:.1f} {h:.1f} {w - r:.1f} {h:.1f} "
        f"l {r:.1f} {h:.1f} b 0 {h:.1f} 0 {h:.1f} 0 {h - r:.1f} "
        f"l 0 {r:.1f} b 0 0 0 0 {r:.1f} 0"
    )


def kasten(g, aktiv, faktor=1.0):
    """(x, y, w, h) des Kastens hinter dem aktiven Wort, oder None ohne Schrift.

    Alle Breiten sind mit R auf die tatsaechlich gemalte Breite umgerechnet, damit der Kasten
    unabhaengig von der Skalierung von libass genau hinter dem Wort sitzt. faktor verkleinert
    alles mit, wenn eine Einblendung kleiner gesetzt ist.
    """
    if schrift is None:
        return None
    breiten = [schrift.getlength(x["text"]) * R * faktor for x in g]
    leer = schrift.getlength(" ") * R * faktor
    gesamt = sum(breiten) + leer * (len(g) - 1)
    links = (BILD_W - gesamt) / 2
    versatz = sum(breiten[:aktiv]) + leer * aktiv
    bbox = schrift.getbbox("Ag")
    text_h = (bbox[3] - bbox[1]) * R * faktor
    w = breiten[aktiv] + 2 * BOX_PAD
    h = text_h + 2 * BOX_PAD
    x = links + versatz - BOX_PAD
    if w > BILD_W - 20 or w <= 0:
        return None
    # libass setzt die Zeile etwas tiefer, als die Buchstaben sitzen: Kasten entsprechend heben
    return x, SUB_Y - h / 2 - 0.10 * SIZE * faktor, w, h


def render(g):
    """Die ganze Einblendung als Text. Alle Woerter bleiben weiss."""
    return " ".join(x["text"] for x in g)


lines = [header]
n_events = 0

for i, g in enumerate(groups):
    group_end = g[-1]["end"] - t0 + 0.25
    if i + 1 < len(groups):  # nicht in die naechste Einblendung hineinragen
        group_end = min(group_end, groups[i + 1][0]["start"] - t0)
    group_end = min(group_end, t1 - t0)
    text = render(g)
    groesse = gruppen_groesse(g)
    faktor = groesse / GROESSE if GROESSE else 1.0
    # Nur wenn das Wort kleiner gesetzt ist, braucht die Zeile eine eigene Schriftgroesse.
    fs = f"\\fs{groesse}" if groesse != GROESSE else ""

    for k, x in enumerate(g):
        start = x["start"] - t0
        # Wort leuchtet bis das naechste beginnt, das letzte bis zum Ende der Einblendung
        end = g[k + 1]["start"] - t0 if k + 1 < len(g) else group_end
        if k == 0:
            start = max(start, 0.0)
        if end - start < 0.08:
            end = start + 0.08
        kasten_xy = kasten(g, k, faktor)
        if kasten_xy:
            bx, by, bw, bh = kasten_xy
            # Ebene unter dem Text: erst der Kasten, dann die Woerter
            lines.append(
                f"Dialogue: 0,{ts(start)},{ts(end)},Kasten,,0,0,0,,"
                f"{{\\an7\\pos({bx:.1f},{by:.1f})\\bord0\\shad0\\1c{BOX_ASS}\\p1}}"
                f"{runde_ecken(bw, bh, min(18, bh / 2))}{{\\p0}}\n"
            )
        lines.append(
            f"Dialogue: 0,{ts(start)},{ts(end)},Default,,0,0,0,,"
            f"{{\\pos({BILD_W // 2},{SUB_Y}){fs}}}{text}\n"
        )
        n_events += 1

with open(out, "w", encoding="utf-8") as f:
    f.write("".join(lines))
print(f"Untertitel: {len(groups)} Einblendungen ({n_events} Wort-Schritte) aus {len(words)} "
      f"Woertern -> {out}")
