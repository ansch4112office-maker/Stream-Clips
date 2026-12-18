"""Regeln fuer YouTube-Titel, Hashtags und Sucheinstieg (Titel, Beschreibung, Tags).

Gemeinsam benutzt von review_clips.py (Prompt) und daily_publish.py (Nachbearbeitung und
Upload). Alles reine Textlogik ohne Netzwerk.

Aufbau eines Titels:
  <Anzeigename>: <Situation> [ #Anzeigename #SpielOderEvent #SituationsTag ]
- Reiner Text vor den Hashtags: hoechstens 60 Zeichen.
- Ganzer Titel: hoechstens 100 Zeichen (YouTube-Grenze).
- Hoechstens 3 Hashtags: Anzeigename, Spiel oder Event, Situations-Tag.
- Generische Hashtags (#viral, #clips, #shorts, #fyp ...) werden entfernt.
"""
import re

# Feste Liste der Situations-Tags. Gemini waehlt genau eines davon oder keines.
# Hier aendern, wenn neue Tags dazukommen sollen (Schreibweise: ohne Leerzeichen, Gross/Klein egal).
SITUATIONS_TAGS = ("Crashout", "FunnyMoment", "Fail", "Clutch", "Reaktion", "Action")

TITEL_TEXT_MAX = 60   # reiner Text ohne Hashtags
TITEL_GESAMT_MAX = 100  # YouTube-Grenze inklusive Hashtags

# Generische Hashtags, die nirgends mehr im Titel oder in der Beschreibung stehen sollen.
GENERISCHE_HASHTAGS = {
    "viral", "clips", "clip", "shorts", "short", "fyp", "foryou", "foryoupage", "funny",
    "twitch", "twitchclips", "gaming", "streamer", "trending", "reels", "explore",
}

# Ausdrueckliche Anweisung an Gemini zur Schreibweise mit echten Umlauten.
UMLAUTE_HINWEIS = (
    "Schreibe alle Titel und Texte mit echten Umlauten und scharfem s: ä, ö, ü, ß. "
    "Schreibe nie ae, oe, ue oder ss als Ersatz (richtig: \"hört\", \"Rückkehr\", \"Fußball\"; "
    "falsch: \"hoert\", \"Rueckkehr\", \"Fussball\"). "
    "Die Anweisungen in diesem Auftrag sind aus technischen Gruenden teils ohne Umlaute "
    "geschrieben; deine Ausgabe muss echte Umlaute enthalten."
)


def hashtag(wert):
    """Ein brauchbarer YouTube-Hashtag aus Name, Spiel, Event oder Tag; "" wenn nichts bleibt.

    Leerzeichen und Sonderzeichen fallen weg: "Montana Black" -> "#MontanaBlack".
    """
    text = "".join(ch for ch in str(wert or "") if ch.isalnum())
    return f"#{text}" if text else ""


def ist_generisch(tag):
    return str(tag or "").lstrip("#").lower() in GENERISCHE_HASHTAGS


def situations_tag(wert):
    """Situations-Tag aus der festen Liste (uebliche Schreibweise) oder "" wenn keiner passt."""
    roh = str(wert or "").strip().lstrip("#").lower()
    for tag in SITUATIONS_TAGS:
        if roh == tag.lower():
            return tag
    return ""


def tags_fuer(anzeigename, spiel_oder_event="", situation_tag=""):
    """Hoechstens 3 Hashtags: Anzeigename, Spiel/Event, Situations-Tag. Generisches faellt weg."""
    tags = []
    for wert in (anzeigename, spiel_oder_event, situations_tag(wert=situation_tag)):
        tag = hashtag(wert)
        if tag and not ist_generisch(tag) and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    return tags[:3]


