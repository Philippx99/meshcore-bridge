# MeshCore Web-Bridge unter Windows 10/11

1. **Python installieren:** Python 3.10 oder neuer von python.org, dabei „Add python.exe to PATH“ anhaken.
2. **Node koppeln:** Der Node braucht die *Companion-BLE*-Firmware. Windows-Einstellungen → Bluetooth → Gerät hinzufügen → `MeshCore-…`. PIN: die am Display angezeigte, sonst meist `123456`. Vorher die MeshCore-App am Handy trennen, denn der Node nimmt nur eine Verbindung an.
3. **Installieren** (PowerShell im Ordner `meshcore-bridge`):

       py -m venv .venv
       .venv\Scripts\python -m pip install -r requirements.txt

4. **Starten:**

       .venv\Scripts\python bridge.py

5. **Firewall:** Bei der Nachfrage den Zugriff für **private Netzwerke** erlauben. Das WLAN muss in Windows als „Privat“ eingestellt sein.
6. **Öffnen:** Die in der Konsole angezeigte URL (z. B. `http://192.168.178.20:8080`) am Handy aufrufen, dann „Geräte suchen“ und den Node wählen. Er wird gemerkt und automatisch neu verbunden.

## Hinweise
- **Kein Passwortschutz:** Jeder in deinem Netzwerk kann mitlesen und senden. Nicht im Gäste- oder öffentlichen WLAN nutzen und keine Portfreigabe im Router einrichten.
- Nachrichten landen nur in `messages.db`, solange `bridge.py` läuft. Den PC also nicht in den Ruhezustand gehen lassen.
- Verbindet er nicht: Node in Windows entfernen und neu koppeln, Node neu starten.
