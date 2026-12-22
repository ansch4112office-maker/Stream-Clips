"""Listet die in Zernio verbundenen TikTok-Accounts mit ihren Account-IDs.

Aufruf (aus dem Projektordner):
  ZERNIO_API_KEY=dein_key python scripts/zernio_accounts.py
  (Windows PowerShell: $env:ZERNIO_API_KEY="dein_key"; python scripts/zernio_accounts.py)

Die Account-ID des Hauptkanals gehoert in GitHub in die Variable ZERNIO_TIKTOK_ACCOUNT_ID,
die des zweiten Kanals in ZERNIO_TIKTOK_ACCOUNT_ID_2. Der Key wird nicht gespeichert.
"""
import json
import os
import sys

import tiktok


def main():
    key = os.environ.get("ZERNIO_API_KEY", "").strip()
    if not key:
        print("ZERNIO_API_KEY fehlt. Als Umgebungsvariable setzen und nochmal starten.")
        return 2
    try:
        code, roh, _ = tiktok._api(key, "GET", "/v1/accounts?platform=tiktok")
    except Exception as e:  # noqa: BLE001
        print("Abfrage fehlgeschlagen:", tiktok.stand.kurz(repr(e), 200))
        return 1
    if code != 200:
        print(f"Zernio antwortet mit HTTP {code}: {tiktok.stand.kurz(roh, 300)}")
        return 1
    try:
        daten = json.loads(roh)
    except ValueError:
        print("Antwort unlesbar:", tiktok.stand.kurz(roh, 200))
        return 1
    konten = [k for k in (daten.get("accounts") if isinstance(daten, dict) else []) or []
              if isinstance(k, dict) and k.get("platform") == "tiktok"]
    if not konten:
        print("Kein TikTok-Account in Zernio verbunden.")
        return 1
    print(f"{len(konten)} TikTok-Account(s) in Zernio verbunden:")
    for i, k in enumerate(konten, 1):
        kennung = k.get("accountId") or k.get("_id") or k.get("id") or "?"
        name = k.get("username") or k.get("displayName") or k.get("name") or ""
        ifname = k.get("displayName") or k.get("name") or ""
        zusatz = f" ({ifname})" if ifname and ifname != name else ""
        print(f"  {i}. accountId: {kennung}  {name}{zusatz}")
    print()
    print("Hauptkanal  -> GitHub-Variable ZERNIO_TIKTOK_ACCOUNT_ID")
    print("Zweiter Kanal -> GitHub-Variable ZERNIO_TIKTOK_ACCOUNT_ID_2")
    print("Beide IDs muessen zu zwei verschiedenen verbundenen Konten gehoeren.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