def ohne_hashtags(text):
    """Entfernt alle vorhandenen Hashtags (auch generische) und normiert Leerzeichen."""
    text = re.sub(r"(?:^|\s)#\S+", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def kuerzen(text, max_len):
    """Kuerzt an einer Wortgrenze auf hoechstens max_len Zeichen (nie mitten im Wort)."""
    text = str(text or "").strip()
    if len(text) <= max_len:
        return text
    schnitt = text.rfind(" ", 0, max_len + 1)
    gekuerzt = text[:schnitt] if schnitt > 0 else text[:max_len]
    return gekuerzt.rstrip(" ,;:-–")


def titel_text(titel_roh, anzeigename="", login=""):
    """Reiner Titeltext in der Form "<Anzeigename>: <Situation>", hoechstens 60 Zeichen.

    Vorhandene Hashtags fliegen raus. Steht am Anfang noch der Login mit Doppelpunkt, wird er
    durch den Anzeigenamen ersetzt; fehlt der Name ganz, wird er vorangestellt.
    """
    text = ohne_hashtags(titel_roh)
    name = str(anzeigename or "").strip()
    login = str(login or "").strip()
    if text and name:
        # Format "<Name>: <Situation>". Steht vorne ein falscher Name oder der Login, wird er
        # durch den Anzeigenamen ersetzt; fehlt der Name ganz, wird er vorangestellt.
        m = re.match(r"^([^:\s]{1,40})\s*:\s*(.*)$", text)
        if m:
            rest = m.group(2).strip()
            text = f"{name}: {rest}" if rest else name
        else:
            text = f"{name}: {text}"
    elif text and login:
        m = re.match(r"^" + re.escape(login) + r"\s*:\s*(.*)$", text, flags=re.IGNORECASE)
        if m:
            text = m.group(1).strip()
    text = kuerzen(text, TITEL_TEXT_MAX)
    return text


def situation_aus_titel(text, anzeigename="", login=""):
    """Der Teil nach "<Anzeigename>: " (fuer den Suchsatz in der Beschreibung)."""
    rest = str(text or "").strip()
    for prefix in (anzeigename, login):
        prefix = str(prefix or "").strip()
        if prefix:
            for trenner in (":", " -", " –"):
                if rest.lower().startswith(prefix.lower() + trenner):
                    rest = rest[len(prefix) + len(trenner):].strip()
    return rest


def titel_mit_tags(titel_roh, anzeigename="", login="", spiel_oder_event="", situation_tag=""):
    """Baut den fertigen YouTube-Titel.

    Rueckgabe: (reiner_text, voller_titel, tags). reiner_text hoechstens 60 Zeichen,
    voller_titel hoechstens 100 Zeichen, tags hoechstens 3 Hashtags.
    """
    text = titel_text(titel_roh, anzeigename, login)
    tags = tags_fuer(anzeigename, spiel_oder_event, situation_tag)
    # Auch die Hashtags allein duerfen 100 Zeichen nicht sprengen.
    while tags and len(" " + " ".join(tags)) > TITEL_GESAMT_MAX:
        if len(tags) == 1:
            tags[0] = tags[0][:TITEL_GESAMT_MAX - 1]
            break
        tags.pop()
    hinten = (" " + " ".join(tags)) if tags else ""
    frei = max(0, TITEL_GESAMT_MAX - len(hinten))
    if len(text) > frei:
        text = kuerzen(text, frei)
    voll = (text + hinten).strip() if text else hinten.strip()
    return text, voll, tags


def suchsatz(anzeigename, situation, spiel_oder_event=""):
    """Erste Zeile der Beschreibung: "<Anzeigename> <Situation> in <Spiel/Event> – Twitch Clip"."""
    name = str(anzeigename or "").strip()
    situation = str(situation or "").strip()
    spiel = str(spiel_oder_event or "").strip()
    teile = " ".join(x for x in (name, situation) if x).strip()
    # Steht das Spiel oder Event schon in der Situation, nicht doppelt anhaengen.
    if teile and spiel and spiel.lower() not in situation.lower():
        return f"{teile} in {spiel} – Twitch Clip"
    if teile:
        return f"{teile} – Twitch Clip"
    if spiel:
        return f"{spiel} – Twitch Clip"
    return "Twitch Clip"


def api_tags(anzeigename, spiel_oder_event="", situation_tag=""):
    """Tags fuer die YouTube-API: Anzeigename, Spiel/Event, Situations-Tag, Twitch, Clip."""
    tags = []
    for wert in (anzeigename, spiel_oder_event, situations_tag(wert=situation_tag),
                 "Twitch", "Clip"):
        text = "".join(ch for ch in str(wert or "") if ch.isalnum())
        if text and text.lower() not in {t.lower() for t in tags}:
            tags.append(text)
    return tags
