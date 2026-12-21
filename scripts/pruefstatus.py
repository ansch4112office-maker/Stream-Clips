"""Zentraler Pruefstatus fuer die Gemini-Videopruefung (review_clips.py).

Drei Zustaende:
  BESTANDEN       Gemini hat den Kandidaten geprueft und behalten.
  ABGELEHNT       Gemini hat den Kandidaten geprueft und aussortiert.
  NICHT_GEPRUEFT  Die Pruefung ist nach allen Wiederholungen fehlgeschlagen
                  (API-Fehler, Timeout, leere oder ungueltige Antwort).

Nur BESTANDEN darf veroeffentlicht werden. ABGELEHNT und NICHT_GEPRUEFT nie.
Wiederholungen mit Backoff, die Pruefung der Antwort und die Entscheidung, ob
veroeffentlicht werden darf, stehen hier an einer zentralen Stelle.
"""
import time

BESTANDEN = "BESTANDEN"
ABGELEHNT = "ABGELEHNT"
NICHT_GEPRUEFT = "NICHT_GEPRUEFT"
ALLE = (BESTANDEN, ABGELEHNT, NICHT_GEPRUEFT)
VEROEFFENTLICHBAR = frozenset({BESTANDEN})

VERSUCHE = 3              # hoechstens so viele Gemini-Aufrufe pro Kandidat
BACKOFF_SEKUNDEN = 2.0    # Wartezeit vor Versuch 2: 2 s, vor Versuch 3: 4 s

PFLICHTZAHLEN = ("score", "start", "end")
PFLICHTNOTEN = ("hook", "verstaendlich", "pointe", "emotion")


def ist_gueltige_antwort(ans):
    """True, wenn die Gemini-Antwort brauchbar ist (kein leeres/ungueltiges Objekt)."""
    if not isinstance(ans, dict) or not ans:
        return False
    if not isinstance(ans.get("keep"), bool):
        return False
    for feld in PFLICHTZAHLEN:
        try:
            wert = float(ans[feld])
        except (KeyError, TypeError, ValueError):
            return False
        if wert != wert:  # NaN
            return False
    for feld in PFLICHTNOTEN:
        try:
            int(ans[feld])
        except (KeyError, TypeError, ValueError):
            return False
    return True


def frage_mit_wiederholung(ask_fn, parts, schema, versuche=None, backoff=None,
                           schlaf=None, log=None, temperature=0.2):
    """Fragt Gemini bis zu `versuche` Mal; gibt (antwort, fehler) zurueck.

    Bei API-Fehler, Timeout, leerer oder ungueltiger Antwort wird mit Backoff erneut
    gefragt. Ist die Antwort danach weiter unbrauchbar, ist `antwort` None und `fehler`
    beschreibt den letzten Grund. `ask_fn` wird mit attempts=1 aufgerufen, damit die
    Wiederholungen hier zentral gezaehlt und protokolliert werden.
    """
    versuche = VERSUCHE if versuche is None else max(1, int(versuche))
    backoff = BACKOFF_SEKUNDEN if backoff is None else max(0.0, float(backoff))
    schlaf = time.sleep if schlaf is None else schlaf
    log = print if log is None else log
    letzter_fehler = "unbekannt"
    for versuch in range(1, versuche + 1):
        try:
            ans = ask_fn(parts, schema, temperature=temperature, attempts=1)
        except (Exception, SystemExit) as ex:
            letzter_fehler = f"{type(ex).__name__}: {str(ex)[:200]}"
            ans = None
        else:
            if ist_gueltige_antwort(ans):
                if versuch > 1:
                    log(f"Gemini-Pruefung im Versuch {versuch}/{versuche} erfolgreich.")
                return ans, ""
            letzter_fehler = "leere oder ungueltige Antwort"
        if versuch < versuche:
            warte = backoff * (2 ** (versuch - 1))
            log(f"Gemini-Pruefung Versuch {versuch}/{versuche} fehlgeschlagen "
                f"({letzter_fehler}), neuer Versuch in {warte:.1f} s.")
            if warte > 0:
                schlaf(warte)
    return None, letzter_fehler


def status_aus_keep(keep):
    """Pruefstatus aus einer getroffenen Entscheidung (nur nach gueltiger Pruefung)."""
    return BESTANDEN if keep else ABGELEHNT


def darf_veroeffentlicht_werden(status):
    """Nur ein BESTANDENER Clip darf weiter in die Veroeffentlichung."""
    return str(status or "") == BESTANDEN


def log_status(status, grund="", log=None):
    """Schreibt den Pruefstatus deutlich ins Log."""
    log = print if log is None else log
    text = f"PRUEFSTATUS {status}"
    if grund:
        text += f": {grund}"
    if status == NICHT_GEPRUEFT:
        text += " -> wird NICHT veroeffentlicht"
    log(text)
