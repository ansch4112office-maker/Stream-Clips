"""Kurzer Upload-Test fuer einen Kanal (YouTube und optional TikTok). Laedt standardmaessig
privat hoch (YouTube: private, TikTok: SELF_ONLY), damit nichts oeffentlich wird.

Aufruf (aus dem Projektordner, mit gesetzten Secrets als Umgebungsvariablen):
  python scripts/upload_test.py --kanal haupt --video test.mp4
  python scripts/upload_test.py --kanal astreamer --video test.mp4 --ohne-tiktok

Der Kanal ist ein Schluessel aus kanaele.json ("haupt", "astreamer"). Der Test zeigt an,
welche Variablennamen benutzt werden und ob der Upload geklappt hat. Ob es der richtige
Account war, pruefst du danach im YouTube Studio (privates Testvideo) bzw. in der TikTok-App
(Beitrag "Nur ich"). Werte von Secrets und Account-IDs werden nicht ausgegeben.
"""
import argparse
import os
import sys

# Vor dem Import von daily_publish setzen: der Test soll nie oeffentlich sein.
os.environ.setdefault("PRIVACY", "private")
os.environ.setdefault("TIKTOK_PRIVACY", "privat")

import daily_publish  # noqa: E402
import kanaele  # noqa: E402
import stand  # noqa: E402
import tiktok  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Upload-Test fuer einen Kanal (privat).")
    ap.add_argument("--kanal", default=kanaele.standard())
    ap.add_argument("--video", required=True)
    ap.add_argument("--titel", default="Upload-Test")
    ap.add_argument("--ohne-youtube", action="store_true")
    ap.add_argument("--ohne-tiktok", action="store_true")
    args = ap.parse_args(argv)

    kanal = args.kanal
    gueltig = kanaele.kanaele()
    if kanal not in gueltig:
        print(f"Unbekannter Kanal {kanal!r}. Erlaubt: {', '.join(gueltig)}")
        return 2
    if not os.path.isfile(args.video):
        print(f"Videodatei fehlt: {args.video}")
        return 2
    print(f"Kanal: {kanal} ({kanaele.name(kanal)})  Video: {args.video} ({os.path.getsize(args.video)} Bytes)")
    print("Hinweis: Test laeuft privat (YouTube private, TikTok SELF_ONLY).")

    fehler = 0
    if not args.ohne_youtube:
        env = kanaele.youtube_env(kanal)
        fehlend = kanaele.youtube_fehlt(kanal)
        print(f"\nYouTube: Variablen {env['client_id']}, {env['client_secret']}, {env['refresh_token']}")
        if fehlend:
            print("  FEHLER: fehlende Zugangsdaten: " + ", ".join(fehlend))
            fehler += 1
        else:
            status, video_id, grund = daily_publish.youtube_upload(
                args.video, args.titel, "Test", titel_voll=args.titel,
                beschreibung_text="Testvideo fuer den Upload-Test. Kann geloescht werden.",
                tags_liste=["Test"], kanal=kanal,
            )
            if status == stand.STATUS_HOCHGELADEN:
                print(f"  OK: hochgeladen, Video-ID {video_id}")
                print(f"  Link: https://youtube.com/watch?v={video_id}")
                print("  Pruefe im YouTube Studio des Zielkanals, ob dort das private Testvideo steht.")
            else:
                print(f"  FEHLER: Status {status}: {grund}")
                fehler += 1

    if not args.ohne_tiktok:
        env_name = kanaele.tiktok_env_name(kanal)
        account_id = kanaele.tiktok_account_id(kanal)
        print(f"\nTikTok: Account-Variable {env_name or '(keine)'}")
        tpause = stand.pause_grund(None) or stand.tiktok_pause_grund(None)
        if tpause:
            print("  uebersprungen:", tpause)
        elif not tiktok.aktiv():
            print("  uebersprungen: TIKTOK_AKTIV ist aus")
        elif not os.environ.get("ZERNIO_API_KEY", "").strip():
            print("  FEHLER: ZERNIO_API_KEY fehlt")
            fehler += 1
        elif not env_name or not account_id:
            print(f"  FEHLER: {env_name or 'Account-Variable'} ist leer oder nicht gesetzt")
            fehler += 1
        else:
            status, post_id, grund = tiktok.upload(
                args.video, args.titel, "Test", geplant="",
                account_id=account_id, account_env=env_name,
            )
            if status == stand.STATUS_HOCHGELADEN:
                print(f"  OK: hochgeladen, Post-ID {post_id}")
                print("  Pruefe in der TikTok-App des Zielkontos, ob der Beitrag 'Nur ich' da ist.")
            else:
                print(f"  FEHLER: Status {status}: {grund}")
                fehler += 1

    print("\nErgebnis:", "alles OK" if fehler == 0 else f"{fehler} Fehler")
    return 0 if fehler == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
