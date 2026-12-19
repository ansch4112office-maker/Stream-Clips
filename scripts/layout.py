"""Gemeinsame Maße und Ueberschrift fuer das Box-Design (1080x1920).

Alle Videoscripte holen ihre Geometrie aus dieser Datei:
  - Box-Video (to_split.py / to_vertical.py): 1000x1200, oben Facecam 560, unten Gameplay 640
  - Karte (karte.py): 1080x1920 mit dunklem Hintergrund und abgerundeter Box
  - Ranking (ranking.py): 720x864-Clipbox an x=180, y=700

Die Ueberschrift ist Montserrat ExtraBold, weiss, linksbuendig, hoechstens zwei Zeilen und
hoechstens 960 px breit. Sie wird als ASS-Overlay auf den fertigen Canvas gelegt.
"""
import os

BG_FARBE = "#0D0D0D"
W, H = 1080, 1920

BOX_X = 40
BOX_Y = 380
BOX_W = 1000
BOX_H = 1200
BOX_RADIUS = 44
BOX_FACE_H = 560
BOX_GAME_H = BOX_H - BOX_FACE_H
FREI_UNTEN = H - (BOX_Y + BOX_H)  # 340 px fuer die YouTube-Oberflaeche

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = os.path.normpath(os.path.join(HERE, "..", "assets", "fonts"))
FONT_FILE = os.path.join(FONTS_DIR, "Montserrat-ExtraBold.ttf")
FONT_NAME = "Montserrat ExtraBold"

KOPF_X = 52
KOPF_Y = 170
KOPF_MAX_BREITE = 960
KOPF_MAX_ZEILEN = 2
KOPF_START_PX = 76
KOPF_MIN_PX = 52


def hex_ffmpeg(farbe, standard=BG_FARBE):
    """'#RRGGBB' fuer ffmpeg als '0xRRGGBB'."""
    h = str(farbe or "").strip().lstrip("#")
    if len(h) != 6:
        h = str(standard).strip().lstrip("#")
    try:
        int(h, 16)
    except ValueError:
        h = str(standard).strip().lstrip("#")
    return "0x" + h.upper()


def _schrift(groesse):
    from PIL import ImageFont

    return ImageFont.truetype(FONT_FILE, groesse)


def text_breite(text, groesse):
    try:
        return _schrift(groesse).getlength(text)
    except Exception:  # noqa: BLE001 - grobe Schaetzung, wenn Pillow/Schrift fehlt
        return len(str(text or "")) * groesse * 0.62


def _zwei_zeilen(woerter, font, max_breite):
    """Beste Aufteilung auf zwei Zeilen, bei der beide Zeilen passen; sonst None."""
    beste = None
    for k in range(1, len(woerter)):
        links = " ".join(woerter[:k])
        rechts = " ".join(woerter[k:])
        breite = max(font.getlength(links), font.getlength(rechts))
        if breite <= max_breite and (beste is None or breite < beste[0]):
            beste = (breite, [links, rechts])
    return beste[1] if beste else None


def _passende_zeilen(text, font, max_breite):
    if font.getlength(text) <= max_breite:
        return [text]
    woerter = text.split()
    if len(woerter) < 2:
        return None
    return _zwei_zeilen(woerter, font, max_breite)


def kopfzeile_layout(text):
    """(Schriftgroesse, Zeilen) fuer die Ueberschrift.

    Beginnt bei 76 px und verkleinert bis 52 px. Erst wenn der Text auch bei 52 px nicht in
    hoechstens zwei Zeilen passt, wird er mit '…' gekuerzt. Gross-/Kleinschreibung bleibt.
    """
    text = " ".join(str(text or "").split())
    if not text:
        return KOPF_START_PX, []
    for groesse in range(KOPF_START_PX, KOPF_MIN_PX - 1, -1):
        font = _schrift(groesse)
        zeilen = _passende_zeilen(text, font, KOPF_MAX_BREITE)
        if zeilen and len(zeilen) <= KOPF_MAX_ZEILEN:
            return groesse, zeilen
    # Allerletzter Ausweg: hinten Zeichen entfernen und '…' anfuegen.
    font = _schrift(KOPF_MIN_PX)
    for n in range(len(text) - 1, 0, -1):
        kandidat = text[:n].rstrip(" .,;:-") + "…"
        zeilen = _passende_zeilen(kandidat, font, KOPF_MAX_BREITE)
        if zeilen and len(zeilen) <= KOPF_MAX_ZEILEN:
            return KOPF_MIN_PX, zeilen
    return KOPF_MIN_PX, ["…"]


def _ass_escape(text):
    return (str(text or "").replace("\\", "\\\\").replace("{", "(").replace("}", ")")
            .replace("\r", " ").replace("\n", " ").strip())


def kopfzeile_ass(text):
    """ASS-Dateiinhalt fuer die Ueberschrift oben links; leerer Text -> leerer String."""
    groesse, zeilen = kopfzeile_layout(text)
    if not zeilen:
        return ""
    inhalt = "\\N".join(_ass_escape(z) for z in zeilen)
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Kopf,{FONT_NAME},{groesse},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:59:59.99,Kopf,,0,0,0,,{{\\an7\\pos({KOPF_X},{KOPF_Y})\\fs{groesse}\\bord0\\shad0\\c&H00FFFFFF&}}{inhalt}
"""
