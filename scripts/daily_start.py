"""Sucht pro Streamer das neueste fertige, noch nicht verarbeitete VOD und startet dafuer auto_clips.yml.

Aufruf: python scripts/daily_start.py

Schreibt fuer jeden gefundenen Lauf eine pending-Datei data/pending/<run_id>.json (run_id, streamer,
vod_id, vod_url, vod_title, Startzeit, Versuch), committet und pusht sie. VODs kommen hier NICHT
mehr in data/processed_vods.txt: Das passiert erst in veroeffentlichen.yml, wenn die Clips
veroeffentlicht (oder endgueltig verworfen) sind. So kann ein fehlgeschlagener Lauf wiederholt werden.

VODs aus data/processed_vods.txt und aus data/pending/ werden uebersprungen. Nach zwei erfolglosen
Versuchen steht das VOD in processed_vods.txt (das macht daily_collect.py), also auch dort.

Ganz am Ende: Gibt es pending-Laeufe und laeuft oder wartet kein Auto-Clips-Lauf mehr, wird
veroeffentlichen.yml gestartet. Im Normalfall uebernimmt das der Job "melden" in auto_clips.yml.

Optional (Umgebungsvariablen):
  MAX_HOURS     so viele Stunden vom VOD-Anfang werden hoechstens analysiert, Standard 10
  MIN_MIN       kuerzere VODs werden uebersprungen, Standard 30 Minuten
  MAX_AGE_H     aeltere VODs werden uebersprungen, Standard 36 Stunden
  GH_RUN_LIMIT  wie viele Laeufe gh run list liefert, Standard 100 (das Maximum der GitHub-API).
                Mit 37 Streamern und mehreren Taeglich-Laeufen pro Tag reichten 50 nicht: der
                aelteste gestartete Lauf fiel aus der Liste, bekam keine pending-Datei und wurde
                nie veroeffentlicht.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

import stand

MAX_HOURS = float(os.environ.get("MAX_HOURS", "10"))
MIN_SEC = float(os.environ.get("MIN_MIN", "30")) * 60
MAX_AGE = float(os.environ.get("MAX_AGE_H", "36")) * 3600
RUN_LIMIT = int(os.environ.get("GH_RUN_LIMIT", "100"))


def hms(sec):
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def streamers():
    with open("streamers.txt", encoding="utf-8") as f:
        return [l.strip().lower() for l in f if l.strip() and not l.startswith("#")]


def vods_of(streamer):
    """Die drei neuesten VODs eines Streamers (neueste zuerst) ueber yt-dlp."""
    url = f"https://www.twitch.tv/{streamer}/videos?filter=archives&sort=time"
    r = stand.sh(["yt-dlp", "-j", "--playlist-items", "1-3", url], timeout=300)
    vods = []
    for line in r.stdout.splitlines():
        try:
            vods.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return vods, r.stderr


def pick_vod(streamer, vods, done, vergeben):
    """Neuestes brauchbares VOD oder None. Gleiche Filter wie bisher."""
    now = time.time()
    for v in vods:  # neueste zuerst
        vid = str(v.get("id"))
        dur, ts = v.get("duration"), v.get("timestamp")
        if not dur or not ts:
            continue
        if vid in done:
            continue
        if vid in vergeben:
            print(f"{streamer}: VOD {vid} ist schon vorgemerkt, wird uebersprungen")
            continue
        if ts + dur > now - 900:  # Stream laeuft noch oder ist gerade erst zu Ende
            print(f"{streamer}: VOD {vid} noch nicht fertig")
            continue
        if now - (ts + dur) > MAX_AGE:
            continue
        if dur < MIN_SEC:
            continue
        return vid, v.get("webpage_url") or f"https://www.twitch.tv/videos/{vid}", dur, v.get("title", "")
    return None


def start_run(streamer, vod_url, end):
    g = stand.sh(
        ["gh", "workflow", "run", "auto_clips.yml",
         "-f", f"vod_url={vod_url}", "-f", f"streamer={streamer}",
         "-f", "start=00:00:00", "-f", f"end={end}"],
        timeout=120,
    )
    if g.returncode != 0:
        print(f"{streamer}: Start fehlgeschlagen: {stand.kurz(g.stderr)}")
        return False
    return True


def find_runs(started, began):
    """Ordnet den gestarteten Laeufen ihre run_id zu. Neue Laeufe brauchen einen Moment, bis sie
    in gh run list auftauchen; deshalb ein paar Versuche."""
    offen = list(started)
    gefunden = []
    for versuch in range(4):
        if not offen:
            break
        listed = stand.list_runs("auto_clips.yml", limit=RUN_LIMIT, event="workflow_dispatch") or []
        if len(listed) >= RUN_LIMIT:
            print(f"Hinweis: gh run list hat das Limit von {RUN_LIMIT} erreicht.")
        noch_offen = []
        for s in offen:
            mine = [
                x for x in listed
                if x.get("displayTitle") == f"Auto-Clips {s['streamer']}"
                and _created(x.get("createdAt")) is not None
                and _created(x.get("createdAt")) >= began
            ]
            if mine:
                s["run_id"] = max(mine, key=lambda x: x.get("createdAt") or "")["databaseId"]
                gefunden.append(s)
            else:
                noch_offen.append(s)
        offen = noch_offen
        if offen:
            time.sleep(45 if versuch == 0 else 20)
    return gefunden, offen


def _created(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def main():
    pause = stand.pause_grund(None)
    if pause:
        print("Upload-Pause, kein Taeglich-Lauf:", pause)
        stand.summary(f"## Taeglich\n\nKein Lauf: {pause}.\n\n"
                      "An diesem Tag werden keine VODs gesucht und keine Clip-Laeufe gestartet.\n")
        return 0
    began = datetime.now(timezone.utc)
    done = stand.processed_ids()
    vergeben = stand.pending_vods()
    versuche = stand.load_versuche()

    gestartet, fehlgeschlagen = [], []
    for st in streamers():
        vods, stderr = vods_of(st)
        if not vods:
            print(f"{st}: keine VODs gefunden ({stand.kurz(stderr, 200)})")
            continue
        pick = pick_vod(st, vods, done, vergeben)
        if not pick:
            print(f"{st}: kein neues VOD")
            continue
        vid, vod_url, dur, vod_title = pick
        end = hms(min(dur, MAX_HOURS * 3600))
        print(f"{st}: starte {vod_url} (0 bis {end}, VOD ist {hms(dur)} lang)")
        if not start_run(st, vod_url, end):
            fehlgeschlagen.append((st, "Start fehlgeschlagen"))
            continue
        done.add(vid)
        vergeben.add(vid)
        gestartet.append({"streamer": st, "vod_id": vid, "vod_url": vod_url, "vod_title": vod_title})

    gefunden, nicht_gefunden = find_runs(gestartet, began)

    # pending-Dateien und Versuchszaehler schreiben; processed_vods.txt bleibt unangetastet.
    for s in gefunden:
        versuch = int(versuche.get(s["vod_id"], 0) or 0) + 1
        versuche[s["vod_id"]] = versuch
        stand.write_json(
            os.path.join(stand.PENDING_DIR, f"{s['run_id']}.json"),
            {
                "run_id": s["run_id"],
                "streamer": s["streamer"],
                "vod_id": s["vod_id"],
                "vod_url": s["vod_url"],
                "vod_title": s["vod_title"],
                "started_at": stand.iso_now(),
                "versuch": versuch,
            },
        )
        print(f"vorgemerkt: {s['streamer']} (Lauf {s['run_id']}, Versuch {versuch})")

    if gefunden:
        stand.save_versuche(versuche)
        if not stand.commit_push(
            [stand.PENDING_DIR, stand.VERSUCHE],
            f"Clip-Laeufe vorgemerkt ({len(gefunden)})",
        ):
            print("WARNUNG: pending-Dateien konnten nicht gepusht werden.")

    zeilen = ["## Taeglich", ""]
    zeilen.append(f"- Streamer geprueft: {len(streamers())}")
    zeilen.append(f"- Neue Clip-Laeufe: {len(gefunden)}")
    for s in gefunden:
        zeilen.append(f"  - {s['streamer']}: Lauf {s['run_id']} (Versuch {versuche.get(s['vod_id'], '?')})")
    if not gefunden:
        zeilen.append("- Keine neuen VODs.")
    if fehlgeschlagen:
        zeilen.append("")
        zeilen.append("### Start fehlgeschlagen")
        for st, grund in fehlgeschlagen:
            zeilen.append(f"- **{st}**: {grund}")
    if nicht_gefunden:
        zeilen.append("")
        zeilen.append("### WARNUNG: Lauf nach dem Start nicht gefunden")
        zeilen.append(
            "Diese Laeufe wurden gestartet, tauchten aber nicht in `gh run list` auf. "
            "Sie haben keine pending-Datei und werden beim naechsten Mal erneut versucht:"
        )
        for s in nicht_gefunden:
            zeilen.append(f"- **{s['streamer']}** ({s['vod_id']}): {s['vod_url']}")
    zeilen.append("")
    zeilen.append(f"- Offene pending-Laeufe: {len(stand.pending_files())}")

    # Ganz am Ende: Wenn pending-Laeufe da sind und kein Auto-Clips-Lauf mehr aktiv ist, muss
    # dieser Workflow veroeffentlichen.yml starten - sonst wuerde es niemand tun, wenn alle Laeufe
    # schon vor dem Ende von Taeglich fertig sind.
    if stand.pending_files():
        aktive = stand.active_runs("auto_clips.yml")
        if aktive is None:
            zeilen.append("- Pruefung auf aktive Auto-Clips-Laeufe fehlgeschlagen, veroeffentlichen.yml nicht gestartet.")
        elif aktive:
            zeilen.append(f"- {len(aktive)} Auto-Clips-Laeufe laufen noch; veroeffentlichen.yml startet danach der Job \"melden\".")
        else:
            ok, msg = stand.start_workflow("veroeffentlichen.yml")
            if ok:
                zeilen.append("- Kein Auto-Clips-Lauf mehr aktiv: veroeffentlichen.yml gestartet.")
                print("veroeffentlichen.yml gestartet")
            else:
                zeilen.append(f"- Start von veroeffentlichen.yml fehlgeschlagen: {msg}")
                print("Start von veroeffentlichen.yml fehlgeschlagen:", msg)

    stand.summary("\n".join(zeilen))
    print("\n".join(zeilen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
