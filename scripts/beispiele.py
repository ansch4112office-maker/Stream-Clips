"""Eigene Beispiel-Clips (data/beispiele.jsonl) als Hinweis fuer die Prompts von Gemini."""
import json

DATEI = "data/beispiele.jsonl"
MAX_BEISPIELE = 8  # nur die neuesten, damit der Prompt klein bleibt


def laden(pfad=DATEI):
    out = []
    try:
        with open(pfad, encoding="utf-8") as f:
            for z in f:
                try:
                    d = json.loads(z)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("muster"):
                    out.append(d)
    except OSError:
        pass
    return out


def hinweis(pfad=DATEI):
    """Textblock fuer den Prompt; leer, wenn es keine Beispiele gibt."""
    liste = laden(pfad)[-MAX_BEISPIELE:]
    if not liste:
        return ""
    zeilen = [
        "",
        "VORBILDER: Diese Stellen hat der Kanalbetreiber selbst als besonders witzig oder gut",
        "ausgewaehlt. Bevorzuge Momente mit aehnlichem Muster (Art des Humors, Aufbau, Reaktion,",
        "Einstieg, Ende) und bewerte sie hoeher. Uebernimm nicht Inhalt, Namen oder Titel. Gutes,",
        "das anders ist, bleibt erlaubt.",
    ]
    for i, d in enumerate(liste, 1):
        warum = f" Meinung des Betreibers: {d['warum']}" if d.get("warum") else ""
        zeilen.append(
            f"{i}. ({d.get('kind', '?')}, {d.get('laenge', '?')} s) Muster: {d['muster']} "
            f"Einstieg: {d.get('einstieg', '?')} Ende: {d.get('ende', '?')}{warum}"
        )
    return "\n".join(zeilen) + "\n"
