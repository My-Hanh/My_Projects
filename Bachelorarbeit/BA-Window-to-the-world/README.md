# Window to the World

ZHAW-Bachelorprojekt: ein **kopplungsgesteuertes 3D-Fenster**. Eine Webcam verfolgt die Augenposition (MediaPipe); **Panda3D** rendert eine Landschaft hinter einem GLTF-Fensterrahmen. Die Kamera bewegt sich mit dem Kopf — Parallax simuliert den Blick durch ein feststehendes Fenster.

## Überblick

| Komponente | Technologie | Aufgabe |
|------------|-------------|---------|
| Tracking | MediaPipe Face Landmarker | Median der Augen-Landmarks \((x,y,z)\), \(x,y \in [0,1]\) |
| Pose | `tracking.lateral_pose_from_tracker` | Lateralpose \((2x-1,\, 2y-1,\, z)\) für Debug |
| Kamera (Standard) | `coords_transformation.real_world_metres_to_panda_eye_scene` | OpenCV-Welt [m] → Panda3D-Augenoffset (Szene) |
| Renderer | `panda3D_renderer.Renderer` | GLTF-Fenster, Landschaft, Standard-`PerspectiveLens` (FOV + Seitenverhältnis) |
| Debug | `debug_tool` | OpenCV-Dashboard neben dem Renderer |
| Unity (optional) | `src/unity_assets/`, `src/udp_client/` | UDP-Positionsstream für eine parallele Unity-Szene |

## Datenfluss

```
Webcam → track_eyes → Median (x,y,z)
              │
              ├─→ lateral_pose (Debug)
              ├─→ real_world [m] (UDP an Unity)
              │
              └─→ compute_screen_to_world_coords  [wenn RENDER_USE_IMAGE_TO_WORLD_CAMERA=True]
                        │
                        ├─ Pinhole: (u,v) + IPD-Tiefe → Metre (OpenCV: +X links, +Y unten, +Z aus Screen)
                        └─ real_world_metres_to_panda_eye_scene → Panda3D (+X rechts, +Z oben, Blick −Y)
                                    │
                                    └─→ Renderer.update_view_from_eye_offset
```

**Standardmodus** (`RENDER_USE_IMAGE_TO_WORLD_CAMERA = True` in `config.py`): Tiefe aus ähnlichen Dreiecken über die Iris-IPD (`REAL_PUPIL_DISTANCE`, `MEDIAPIPE_PUPIL_DISTANCE`). Kalibrierte Webcam-Offsets (`WEBCAM_OFFSET_*`) und `Z_REFERENCE_DEPTH` verschieben die neutrale Pose.

**Alternativ** (`RENDER_USE_IMAGE_TO_WORLD_CAMERA = False`): reine Lateralpose \([-1,1]\) → Kameratranslation über `lateral_pose_to_panda_eye_offset` (Frustum an `render_nominal_eye_distance`).

Kalibrierung (`calibration_wizard.py`): Kamerawahl, Bildschirmgrösse, IPD, Webcam-Offset, Brennweite/FOV → `calibration.json`.

## Voraussetzungen

- **Python** 3.10+
- **Webcam**; unter Windows ggf. [VC++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/)
- **GPU** hilfreich, für `main.py` nicht zwingend
- **Unity** (optional): nur für die UDP-Bridge in `src/unity_assets/`

## Installation

```powershell
cd BA-Window-to-the-world
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

MediaPipe-Modell **`face_landmarker.task`** nach `src/` legen (Pfad: `MODEL_PATH` in `config.py`):

```powershell
iwr "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task" -OutFile "src/face_landmarker.task"
```

## Start

```powershell
python src\main.py
```

Kalibrierung: `--no-wizard` / `--wizard`; Schalter `AUTO_START_CALIBRATION_WIZARD` in `config.py`.

### Steuerung

| Taste | Wirkung |
|-------|---------|
| **Q** / **ESC** | Beenden |
| **f** / **F** | Quer-Vollbild (Debugfenster) |
| **c** / **C** | Weltkoordinaten-Achsen ein/aus (Panda3D) |
| **W** / **A** / **S** / **D** | Kamerabasis in der Panda3D-Szene (Fenster/Landschaft bleiben fix) |

## Unity-Integration (optional)

Python sendet pro Frame die OpenCV-Weltkoordinaten [m] per UDP (`compute_screen_to_world_coords`).

| Einstellung | Standard | Beschreibung |
|-------------|----------|--------------|
| `TRACKING_UDP_HOST` | `127.0.0.1` | Ziel-IP |
| `TRACKING_UDP_PORT` | `1337` | UDP-Port (muss mit Unity `udp_Server` übereinstimmen) |

**Format:** ASCII `x,y,z` (Komma-getrennt).

- **`tracking.send_real_world_udp`**: OpenCV-Welt [m] aus `main.py` (nur wenn Pinhole-Daten verfügbar).
- **`udp_client.send_real_world_position`**: gleiches Format, direkt aufrufbar.
- **`Renderer.get_unity_projection_payload()`**: Kamera-/Linsen-Snapshot für externe Tools.

Unity-Skripte (in ein Unity-Projekt kopieren):

| Datei | Rolle |
|-------|--------|
| `udp_Server.cs` | UDP empfangen; OpenCV-Welt [m] → Unity |
| `OpenCVCoordinateConverter.cs` | Achsenwechsel OpenCV-Welt [m] → Unity |
| `CameraController.cs` | `MainCamera` aus UDP-Payloads bewegen |

Test des UDP-Senders ohne Unity (aus dem Repo-Root):

```powershell
python src\udp_client\udp_client.py
```

## Konfiguration (`config.py`)

Wesentliche Schalter:

| Konstante | Bedeutung |
|-----------|-----------|
| `RENDER_MODEL_PATH` | GLTF/GLB Fensterrahmen (`window_frame/window.glb`) |
| `RENDER_LANDSCAPE_MODEL_PATH` | Hintergrund-Landschaft |
| `RENDER_USE_IMAGE_TO_WORLD_CAMERA` | Pinhole+IPD vs. reine Lateralpose |
| `METRES_TO_PANDA3D_SCENE_UNITS` | Skalierung Metre → Panda3D-Einheiten |
| `Z_REFERENCE_DEPTH` | Referenztiefe [m] für neutrale Panda-Y-Position |

Kamera- und Display-Geometrie kommen aus `calibration.json` (via `reload_calibration()`).

## Projektstruktur

| Pfad | Rolle |
|------|--------|
| `src/main.py` | Einstieg, Tracking-Loop, Hotkeys, Renderer-Anbindung |
| `src/config.py` | Defaults, GLTF-Platzierung, `reload_calibration()` |
| `src/calibration_runtime.py` | Werte aus `calibration.json` |
| `src/calibration_wizard.py` | Interaktive Kalibrierung |
| `src/camera.py` | Webcam-Aufzählung und -Öffnung |
| `src/tracking.py` | MediaPipe, Lateralpose, UDP |
| `src/panda3D_renderer.py` | Szene, PBR, head-coupled Kamera |
| `src/debug_tool.py` | OpenCV-Debug-Dashboard |
| `src/display.py` | OpenCV/wx Fenster-Hilfen |
| `src/udp_client/` | UDP-Hilfsmodul für Unity |
| `src/unity_assets/` | Unity C#-Skripte für die UDP-Bridge |
| `src/window_frame/` | Fenster-GLB (+ Blender-Quelldatei) |
| `src/tree_mountain_terrain/` | Landschafts-GLB |
| `requirements.txt` | Python-Abhängigkeiten |
