MeshCore Web-Bridge verbindet einen MeshCore-Companion-Node per Bluetooth oder WLAN mit einer Web-Oberfläche in deinem Heimnetz. Du kannst am Handy, Tablet oder PC Kanal- und Direktnachrichten lesen und schreiben, empfangene Nodes ansehen und bei Nachrichten den Funkpfad anzeigen lassen. Alle von der Bridge empfangenen Nachrichten werden lokal in SQLite gespeichert. Läuft unter Windows und auf dem Raspberry Pi.

# MeshCore Web-Bridge unter Windows 10/11

1. **Python installieren:** Python 3.10 oder neuer von python.org, dabei „Add python.exe to PATH“ anhaken.
2. **Node koppeln:** Der Node braucht die *Companion-BLE*-Firmware. Windows-Einstellungen → Bluetooth → Gerät hinzufügen → `MeshCore-…`. PIN: die am Display angezeigte, sonst meist `123456`. Vorher die MeshCore-App am Handy trennen, denn der Node nimmt nur eine Verbindung an.
3. **Installieren** (PowerShell im Ordner `meshcore-bridge`):

       py -m venv .venv
       .venv\Scripts\python -m pip install -r requirements.txt

4. **Starten:**

       .venv\Scripts\python bridge.py

5. **Firewall:** Bei der Nachfrage den Zugriff für **private Netzwerke** erlauben. Das WLAN muss in Windows als „Privat“ eingestellt sein.
6. **Öffnen:** Die in der Konsole angezeigte URL (z. B. `http://192.168.178.20:1811`) am Handy aufrufen, dann „Geräte suchen“ und den Node wählen. Er wird gemerkt und automatisch neu verbunden.

## Hinweise
- **Kein Passwortschutz:** Jeder in deinem Netzwerk kann mitlesen und senden. Nicht im Gäste- oder öffentlichen WLAN nutzen und keine Portfreigabe im Router einrichten.
- Nachrichten landen nur in `messages.db`, solange `bridge.py` läuft. Den PC also nicht in den Ruhezustand gehen lassen.
- Verbindet er nicht: Node in Windows entfernen und neu koppeln, Node neu starten.

## Raspberry Pi (Raspberry Pi OS Bookworm oder neuer)
Ordner auf den Pi kopieren, darin `bash install-pi.sh` ausführen (ohne `sudo` davor). Die Bridge startet danach automatisch beim Booten.

- Log ansehen: `journalctl -u meshcore-bridge -f`
- Nach Änderungen: `sudo systemctl restart meshcore-bridge`
- Alte Nachrichten übernehmen: `messages.db` vor dem ersten Start in den Ordner kopieren.

## Node über WLAN (Windows und Pi)
Der Node braucht ein ESP32-Board mit *Companion-WiFi*-Firmware, die in deinem Heim-WLAN angemeldet ist. Im Router eine feste IP vergeben, dann unter „Geräte suchen“ die IP eintragen (Port 5000).
Der WLAN-Port des Nodes hat keine PIN: Jeder im Netzwerk kann dein Funkgerät nutzen.

## Bluetooth auf dem Pi (optional)
Vorher einmal koppeln: `bluetoothctl`, dann `scan on`, `pair <Adresse>` (PIN eingeben), `trust <Adresse>`, `disconnect <Adresse>`, `exit`.
