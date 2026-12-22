"""Sprachcodes zu Namen und Regeln fuer Titel in der VOD-Sprache.

analyze.py schreibt den von Whisper erkannten Sprachcode nach latest.json ("language").
pick_clips.py und review_clips.py verlangen die YouTube-Titel in dieser Sprache. Hier steht die
Zuordnung Code -> deutscher Name (alle Sprachen aus whisper/tokenizer.py) und was gilt, wenn ein
Code fehlt: Dann wird nicht stillschweigend Deutsch verlangt, sondern die im Transkript
gesprochene Sprache.
"""

# Alle Sprachen aus whisper/tokenizer.py (100 Codes), Namen auf Deutsch.
SPRACHNAMEN = {
    "en": "Englisch",
    "zh": "Chinesisch",
    "de": "Deutsch",
    "es": "Spanisch",
    "ru": "Russisch",
    "ko": "Koreanisch",
    "fr": "Franzoesisch",
    "ja": "Japanisch",
    "pt": "Portugiesisch",
    "tr": "Tuerkisch",
    "pl": "Polnisch",
    "ca": "Katalanisch",
    "nl": "Niederlaendisch",
    "ar": "Arabisch",
    "sv": "Schwedisch",
    "it": "Italienisch",
    "id": "Indonesisch",
    "hi": "Hindi",
    "fi": "Finnisch",
    "vi": "Vietnamesisch",
    "he": "Hebraeisch",
    "uk": "Ukrainisch",
    "el": "Griechisch",
    "ms": "Malaiisch",
    "cs": "Tschechisch",
    "ro": "Rumaenisch",
    "da": "Daenisch",
    "hu": "Ungarisch",
    "ta": "Tamil",
    "no": "Norwegisch",
    "th": "Thailaendisch",
    "ur": "Urdu",
    "hr": "Kroatisch",
    "bg": "Bulgarisch",
    "lt": "Litauisch",
    "la": "Latein",
    "mi": "Maori",
    "ml": "Malayalam",
    "cy": "Walisisch",
    "sk": "Slowakisch",
    "te": "Telugu",
    "fa": "Persisch",
    "lv": "Lettisch",
    "bn": "Bengalisch",
    "sr": "Serbisch",
    "az": "Aserbaidschanisch",
    "sl": "Slowenisch",
    "kn": "Kannada",
    "et": "Estnisch",
    "mk": "Mazedonisch",
    "br": "Bretonisch",
    "eu": "Baskisch",
    "is": "Islaendisch",
    "hy": "Armenisch",
    "ne": "Nepalesisch",
    "mn": "Mongolisch",
    "bs": "Bosnisch",
    "kk": "Kasachisch",
    "sq": "Albanisch",
    "sw": "Suaheli",
    "gl": "Galicisch",
    "mr": "Marathi",
    "pa": "Panjabi",
    "si": "Singhalesisch",
    "km": "Khmer",
    "sn": "Shona",
    "yo": "Yoruba",
    "so": "Somali",
    "af": "Afrikaans",
    "oc": "Okzitanisch",
    "ka": "Georgisch",
    "be": "Belarussisch",
    "tg": "Tadschikisch",
    "sd": "Sindhi",
    "gu": "Gujarati",
    "am": "Amharisch",
    "yi": "Jiddisch",
    "lo": "Laotisch",
    "uz": "Usbekisch",
    "fo": "Faeroeisch",
    "ht": "Haitianisch",
    "ps": "Paschtu",
    "tk": "Turkmenisch",
    "nn": "Nynorsk",
    "mt": "Maltesisch",
    "sa": "Sanskrit",
    "lb": "Luxemburgisch",
    "my": "Birmanisch",
    "bo": "Tibetisch",
    "tl": "Tagalog",
    "mg": "Malagasy",
    "as": "Assamesisch",
    "tt": "Tatarisch",
    "haw": "Hawaiianisch",
    "ln": "Lingala",
    "ha": "Hausa",
    "ba": "Baschkirisch",
    "jw": "Javanisch",
    "su": "Sundanesisch",
    "yue": "Kantonesisch",
}

# Werte, die "keine Sprache erkannt" bedeuten. Die fruehere analyze.py schrieb "unbekannt".
OHNE_SPRACHE = {"", "unbekannt", "unknown", "auto", "none", "null"}

# Sprache fuer Untertitel, wenn latest.json gar keinen Code enthaelt (aeltere Clips).
STANDARD = "de"


def erkannter_code(wert):
    """Sprachcode aus latest.json, klein und ohne Zierrat; "" wenn nichts erkannt wurde."""
    code = str(wert or "").strip().lower()
    return "" if code in OHNE_SPRACHE else code


def sprachcode(wert, standard=STANDARD):
    """Code fuer review.json und finalize.py: erkannter Code, sonst der Standard."""
    return erkannter_code(wert) or standard


def sprachname(code):
    """Deutscher Name zum Code oder "" wenn der Code nicht zugeordnet ist."""
    return SPRACHNAMEN.get(erkannter_code(code), "")


def titel_hinweis(wert):
    """Satz fuer die Gemini-Prompts: in welcher Sprache der Titel sein muss.

    Ein erkannter Code ausserhalb von SPRACHNAMEN darf nicht als Deutsch gelten. Dann (und wenn
    gar nichts erkannt wurde) gilt die im Transkript gesprochene Sprache.
    """
    code = erkannter_code(wert)
    name = sprachname(code)
    if name:
        return (
            f"Die Sprache dieses VODs ist {name} ({code}). Titel werden in dieser Sprache "
            f"geschrieben."
        )
    if code:
        return (
            f"Die Sprache dieses VODs hat den Code '{code}' (kein fester Name hinterlegt). Titel "
            f"werden in der im Transkript gesprochenen Sprache geschrieben, nicht auf Deutsch."
        )
    return (
        "Die Sprache dieses VODs ist nicht sicher erkannt. Titel werden in der Sprache geschrieben, "
        "in der das Transkript gesprochen ist, nicht auf Deutsch."
    )


def titel_sprache(wert):
    """Kurzform fuer "Titel in ..." in den Prompts."""
    name = sprachname(wert)
    if name:
        return name
    return "der im Transkript gesprochenen Sprache"


def streamer_liste():
    """Logins aus streamers.txt (klein geschrieben); leere Menge, wenn die Datei fehlt."""
    import os

    pfad = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "streamers.txt")
    try:
        with open(pfad, encoding="utf-8") as f:
            return {z.strip().lower() for z in f if z.strip() and not z.startswith("#")}
    except OSError:
        return set()


def ist_deutscher_streamer(login):
    """True, wenn der Login in streamers.txt steht und auf dem Hauptkanal laeuft.

    streamers.txt enthaelt alle erlaubten Streamer beider Kanaele. Als deutsch gelten nur
    Streamer, die laut kanaele.json dem Standardkanal („haupt“) zugeordnet sind. Fuer sie wird
    die VOD-Sprache Deutsch festgelegt, auch wenn die Stichproben von Whisper etwas anderes
    raten (etwa englisches Spiel-Audio). Streamer anderer Kanaele (z. B. englische NA-Streamer
    auf „astreamer“) werden nicht auf Deutsch gezwungen.
    """
    login = str(login or "").strip().lower()
    if not login or login not in streamer_liste():
        return False
    try:
        import kanaele
        return kanaele.kanal_fuer(login) == kanaele.standard()
    except Exception:  # noqa: BLE001 - ohne Kanal-Konfiguration wie bisher behandeln
        return True
