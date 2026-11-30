"""Startet veroeffentlichen.yml, wenn dieser Auto-Clips-Lauf der letzte ist.

Aufruf im Job "melden" von auto_clips.yml. Nur dieser Job hat actions: write.

Geprueft wird:
  1. Gibt es ausser dem eigenen noch einen Auto-Clips-Lauf, dessen Status nicht completed ist
     (laeuft, wartet, in der Warteschlange)?
  2. Laeuft oder wartet "Taeglich" noch?
Nur wenn beides nein ist, wird `gh workflow run veroeffentlichen.yml --ref main` gestartet.

Schlaegt eine Abfrage fehl, wird nichts gestartet und der Lauf bleibt gruen: der externe Wecker
um 20 Uhr faengt das auf.

Bekannt und akzeptiert: Zwei fast gleichzeitig endende Laeufe koennen sich gegenseitig sehen und
dann meldet keiner. Dafuer wird bewusst nichts Zusaetzliches gebaut.
"""
import os
import sys

import stand


def main():
    eigen = str(os.environ.get("GITHUB_RUN_ID", ""))
    andere = stand.active_runs("auto_clips.yml")
    if andere is None:
        print("Abfrage der Auto-Clips-Laeufe fehlgeschlagen, starte nichts.")
        return 0
    andere = [r for r in andere if str(r.get("databaseId")) != eigen]
    if andere:
        namen = ", ".join(
            f"{r.get('displayTitle') or r.get('databaseId')} ({r.get('status')})" for r in andere
        )
        print(f"{len(andere)} anderer Auto-Clips-Lauf/Laeufe aktiv: {namen} - starte nichts.")
        return 0

    taeglich = stand.active_runs("daily.yml")
    if taeglich is None:
        print("Abfrage von Taeglich fehlgeschlagen, starte nichts.")
        return 0
    if taeglich:
        print(f"Taeglich laeuft oder wartet noch ({taeglich[0].get('status')}), starte nichts.")
        return 0

    ok, msg = stand.start_workflow("veroeffentlichen.yml")
    print("veroeffentlichen.yml gestartet." if ok else f"Start von veroeffentlichen.yml fehlgeschlagen: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
