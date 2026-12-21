# Window to the World (Unity)

Unity-Renderer für ein **Window-to-the-World**: Die Kopfposition kommt per UDP (typischerweise aus OpenCV/Python) und bewegt die Szene-Kamera so, dass der Bildschirm wie ein Fenster in eine 3D-Welt wirkt.

Dieses Repository ist der Unity-Teil. Tracking und Koordinatentransformation liegen in der Python-/OpenCV-Pipeline; Unity empfängt Weltkoordinaten, mappt sie und setzt die Kamera.

## Repository

Im Git liegen `Assets/`, `Packages/`, `ProjectSettings/`, `.gitignore` und diese README. `Library/`, `Logs/`, `UserSettings/` und die IDE-Projektdateien erzeugt Unity lokal beim Öffnen.

## Voraussetzungen

- **Unity 6** (`6000.4.4f1`, siehe `ProjectSettings/ProjectVersion.txt`)
- Ein Sender, der Kopfpositionen als UDP an diesen Rechner schickt (Standardport **1337**)
- Windows: Firewall muss eingehende UDP-Pakete auf dem gewählten Port erlauben

## Szene

Einzige Szene: `Assets/Low Poly Nature Pack Lite/Demo.unity`. Die Landschaft besteht aus den Modellen des Low Poly Nature Pack Lite, die direkt in dieser Szene liegen. Dazu kommen die vier Skripte unter `Assets/` (`udp_Server`, `CameraController`, `OpenCVCoordinateConverter`, `TrackingWorldScale`).

## Starten

Es gibt keinen eigenen Build. Die Szene läuft im **Unity-Editor** (Play-Modus). Der Kopftracker ist ein separates Python-Programm und muss danach gestartet werden. Unity muss zuerst lauschen, sonst gehen die ersten UDP-Pakete verloren.

### 1. Unity-Szene starten

1. Projektordner in Unity Hub mit Version `6000.4.4f1` öffnen und warten, bis der Import fertig ist.
2. Im Project-Fenster `Assets/Low Poly Nature Pack Lite/Demo.unity` doppelklicken.
3. Prüfen, dass in der Hierarchy `udp_Server` und `CameraController` aktiv sind. **Port** am `udp_Server` bleibt `1337`, **Coordinate Input** bleibt `OpenCvWorldMetres`.
4. Fenster **Game** und **Console** sichtbar machen (`Window > General > Game` bzw. `Console`).
5. Oben **Play** drücken (Shortcut im Editor: Strg+P, nochmal zum Stoppen).

In der Console steht danach:

```text
[udp_Server] Listening on UDP port 1337 (OpenCvWorldMetres, ...)
```

Die Kamera bleibt an ihrer Szenenpose, bis das erste Paket ankommt. **Stop** beendet den Empfänger und gibt den Port frei.

### 2. Tracking-Sender starten

Im Python-Projekt `BA-Window-to-the-world` (Geschwisterordner), aus dessen Root:

```powershell
python src\main.py
```

Sobald ein Gesicht getrackt wird und Weltkoordinaten vorliegen, schickt `main.py` pro Frame `x,y,z` (OpenCV, Meter) an `127.0.0.1:1337`. Andere Ziele über die Umgebungsvariablen `TRACKING_UDP_HOST` und `TRACKING_UDP_PORT`. Beenden mit **Q** oder **ESC**.

Beim ersten gültigen Paket merkt sich `CameraController` die aktuelle Kamerapose als Referenz. Weitere Pakete verschieben die Kamera relativ dazu (Parallaxe). Referenz neu setzen: `CameraController` im Inspector, Kontextmenü **Recenter Camera Reference (current pose)**.

### Verbindung prüfen (ohne Kamera)

Ein einzelnes Testpaket, Unity muss im Play-Modus sein. Am `udp_Server` **Echo Payload** aktivieren, sonst kommt keine Antwort zurück (der Empfang funktioniert trotzdem):

```powershell
python src\udp_client\udp_client.py
```

In der Unity-Console erscheint das Paket, wenn **Log Received Messages** an ist. Die Kamera springt auf diese eine Pose und bleibt dort.

## UDP-Protokoll

Standardport: **1337** (Inspector von `udp_Server`).

UTF-8-Text, entweder CSV oder JSON. Zahlen mit Punkt als Dezimaltrenner (`InvariantCulture`).

**CSV** (mindestens drei Werte: `x,y,z`):

```text
0.12,-0.03,0.85
```

**JSON** (Array `pos` mit mindestens drei Werten):

```json
{"pos":[0.12,-0.03,0.85],"packet_id":1,"timestamp_ms":12345}
```

`packet_id` und `timestamp_ms` werden gelesen, wenn vorhanden; für die Kamerabewegung zählt `pos`.

### Koordinaten

`udp_Server` kennt zwei Eingabemodi (`Coordinate Input`):

| Modus | Bedeutung |
| --- | --- |
| **OpenCvWorldMetres** (Standard) | OpenCV-Welt in Metern, display-zentriert: **+X links**, **+Y unten**, **+Z zum Betrachter** (Python-Pinhole-Pfad). |
| **LateralNormalized** | Legacy: laterale Pose in \([-1, 1]\). |

OpenCV → Unity (`OpenCVCoordinateConverter`):

| OpenCV [m] | Unity |
| --- | --- |
| \(x, y, z\) | \((-z,\; -y,\; x)\) |

Unity-Welt: **+X rechts**, **+Y oben**, **+Z vorwärts**.

Anschließend skaliert `TrackingWorldScale` (gesetzt über **Unity World Scale** am `CameraController`) alle Achsen einheitlich.

## Komponenten

```
Python / OpenCV  --UDP-->  udp_Server  -->  OpenCVCoordinateConverter
                                              -->  TrackingWorldScale
                                              -->  CameraController  -->  Main Camera
```

| Script | Rolle |
| --- | --- |
| `Assets/udp_Server.cs` | UDP-Empfang im Hintergrundthread, Parse CSV/JSON, Achsenmapping, Queue ins Main-Thread-Update |
| `Assets/OpenCVCoordinateConverter.cs` | OpenCV-Meter → Unity-Achsen |
| `Assets/TrackingWorldScale.cs` | Gemeinsamer Skalierungsfaktor für Kamera und Logs |
| `Assets/CameraController.cs` | Referenzpose, horizontales Spiegeln, Offset, Smoothing, setzt die Zielkamera |

### Wichtige Inspector-Felder

**udp_Server**

- **Port** — UDP-Port (1337)
- **Coordinate Input** — `OpenCvWorldMetres` oder `LateralNormalized`
- **Log Received Messages** — jedes Paket in der Console
- **Echo Payload** — Paket an den Sender zurückschicken

**CameraController**

- **Udp Source** / **Target Camera** — bleiben oft leer (Suche nach `udp_Server` bzw. Main Camera)
- **Unity World Scale** — Skalierung Tracking → Unity-Einheiten (auch während Play änderbar)
- **Use Relative To Reference Point** — Bewegung relativ zur Pose beim ersten Paket
- **Mirror Horizontal** — horizontale Parallaxe spiegeln (Kopf links ↔ Kamera rechts)
- **World Position Offset** — zusätzlicher Offset nach dem Mapping
- **Smoothing** / **Snap To Latest When Live** — Interpolation vs. harte Übernahme der letzten Pose

## Drittanbieter

- [Low Poly Nature Pack Lite](https://assetstore.unity.com/) — Modelle, Textur und `Demo.unity` unter `Assets/Low Poly Nature Pack Lite/`. Nutzung nach der Unity Asset Store EULA.
