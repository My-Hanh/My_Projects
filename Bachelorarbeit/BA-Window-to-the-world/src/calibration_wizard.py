"""Interactive wizard: camera, screen size, MediaPipe IPD, webcam offset, lens params → calibration.json."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from cv2_enumerate_cameras.camera_info import CameraInfo

import calibration_runtime as cal
import camera
import config as cfg
import display
import tracking

logger = logging.getLogger(__name__)

# OpenCV window title (must stay consistent for Win32 FindWindowW).
WIZARD_WINDOW_TITLE = "Kalibrierungsassistent"

_WIZARD_CANVAS_WIDTH = 1280
_WIZARD_CANVAS_HEIGHT = 820
_BUTTON_HEIGHT = 56
_BUTTON_WIDTH = 220
_BUTTON_GAP = 24

_IPD_SAMPLE_SECONDS = 4.0
_MIN_IPD_SAMPLES = 12
_PRE_STEP_COUNTDOWN_SECONDS = 2.0

_NUMERIC_STEP_SCREEN_M = 0.01
_NUMERIC_STEP_OFFSET_M = 0.005
_NUMERIC_STEP_FOCAL_M = 0.0001
_NUMERIC_STEP_VFOV_DEG = 0.5

_LEFT_ARROW_KEYS = (2424832, 65361, 852096, 1113937)
_RIGHT_ARROW_KEYS = (2555904, 65363, 917504, 1113939)
_UP_ARROW_KEYS = (2490368, 65362, 1113938)
_DOWN_ARROW_KEYS = (2621440, 65364, 1113940)

_mouse_click_queue: list[tuple[int, int]] = []

# Sentinel: user chose "Zurueck" (previous step).
WIZARD_BACK = object()


def _on_wizard_mouse(event, x, y, flags, param) -> None:
    if event == cv2.EVENT_LBUTTONUP:
        _mouse_click_queue.append((int(x), int(y)))


def _consume_mouse_click() -> tuple[int, int] | None:
    if not _mouse_click_queue:
        return None
    return _mouse_click_queue.pop(0)


def _clear_mouse_clicks() -> None:
    _mouse_click_queue.clear()


def _create_wizard_canvas(color: tuple[int, int, int]) -> np.ndarray:
    canvas = np.zeros((_WIZARD_CANVAS_HEIGHT, _WIZARD_CANVAS_WIDTH, 3), dtype=np.uint8)
    canvas[:] = color
    return canvas


def _letterbox_to_wizard_canvas(
    frame: np.ndarray,
    bg_color: tuple[int, int, int] = (12, 12, 12),
) -> np.ndarray:
    """
    Fit camera frame into wizard canvas without aspect distortion.
    Remaining area is padded (letterbox/pillarbox).
    """
    src_h, src_w = frame.shape[:2]
    if src_h <= 0 or src_w <= 0:
        return _create_wizard_canvas(bg_color)

    dst_w = _WIZARD_CANVAS_WIDTH
    dst_h = _WIZARD_CANVAS_HEIGHT
    scale = min(dst_w / float(src_w), dst_h / float(src_h))
    fit_w = max(1, int(round(src_w * scale)))
    fit_h = max(1, int(round(src_h * scale)))

    resized = cv2.resize(frame, (fit_w, fit_h), interpolation=cv2.INTER_LINEAR)
    canvas = _create_wizard_canvas(bg_color)
    x0 = (dst_w - fit_w) // 2
    y0 = (dst_h - fit_h) // 2
    canvas[y0 : y0 + fit_h, x0 : x0 + fit_w] = resized
    return canvas


def _configure_wizard_window() -> None:
    """Center and enlarge wizard window for better readability."""
    if os.name == "nt":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            screen_w = int(user32.GetSystemMetrics(0))
            screen_h = int(user32.GetSystemMetrics(1))
            target_w = max(1000, min(1500, screen_w - 120))
            target_h = max(700, min(980, screen_h - 120))
            cv2.resizeWindow(WIZARD_WINDOW_TITLE, target_w, target_h)
            cv2.moveWindow(
                WIZARD_WINDOW_TITLE,
                max(0, (screen_w - target_w) // 2),
                max(0, (screen_h - target_h) // 2),
            )
        except Exception:
            logger.debug("Failed to set wizard geometry", exc_info=True)


def _draw_button(
    canvas: np.ndarray,
    rect: tuple[int, int, int, int],
    label: str,
    active: bool = False,
) -> None:
    x0, y0, x1, y1 = rect
    bg = (48, 130, 48) if active else (60, 60, 60)
    border = (120, 255, 120) if active else (150, 150, 150)
    cv2.rectangle(canvas, (x0, y0), (x1, y1), bg, -1)
    cv2.rectangle(canvas, (x0, y0), (x1, y1), border, 2)
    text_size = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.72, 2)[0]
    text_x = x0 + max(8, ((x1 - x0) - text_size[0]) // 2)
    text_y = y0 + max(26, ((y1 - y0) + text_size[1]) // 2)
    cv2.putText(
        canvas,
        label,
        (text_x, text_y),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.72,
        (245, 245, 245),
        2,
        cv2.LINE_AA,
    )


def _point_in_rect(point: tuple[int, int], rect: tuple[int, int, int, int]) -> bool:
    px, py = point
    x0, y0, x1, y1 = rect
    return x0 <= px <= x1 and y0 <= py <= y1


def _make_bottom_buttons(*, include_back: bool = False) -> dict[str, tuple[int, int, int, int]]:
    count = 3 if include_back else 2
    total_w = (_BUTTON_WIDTH * count) + (_BUTTON_GAP * (count - 1))
    left_x = (_WIZARD_CANVAS_WIDTH - total_w) // 2
    y0 = _WIZARD_CANVAS_HEIGHT - _BUTTON_HEIGHT - 26
    rects: dict[str, tuple[int, int, int, int]] = {}
    x = left_x
    if include_back:
        rects["back"] = (x, y0, x + _BUTTON_WIDTH, y0 + _BUTTON_HEIGHT)
        x += _BUTTON_WIDTH + _BUTTON_GAP
    rects["confirm"] = (x, y0, x + _BUTTON_WIDTH, y0 + _BUTTON_HEIGHT)
    x += _BUTTON_WIDTH + _BUTTON_GAP
    rects["cancel"] = (x, y0, x + _BUTTON_WIDTH, y0 + _BUTTON_HEIGHT)
    return rects


def _draw_nav_buttons(canvas: np.ndarray, *, include_back: bool = True) -> dict[str, tuple[int, int, int, int]]:
    buttons = _make_bottom_buttons(include_back=include_back)
    if include_back:
        _draw_button(canvas, buttons["back"], "Zurueck", active=False)
    _draw_button(canvas, buttons["confirm"], "Weiter", active=True)
    _draw_button(canvas, buttons["cancel"], "Abbrechen", active=False)
    return buttons


def _is_back_key(key: int) -> bool:
    """Navigation back (not text-field Backspace)."""
    key_ascii = key & 0xFF
    return key_ascii in (ord("b"), ord("B"), ord("z"), ord("Z"))


def _nav_action_from_click(
    click: tuple[int, int],
    buttons: dict[str, tuple[int, int, int, int]],
) -> str | None:
    if "back" in buttons and _point_in_rect(click, buttons["back"]):
        return "back"
    if _point_in_rect(click, buttons["confirm"]):
        return "confirm"
    if _point_in_rect(click, buttons["cancel"]):
        return "cancel"
    return None


def _nav_action_from_key(key: int, *, include_back: bool = True) -> str | None:
    if key < 0:
        return None
    key_ascii = key & 0xFF
    if include_back and _is_back_key(key):
        return "back"
    if key in (27,) or key_ascii in (ord("q"), ord("Q")):
        return "cancel"
    if key in (13, 10) or key_ascii in (13, 10, 32):
        return "confirm"
    return None


def _focus_wizard_window() -> None:
    """Try to bring wizard window to foreground on Windows."""
    if os.name != "nt":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, WIZARD_WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except Exception:
        logger.debug("Failed to focus wizard window", exc_info=True)


def _draw_camera_selection_screen(
    cameras: list[CameraInfo],
    selected_idx: int,
) -> dict[str, object]:
    """Render camera selection UI directly in the wizard window."""
    canvas = _create_wizard_canvas((18, 18, 18))
    cv2.putText(
        canvas,
        "Kalibrierungsassistent - Kameraauswahl",
        (36, 62),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.05,
        (0, 255, 0),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        "Tastatur: Pfeil hoch/runter oder W/S. EINGABE/LEERTASTE oeffnet die Kamera.",
        (36, 110),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.72,
        (220, 220, 220),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        "Maus: Zeile anklicken. Buttons Kamera oeffnen / Abbrechen.",
        (36, 150),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.68,
        (190, 190, 190),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        "Tipp: Zifferntaste 0-9 fuer direkte Auswahl. Q/ESC bricht ab.",
        (36, 182),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.64,
        (160, 160, 160),
        1,
        cv2.LINE_AA,
    )

    y = 244
    row_rects: list[tuple[int, int, int, int]] = []
    for idx, cam in enumerate(cameras):
        prefix = ">" if idx == selected_idx else " "
        color = (120, 255, 120) if idx == selected_idx else (200, 200, 200)
        row_y0 = y - 24
        row_y1 = y + 12
        row_rect = (34, row_y0, _WIZARD_CANVAS_WIDTH - 34, row_y1)
        row_rects.append(row_rect)
        if idx == selected_idx:
            cv2.rectangle(canvas, (row_rect[0], row_rect[1]), (row_rect[2], row_rect[3]), (52, 82, 52), -1)
            cv2.rectangle(canvas, (row_rect[0], row_rect[1]), (row_rect[2], row_rect[3]), (120, 255, 120), 1)
        text = f"{prefix} [{idx}] {camera.to_string(cam)}"
        cv2.putText(
            canvas,
            text,
            (44, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.74,
            color,
            2 if idx == selected_idx else 1,
            cv2.LINE_AA,
        )
        y += 42
        if y > (_WIZARD_CANVAS_HEIGHT - 120):
            break

    buttons = _make_bottom_buttons()
    _draw_button(canvas, buttons["confirm"], "Kamera oeffnen", active=True)
    _draw_button(canvas, buttons["cancel"], "Abbrechen", active=False)

    cv2.imshow(WIZARD_WINDOW_TITLE, canvas)
    return {"row_rects": row_rects, "buttons": buttons}


def _draw_status_screen(title: str, lines: list[str]) -> None:
    """Render a simple wizard status screen while background work runs."""
    canvas = _create_wizard_canvas((22, 22, 22))
    cv2.putText(
        canvas,
        title,
        (36, 70),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.05,
        (0, 255, 0),
        2,
        cv2.LINE_AA,
    )
    y = 164
    for line in lines:
        cv2.putText(
            canvas,
            line,
            (44, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.78,
            (220, 220, 220),
            2,
            cv2.LINE_AA,
        )
        y += 44
    cv2.imshow(WIZARD_WINDOW_TITLE, canvas)


def _open_camera_for_wizard(
    index: int,
    backend: int | None,
    *,
    loading_line: str,
    failed_title: str = "Kamera konnte nicht geoeffnet werden",
) -> cv2.VideoCapture:
    """Open camera with fast attempt first, then robust fallback."""
    _draw_status_screen(
        WIZARD_WINDOW_TITLE,
        [
            "Kamera wird geladen...",
            loading_line,
            "Bitte warten.",
        ],
    )
    cv2.waitKey(1)
    try:
        return camera.open_camera_index(index, backend, quick=True)
    except OSError:
        _draw_status_screen(
            WIZARD_WINDOW_TITLE,
            [
                "Kamera braucht laenger...",
                "Erneuter Versuch mit robuster Backend-Suche.",
                "Bitte warten.",
            ],
        )
        cv2.waitKey(1)
        try:
            return camera.open_camera_index(index, backend, quick=False)
        except OSError as exc:
            logger.warning("Failed to open camera index=%s backend=%s", index, backend, exc_info=exc)
            _draw_status_screen(
                failed_title,
                [
                    f"Kameraindex {index} probiert.",
                    "Berechtigungen pruefen und andere Webcam-Apps schliessen.",
                    "Beliebige Taste oder Klick zum Zurueck.",
                ],
            )
            while True:
                click = _consume_mouse_click()
                if click is not None:
                    break
                key_continue = cv2.waitKeyEx(30)
                if key_continue >= 0:
                    break
            raise


def _try_open_first_working_camera(max_index: int = 8) -> tuple[cv2.VideoCapture, CameraInfo | None]:
    """
    Probe camera indices directly and return the first one that opens.
    This bypasses camera enumeration issues on some Windows setups.
    """
    for idx in range(max(1, int(max_index))):
        _draw_status_screen(
            WIZARD_WINDOW_TITLE,
            [
                "Fallback-Kameraprobe...",
                f"Pruefe Kameraindex {idx}.",
                "Bitte warten.",
            ],
        )
        cv2.waitKey(1)
        try:
            cap = camera.open_camera_index(idx, None, quick=False)
            logger.info("Fallback probe opened camera index=%s.", idx)
            return cap, None
        except OSError:
            continue
    raise RuntimeError("Keine funktionierende Kamera (Fallback-Probe).")


def _select_camera_with_prompt() -> tuple[cv2.VideoCapture, CameraInfo | None]:
    _draw_status_screen(
        WIZARD_WINDOW_TITLE,
        [
            "Suche verfuegbare Kameras...",
            "Bitte warten.",
            "Wenn die Tastatur nicht reagiert, Assistentenfenster einmal anklicken.",
        ],
    )
    _focus_wizard_window()
    cv2.waitKey(1)

    if cfg.FORCE_CAMERA_INDEX is not None:
        logger.info(
            "Opening forced camera index=%s%s for calibration without enumeration.",
            cfg.FORCE_CAMERA_INDEX,
            f", backend={cfg.FORCE_CAMERA_BACKEND}" if cfg.FORCE_CAMERA_BACKEND is not None else "",
        )
        cap = _open_camera_for_wizard(
            cfg.FORCE_CAMERA_INDEX,
            cfg.FORCE_CAMERA_BACKEND,
            loading_line=f"Erzwungener Kameraindex {cfg.FORCE_CAMERA_INDEX} wird geoeffnet.",
        )
        return cap, None

    cameras = camera.list_cameras(test_access=False)
    if not cameras:
        logger.warning("Camera enumeration returned no devices. Starting fallback probe.")
        return _try_open_first_working_camera()
    if len(cameras) == 1:
        logger.info("Calibration camera auto-selected: %s", camera.to_string(cameras[0]))
        try:
            cap = _open_camera_for_wizard(
                cameras[0].index,
                cameras[0].backend,
                loading_line="Erkannte Kamera wird geoeffnet.",
            )
            return cap, cameras[0]
        except OSError:
            logger.warning("Single enumerated camera failed to open. Trying fallback probe.")
            return _try_open_first_working_camera()

    preferred_index = cfg.PREFERRED_CAMERA_INDEX
    preferred_backend = cfg.PREFERRED_CAMERA_BACKEND
    selected_idx = 0
    if preferred_index is not None and preferred_backend is not None:
        for idx, cam in enumerate(cameras):
            if int(cam.index) == int(preferred_index) and int(cam.backend) == int(preferred_backend):
                selected_idx = idx
                break

    while True:
        ui = _draw_camera_selection_screen(cameras, selected_idx)
        click = _consume_mouse_click()
        mouse_action_key = None
        if click is not None:
            row_rects = ui["row_rects"]
            buttons = ui["buttons"]
            for idx, rect in enumerate(row_rects):
                if _point_in_rect(click, rect):
                    selected_idx = idx
                    break
            else:
                if _point_in_rect(click, buttons["confirm"]):
                    mouse_action_key = 13
                elif _point_in_rect(click, buttons["cancel"]):
                    mouse_action_key = 27
            if mouse_action_key is None:
                # Row clicks only update selection and redraw immediately.
                continue

        key = mouse_action_key if mouse_action_key is not None else cv2.waitKeyEx(40)
        if key < 0:
            continue

        # Arrow-key scan codes on Windows OpenCV HighGUI.
        if key in (2490368, 65362, 1113938):  # Up arrow
            selected_idx = (selected_idx - 1) % len(cameras)
            continue
        if key in (2621440, 65364, 1113940):  # Down arrow
            selected_idx = (selected_idx + 1) % len(cameras)
            continue

        key_ascii = key & 0xFF
        if key_ascii in (ord("w"), ord("W"), ord("k"), ord("K")):
            selected_idx = (selected_idx - 1) % len(cameras)
            continue
        if key_ascii in (ord("s"), ord("S"), ord("j"), ord("J")):
            selected_idx = (selected_idx + 1) % len(cameras)
            continue

        # Direct numeric selection for first 10 cameras.
        if ord("0") <= key_ascii <= ord("9"):
            candidate_idx = key_ascii - ord("0")
            if candidate_idx < len(cameras):
                selected_idx = candidate_idx
                continue

        if key in (13, 10) or key_ascii in (13, 10, 32):  # Enter/Return/Space
            selected_camera = cameras[selected_idx]
            try:
                cap = _open_camera_for_wizard(
                    selected_camera.index,
                    selected_camera.backend,
                    loading_line=f"Auswahl [{selected_idx}] wird geoeffnet.",
                    failed_title="Ausgewaehlte Kamera konnte nicht geoeffnet werden",
                )
                logger.info("Calibration camera selected: %s", camera.to_string(selected_camera))
                return cap, selected_camera
            except OSError as exc:
                logger.warning("Selected camera failed to open: %s", camera.to_string(selected_camera), exc_info=exc)
                _draw_status_screen(
                    "Ausgewaehlte Kamera konnte nicht geoeffnet werden",
                    [
                        f"Versucht: [{selected_idx}] {camera.to_string(selected_camera, verbose=False)}",
                        "Andere Kamera waehlen.",
                        "Beliebige Taste oder Klick zum Weiter.",
                    ],
                )
                while True:
                    click = _consume_mouse_click()
                    if click is not None:
                        break
                    key_continue = cv2.waitKeyEx(30)
                    if key_continue >= 0:
                        break
                continue
        if key in (27,) or key_ascii in (ord("q"), ord("Q")):
            raise RuntimeError("Kameraauswahl vom Benutzer abgebrochen.")


def _show_live_preview(
    cap: cv2.VideoCapture,
    *,
    include_back: bool = False,
) -> bool | object:
    """
    Show live camera preview before calibration starts.

    Returns True to continue, False to cancel, or ``WIZARD_BACK`` for the previous step.
    """
    consecutive_read_failures = 0
    while True:
        try:
            frame = camera.read_frame(cap)
            consecutive_read_failures = 0
        except OSError:
            consecutive_read_failures += 1
            _draw_status_screen(
                WIZARD_WINDOW_TITLE,
                [
                    "Warte auf Kamerabilder...",
                    "Webcam angeschlossen lassen.",
                    "Q oder ESC zum Abbrechen.",
                ],
            )
            if consecutive_read_failures >= 40:
                _draw_status_screen(
                    "Kameravorschau fehlgeschlagen",
                    [
                        "Keine Bilder von der Kamera.",
                        "Andere App schliessen oder Webcam neu verbinden.",
                        "Beliebige Taste oder Klick beendet den Assistenten.",
                    ],
                )
                while True:
                    click = _consume_mouse_click()
                    if click is not None:
                        break
                    key_continue = cv2.waitKeyEx(30)
                    if key_continue >= 0:
                        break
                return False
            key = cv2.waitKeyEx(60)
            key_ascii = key & 0xFF
            if key in (27,) or key_ascii in (ord("q"), ord("Q")):
                return False
            continue
        display = _letterbox_to_wizard_canvas(frame)
        h, _ = display.shape[:2]

        cv2.putText(
            display,
            "Kameravorschau",
            (20, 36),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.0,
            (0, 255, 0),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            display,
            "Bildausschnitt und Licht vor der Kalibrierung pruefen.",
            (20, 68),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (230, 230, 230),
            2,
            cv2.LINE_AA,
        )
        hint = "EINGABE/LEERTASTE = weiter. Q/ESC = abbrechen."
        if include_back:
            hint += " B/RUECK = zurueck."
        cv2.putText(
            display,
            hint,
            (20, h - 42),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.64,
            (255, 220, 120),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            display,
            "Maus: Zurueck-, Weiter- oder Abbrechen-Button.",
            (20, h - 14),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.56,
            (180, 180, 180),
            1,
            cv2.LINE_AA,
        )
        buttons = _draw_nav_buttons(display, include_back=include_back)

        cv2.imshow(WIZARD_WINDOW_TITLE, display)
        click = _consume_mouse_click()
        if click is not None:
            action = _nav_action_from_click(click, buttons)
            if action == "confirm":
                return True
            if action == "cancel":
                return False
            if action == "back":
                return WIZARD_BACK
        key = cv2.waitKeyEx(1)
        action = _nav_action_from_key(key, include_back=include_back)
        if action == "confirm":
            return True
        if action == "cancel":
            return False
        if action == "back":
            return WIZARD_BACK


def _draw_arrow_tip(
    frame: np.ndarray,
    tip: tuple[int, int],
    direction: tuple[float, float],
    *,
    size: float = 10.0,
    color: tuple[int, int, int] = (200, 200, 200),
    thickness: int = 1,
) -> None:
    dx, dy = direction
    length = max(1e-6, (dx * dx + dy * dy) ** 0.5)
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    t1 = (int(tip[0] - ux * size + px * (size * 0.55)), int(tip[1] - uy * size + py * (size * 0.55)))
    t2 = (int(tip[0] - ux * size - px * (size * 0.55)), int(tip[1] - uy * size - py * (size * 0.55)))
    cv2.line(frame, tip, t1, color, thickness, cv2.LINE_AA)
    cv2.line(frame, tip, t2, color, thickness, cv2.LINE_AA)


def _next_timestamp_ms(state: dict[str, int]) -> int:
    now_ms = int(time.time() * 1000)
    if now_ms <= state["last_timestamp_ms"]:
        now_ms = state["last_timestamp_ms"] + 1
    state["last_timestamp_ms"] = now_ms
    return now_ms


def _show_countdown_notice(
    title: str,
    lines: list[str],
    *,
    allow_back: bool = True,
) -> bool | object:
    """Short full-screen notice. True = continue, False = cancel, ``WIZARD_BACK`` = previous step."""
    end = time.time() + _PRE_STEP_COUNTDOWN_SECONDS
    while time.time() < end:
        remaining = max(0.0, end - time.time())
        canvas = _create_wizard_canvas((24, 24, 30))
        cv2.putText(
            canvas,
            title,
            (36, 72),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.0,
            (0, 255, 0),
            2,
            cv2.LINE_AA,
        )
        y = 150
        for line in lines:
            cv2.putText(
                canvas,
                line,
                (44, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.72,
                (220, 220, 220),
                2,
                cv2.LINE_AA,
            )
            y += 40
        back_hint = "  B/RUECK = zurueck." if allow_back else ""
        cv2.putText(
            canvas,
            f"Start in {remaining:.1f} s  (Q = abbrechen){back_hint}",
            (44, y + 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.68,
            (255, 220, 120),
            2,
            cv2.LINE_AA,
        )
        cv2.imshow(WIZARD_WINDOW_TITLE, canvas)
        key = cv2.waitKeyEx(30)
        if key >= 0:
            action = _nav_action_from_key(key, include_back=allow_back)
            if action == "cancel":
                return False
            if action == "back":
                return WIZARD_BACK
    return True


def _try_get_monitor_size_m() -> tuple[float | None, float | None]:
    """Read primary monitor physical width/height from Windows WMI (centimetres → metres)."""
    if os.name != "nt":
        return None, None
    script = (
        "Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorBasicDisplayParams "
        "| Select-Object -First 1 MaxHorizontalImageSize, MaxVerticalImageSize "
        "| ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", script],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
        if not out:
            return None, None
        payload = json.loads(out)
        w_cm = float(payload.get("MaxHorizontalImageSize", 0.0))
        h_cm = float(payload.get("MaxVerticalImageSize", 0.0))
        w_m = w_cm / 100.0 if w_cm > 0.0 else None
        h_m = h_cm / 100.0 if h_cm > 0.0 else None
        return w_m, h_m
    except (subprocess.SubprocessError, json.JSONDecodeError, ValueError, OSError):
        return None, None


def _format_metres(value: float) -> str:
    s = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return s if s else "0"


def _parse_metres(text: str) -> float | None:
    stripped = text.replace(",", ".").strip()
    if not stripped or stripped in (".", "-", "-.", "+", "+."):
        return None
    try:
        return float(stripped)
    except ValueError:
        return None


def _draw_step_header(canvas: np.ndarray, title: str, lines: list[str]) -> None:
    cv2.putText(
        canvas,
        title,
        (20, 36),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.95,
        (0, 255, 0),
        2,
        cv2.LINE_AA,
    )
    y = 68
    for line in lines:
        cv2.putText(
            canvas,
            line,
            (20, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.58,
            (220, 220, 220),
            1,
            cv2.LINE_AA,
        )
        y += 26


def _draw_camera_axes_overlay(
    canvas: np.ndarray,
    *,
    active_axis: str | None = None,
) -> None:
    """Virtual-camera axes on the preview (X right, Y down, Z depth)."""
    h, w = canvas.shape[:2]
    ox, oy = w - 150, 88
    axis_len = 52
    axes = (
        ("x", (1.0, 0.0), (0, 0, 255), "+x_c rechts"),
        ("y", (0.0, 1.0), (0, 255, 0), "+y_c unten"),
    )
    for name, direction, color, label in axes:
        thickness = 3 if active_axis == name else 2
        tip = (int(ox + direction[0] * axis_len), int(oy + direction[1] * axis_len))
        cv2.line(canvas, (ox, oy), tip, color, thickness, cv2.LINE_AA)
        _draw_arrow_tip(canvas, tip, direction, size=11.0, color=color, thickness=thickness)
        cv2.putText(
            canvas,
            label,
            (tip[0] + 6, tip[1] + 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            color,
            1,
            cv2.LINE_AA,
        )
    cv2.putText(
        canvas,
        "+z_c Tiefe (vom Auge weg)",
        (ox - 8, oy + axis_len + 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (255, 200, 120),
        1,
        cv2.LINE_AA,
    )
    cv2.circle(canvas, (ox, oy), 4, (240, 240, 240), -1, cv2.LINE_AA)


def _draw_translation_axis_legend(
    canvas: np.ndarray,
    offset_x: float,
    offset_y: float,
    offset_z: float,
    active_axis: str,
) -> None:
    """Centered offset readout with opaque panel for readability on live video."""
    h, w = canvas.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    pad_x, pad_y = 22, 18
    line_h = 30

    rows: list[tuple[str, float, int, tuple[int, int, int]]] = [
        ("Kamera-Offset zum Bildschirmzentrum [m]", 0.58, 1, (210, 215, 225)),
        (f"X = {offset_x:+.4f} m   (+ links vom Zentrum)", 0.72, 2, (0, 0, 255)),
        (f"Y = {offset_y:+.4f} m   (+ ueber Zentrum)", 0.72, 2, (0, 255, 0)),
        (f"Z = {offset_z:+.4f} m   (+ vor der Ebene)", 0.72, 2, (120, 200, 255)),
        ("TAB = Achse wechseln  |  Pfeile +/- = Wert", 0.5, 1, (170, 175, 190)),
    ]

    sizes: list[tuple[int, int, int]] = []
    for text, scale, thickness, _ in rows:
        (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)
        sizes.append((tw, th, thickness))

    box_w = max(tw for tw, _, _ in sizes) + 2 * pad_x
    box_h = pad_y * 2 + line_h * len(rows)

    cx = w // 2
    cy = int(h * 0.46)
    x0 = cx - box_w // 2
    y0 = cy - box_h // 2
    x1 = x0 + box_w
    y1 = y0 + box_h

    cv2.rectangle(canvas, (x0, y0), (x1, y1), (18, 20, 28), -1)
    cv2.rectangle(canvas, (x0, y0), (x1, y1), (90, 100, 120), 2)
    cv2.rectangle(canvas, (x0 + 2, y0 + 2), (x1 - 2, y1 - 2), (40, 44, 54), 1)

    y = y0 + pad_y + sizes[0][1]
    for idx, (text, scale, thickness, base_color) in enumerate(rows):
        tw, th, thickness = sizes[idx]
        is_axis_row = idx in (1, 2, 3)
        axis_name = ("x", "y", "z")[idx - 1] if is_axis_row else ""
        active = is_axis_row and axis_name == active_axis

        if active:
            row_y0 = y - th - 6
            row_y1 = y + 8
            cv2.rectangle(
                canvas,
                (x0 + 8, row_y0),
                (x1 - 8, row_y1),
                (55, 75, 55),
                -1,
            )
            cv2.rectangle(
                canvas,
                (x0 + 8, row_y0),
                (x1 - 8, row_y1),
                (120, 255, 120),
                1,
            )
            color = (180, 255, 180)
            thickness = 2
            scale = min(0.78, scale + 0.04)
            display_text = f"{text}  [aktiv]"
        else:
            color = base_color
            display_text = text

        tx = cx - cv2.getTextSize(display_text, font, scale, thickness)[0][0] // 2
        cv2.putText(
            canvas,
            display_text,
            (tx, y),
            font,
            scale,
            color,
            thickness,
            cv2.LINE_AA,
        )
        y += line_h


def _prompt_screen_dimensions(
    *,
    initial_width_m: float,
    initial_height_m: float,
) -> tuple[float, float] | None | object:
    """Step: physical screen width and height in metres."""
    width_m = float(max(0.05, initial_width_m))
    height_m = float(max(0.05, initial_height_m))
    field = "width"
    text_buf = _format_metres(width_m)
    px_w, px_h = display.get_screen_size()

    while True:
        canvas = _create_wizard_canvas((22, 22, 26))
        _draw_step_header(
            canvas,
            "Schritt 1/5 - Bildschirmgroesse",
            [
                f"Monitor-Pixel (Referenz): {px_w} x {px_h}",
                "Physische Breite und Hoehe in Metern eingeben.",
                "TAB = Feld wechseln. Pfeile +/- = 1 cm. B/RUECK = zurueck.",
            ],
        )
        labels = (("Breite [m]", width_m), ("Hoehe [m]", height_m))
        y_field = 200
        for idx, (label, value) in enumerate(labels):
            active = (field == "width" and idx == 0) or (field == "height" and idx == 1)
            cv2.putText(
                canvas,
                label,
                (42, y_field),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (120, 255, 120) if active else (180, 180, 190),
                2 if active else 1,
                cv2.LINE_AA,
            )
            cv2.rectangle(canvas, (40, y_field + 8), (360, y_field + 52), (70, 70, 90), -1)
            cv2.rectangle(
                canvas,
                (40, y_field + 8),
                (360, y_field + 52),
                (160, 200, 255) if active else (110, 110, 130),
                2,
            )
            shown = text_buf + ("|" if active and int(time.monotonic() * 2.0) % 2 == 0 else "")
            if not active:
                shown = _format_metres(value)
            cv2.putText(
                canvas,
                shown,
                (54, y_field + 42),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.82,
                (245, 250, 255),
                2,
                cv2.LINE_AA,
            )
            y_field += 78

        buttons = _draw_nav_buttons(canvas, include_back=True)
        cv2.imshow(WIZARD_WINDOW_TITLE, canvas)

        click = _consume_mouse_click()
        if click is not None:
            action = _nav_action_from_click(click, buttons)
            if action == "back":
                return WIZARD_BACK
            if action == "cancel":
                return None
            if action == "confirm":
                parsed = _parse_metres(text_buf)
                if field == "width" and parsed is not None:
                    width_m = float(max(0.05, parsed))
                elif field == "height" and parsed is not None:
                    height_m = float(max(0.05, parsed))
                if field == "width":
                    field = "height"
                    text_buf = _format_metres(height_m)
                    continue
                return width_m, height_m

        key = cv2.waitKeyEx(30)
        if key < 0:
            continue
        key_ascii = key & 0xFF

        nav = _nav_action_from_key(key, include_back=True)
        if nav == "back":
            return WIZARD_BACK
        if nav == "cancel":
            return None

        if key_ascii == 9:  # Tab
            if field == "width":
                parsed = _parse_metres(text_buf)
                if parsed is not None:
                    width_m = float(max(0.05, parsed))
                field = "height"
                text_buf = _format_metres(height_m)
            else:
                parsed = _parse_metres(text_buf)
                if parsed is not None:
                    height_m = float(max(0.05, parsed))
                field = "width"
                text_buf = _format_metres(width_m)
            continue

        step = _NUMERIC_STEP_SCREEN_M
        if field == "width":
            if key in _UP_ARROW_KEYS or key_ascii in (ord("="), ord("+")):
                width_m = float(max(0.05, width_m + step))
                text_buf = _format_metres(width_m)
                continue
            if key in _DOWN_ARROW_KEYS or key_ascii == ord("-"):
                width_m = float(max(0.05, width_m - step))
                text_buf = _format_metres(width_m)
                continue
        else:
            if key in _UP_ARROW_KEYS or key_ascii in (ord("="), ord("+")):
                height_m = float(max(0.05, height_m + step))
                text_buf = _format_metres(height_m)
                continue
            if key in _DOWN_ARROW_KEYS or key_ascii == ord("-"):
                height_m = float(max(0.05, height_m - step))
                text_buf = _format_metres(height_m)
                continue

        if ord("0") <= key_ascii <= ord("9") or key_ascii in (ord("."), ord(",")):
            ch = "." if key_ascii in (ord("."), ord(",")) else chr(key_ascii)
            if ch == "." and "." in text_buf:
                continue
            text_buf = (text_buf + ch) if ch != "." or text_buf else "0."
            continue
        if key_ascii in (8, 127):
            text_buf = text_buf[:-1]
            continue

        if key in (13, 10) or key_ascii in (13, 10, 32):
            parsed = _parse_metres(text_buf)
            if field == "width":
                if parsed is not None:
                    width_m = float(max(0.05, parsed))
                field = "height"
                text_buf = _format_metres(height_m)
                continue
            if parsed is not None:
                height_m = float(max(0.05, parsed))
            return width_m, height_m


def _collect_pupil_distance_samples(
    cap: cv2.VideoCapture,
    landmarker,
    timestamp_state: dict[str, int],
) -> float | None | object:
    """Median MediaPipe iris IPD (normalised 0..1) over a short live capture."""
    samples: list[float] = []
    start = time.time()
    while (time.time() - start) < _IPD_SAMPLE_SECONDS:
        try:
            frame = camera.read_frame(cap)
        except OSError:
            _draw_status_screen(
                WIZARD_WINDOW_TITLE,
                ["Warte auf Kamerabild...", "Q = abbrechen. B/RUECK = zurueck."],
            )
            key = cv2.waitKeyEx(60)
            action = _nav_action_from_key(key, include_back=True)
            if action == "cancel":
                return None
            if action == "back":
                return WIZARD_BACK
            continue

        image = camera.parse_frame(frame)
        timestamp_ms = _next_timestamp_ms(timestamp_state)
        _pos, pupil_distance = tracking.track_eyes(image, landmarker, timestamp_ms)

        display_frame = _letterbox_to_wizard_canvas(frame)
        elapsed = time.time() - start
        _draw_step_header(
            display_frame,
            "Schritt 2/5 - MediaPipe Pupillenabstand",
            [
                "Gesicht ruhig in die Kamera. Keine neutrale Pose noetig.",
                f"Samples: {len(samples)}  |  Rest: {max(0.0, _IPD_SAMPLE_SECONDS - elapsed):.1f} s",
                "B/RUECK oder Zurueck-Button = vorheriger Schritt.",
            ],
        )
        if pupil_distance is not None and pupil_distance > 1e-9:
            samples.append(float(pupil_distance))
            cv2.putText(
                display_frame,
                f"IPD_norm live: {pupil_distance:.5f}   median: {float(np.median(samples)):.5f}",
                (20, 130),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (120, 255, 120),
                2,
                cv2.LINE_AA,
            )
        else:
            cv2.putText(
                display_frame,
                "Kein Gesicht - bitte ins Bild schauen.",
                (20, 130),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (80, 80, 255),
                2,
                cv2.LINE_AA,
            )
        buttons = _draw_nav_buttons(display_frame, include_back=True)
        cv2.imshow(WIZARD_WINDOW_TITLE, display_frame)

        click = _consume_mouse_click()
        if click is not None:
            action = _nav_action_from_click(click, buttons)
            if action == "back":
                return WIZARD_BACK
            if action == "cancel":
                return None
            if action == "confirm" and len(samples) >= max(4, _MIN_IPD_SAMPLES // 2):
                break

        key = cv2.waitKeyEx(1)
        if key >= 0:
            action = _nav_action_from_key(key, include_back=True)
            if action == "back":
                return WIZARD_BACK
            if action == "cancel":
                return None
            if action == "confirm" and len(samples) >= max(4, _MIN_IPD_SAMPLES // 2):
                break

        if len(samples) >= _MIN_IPD_SAMPLES and elapsed >= 1.5:
            break

    if len(samples) < max(4, _MIN_IPD_SAMPLES // 2):
        return None
    return float(np.median(np.array(samples, dtype=np.float64)))


def _prompt_webcam_translation(
    cap: cv2.VideoCapture,
    *,
    initial_offset_x_m: float,
    initial_offset_y_m: float,
    initial_offset_z_m: float,
) -> tuple[float, float, float] | None | object:
    """Interactive WEBCAM_OFFSET_X/Y/Z with axis legend on live preview."""
    offset_x = float(initial_offset_x_m)
    offset_y = float(initial_offset_y_m)
    offset_z = float(initial_offset_z_m)
    active_axis = "x"
    step = _NUMERIC_STEP_OFFSET_M

    while True:
        try:
            frame = camera.read_frame(cap)
        except OSError:
            _draw_status_screen(WIZARD_WINDOW_TITLE, ["Kamerafehler.", "Q = abbrechen. B/RUECK = zurueck."])
            key = cv2.waitKeyEx(60)
            action = _nav_action_from_key(key, include_back=True)
            if action == "cancel":
                return None
            if action == "back":
                return WIZARD_BACK
            continue

        display_frame = _letterbox_to_wizard_canvas(frame)
        _draw_step_header(
            display_frame,
            "Schritt 3/5 - Kamera-Offset",
            [
                "Offset der Webcam zum Bildschirmzentrum (Meter).",
                "Achsen: siehe Overlay rechts (Kamerakoordinaten). B/RUECK = zurueck.",
            ],
        )
        _draw_camera_axes_overlay(display_frame, active_axis=active_axis)
        _draw_translation_axis_legend(display_frame, offset_x, offset_y, offset_z, active_axis)

        buttons = _draw_nav_buttons(display_frame, include_back=True)
        cv2.imshow(WIZARD_WINDOW_TITLE, display_frame)

        click = _consume_mouse_click()
        if click is not None:
            action = _nav_action_from_click(click, buttons)
            if action == "back":
                return WIZARD_BACK
            if action == "cancel":
                return None
            if action == "confirm":
                return offset_x, offset_y, offset_z

        key = cv2.waitKeyEx(30)
        if key < 0:
            continue
        key_ascii = key & 0xFF

        nav = _nav_action_from_key(key, include_back=True)
        if nav == "back":
            return WIZARD_BACK
        if nav == "cancel":
            return None
        if nav == "confirm":
            return offset_x, offset_y, offset_z
        if key_ascii == 9:
            active_axis = {"x": "y", "y": "z", "z": "x"}[active_axis]
            continue

        delta = 0.0
        if key in _UP_ARROW_KEYS or key_ascii in (ord("="), ord("+")):
            delta = step
        elif key in _DOWN_ARROW_KEYS or key_ascii == ord("-"):
            delta = -step
        elif key in _RIGHT_ARROW_KEYS:
            delta = step
        elif key in _LEFT_ARROW_KEYS:
            delta = -step
        if delta == 0.0:
            continue
        if active_axis == "x":
            offset_x += delta
        elif active_axis == "y":
            offset_y += delta
        else:
            offset_z += delta


def _prompt_scalar_metres(
    *,
    title: str,
    subtitle_lines: list[str],
    label: str,
    initial_m: float,
    min_m: float,
    step_m: float,
    step_index: str,
) -> float | None | object:
    value_m = float(np.clip(initial_m, min_m, 1e6))
    text_buf = _format_metres(value_m)

    while True:
        canvas = _create_wizard_canvas((22, 22, 26))
        _draw_step_header(canvas, f"{step_index} - {title}", subtitle_lines)
        cv2.putText(
            canvas,
            label,
            (42, 200),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            (120, 255, 120),
            2,
            cv2.LINE_AA,
        )
        cv2.rectangle(canvas, (40, 214), (360, 258), (70, 70, 90), -1)
        cv2.rectangle(canvas, (40, 214), (360, 258), (160, 200, 255), 2)
        shown = text_buf + ("|" if int(time.monotonic() * 2.0) % 2 == 0 else "")
        cv2.putText(
            canvas,
            shown,
            (54, 248),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.82,
            (245, 250, 255),
            2,
            cv2.LINE_AA,
        )
        buttons = _draw_nav_buttons(canvas, include_back=True)
        cv2.imshow(WIZARD_WINDOW_TITLE, canvas)

        click = _consume_mouse_click()
        if click is not None:
            action = _nav_action_from_click(click, buttons)
            if action == "back":
                return WIZARD_BACK
            if action == "cancel":
                return None
            if action == "confirm":
                parsed = _parse_metres(text_buf)
                return float(max(min_m, parsed if parsed is not None else value_m))

        key = cv2.waitKeyEx(30)
        if key < 0:
            continue
        key_ascii = key & 0xFF
        nav = _nav_action_from_key(key, include_back=True)
        if nav == "back":
            return WIZARD_BACK
        if nav == "cancel":
            return None
        if nav == "confirm":
            parsed = _parse_metres(text_buf)
            if parsed is not None:
                value_m = float(max(min_m, parsed))
            return value_m
        if key in _UP_ARROW_KEYS or key_ascii in (ord("="), ord("+")):
            value_m = float(max(min_m, value_m + step_m))
            text_buf = _format_metres(value_m)
            continue
        if key in _DOWN_ARROW_KEYS or key_ascii == ord("-"):
            value_m = float(max(min_m, value_m - step_m))
            text_buf = _format_metres(value_m)
            continue
        if ord("0") <= key_ascii <= ord("9") or key_ascii in (ord("."), ord(",")):
            ch = "." if key_ascii in (ord("."), ord(",")) else chr(key_ascii)
            if ch == "." and "." in text_buf:
                continue
            text_buf = (text_buf + ch) if ch != "." or text_buf else "0."
            continue
        if key_ascii in (8, 127):
            text_buf = text_buf[:-1]
            continue


def _prompt_vfov_degrees(*, initial_vfov: float) -> float | None | object:
    value = float(np.clip(initial_vfov, 5.0, 89.0))
    text_buf = f"{value:.2f}".rstrip("0").rstrip(".")

    while True:
        canvas = _create_wizard_canvas((22, 22, 26))
        _draw_step_header(
            canvas,
            "Schritt 5/5 - Vertikaler Bildwinkel",
            [
                "RENDER_CAMERA_VFOV in Grad (vertikal).",
                "Pfeile +/- = 0.5 Grad. B/RUECK = zurueck.",
            ],
        )
        cv2.putText(
            canvas,
            "VFOV [Grad]",
            (42, 200),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            (120, 255, 120),
            2,
            cv2.LINE_AA,
        )
        cv2.rectangle(canvas, (40, 214), (360, 258), (70, 70, 90), -1)
        cv2.rectangle(canvas, (40, 214), (360, 258), (160, 200, 255), 2)
        shown = text_buf + ("|" if int(time.monotonic() * 2.0) % 2 == 0 else "")
        cv2.putText(
            canvas,
            shown,
            (54, 248),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.82,
            (245, 250, 255),
            2,
            cv2.LINE_AA,
        )
        buttons = _draw_nav_buttons(canvas, include_back=True)
        cv2.imshow(WIZARD_WINDOW_TITLE, canvas)

        click = _consume_mouse_click()
        if click is not None:
            action = _nav_action_from_click(click, buttons)
            if action == "back":
                return WIZARD_BACK
            if action == "cancel":
                return None
            if action == "confirm":
                try:
                    return float(np.clip(float(text_buf.replace(",", ".")), 5.0, 89.0))
                except ValueError:
                    return value

        key = cv2.waitKeyEx(30)
        if key < 0:
            continue
        key_ascii = key & 0xFF
        nav = _nav_action_from_key(key, include_back=True)
        if nav == "back":
            return WIZARD_BACK
        if nav == "cancel":
            return None
        if nav == "confirm":
            try:
                return float(np.clip(float(text_buf.replace(",", ".")), 5.0, 89.0))
            except ValueError:
                return value
        if key in _UP_ARROW_KEYS or key_ascii in (ord("="), ord("+")):
            value = float(np.clip(value + _NUMERIC_STEP_VFOV_DEG, 5.0, 89.0))
            text_buf = f"{value:.2f}".rstrip("0").rstrip(".")
            continue
        if key in _DOWN_ARROW_KEYS or key_ascii == ord("-"):
            value = float(np.clip(value - _NUMERIC_STEP_VFOV_DEG, 5.0, 89.0))
            text_buf = f"{value:.2f}".rstrip("0").rstrip(".")
            continue
        if ord("0") <= key_ascii <= ord("9") or key_ascii in (ord("."), ord(",")):
            ch = "." if key_ascii in (ord("."), ord(",")) else chr(key_ascii)
            if ch == "." and "." in text_buf:
                continue
            text_buf = (text_buf + ch) if ch != "." or text_buf else "0."
            continue
        if key_ascii in (8, 127):
            text_buf = text_buf[:-1]
            continue


def _show_completion_screen(path: Path, summary_lines: list[str]) -> None:
    """Show summary and wait for close action."""
    buttons = _make_bottom_buttons()
    while True:
        canvas = _create_wizard_canvas((20, 28, 20))
        cv2.putText(
            canvas,
            "Kalibrierung abgeschlossen",
            (36, 72),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.05,
            (120, 255, 120),
            2,
            cv2.LINE_AA,
        )
        lines = [f"Datei: {path}", *summary_lines, "", "EINGABE/LEERTASTE oder Schliessen-Button."]
        y = 132
        for line in lines:
            cv2.putText(
                canvas,
                line,
                (44, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.58,
                (225, 225, 225),
                1,
                cv2.LINE_AA,
            )
            y += 30
        _draw_button(canvas, buttons["confirm"], "Schliessen", active=True)
        cv2.imshow(WIZARD_WINDOW_TITLE, canvas)

        click = _consume_mouse_click()
        if click is not None and _point_in_rect(click, buttons["confirm"]):
            return

        key = cv2.waitKeyEx(30)
        if key < 0:
            continue
        key_ascii = key & 0xFF
        if key in (13, 10) or key_ascii in (13, 10, 32):
            return
        if key in (27,) or key_ascii in (ord("q"), ord("Q")):
            return


def run_calibration_wizard(
    calibration_path: Path | None = None,
) -> dict[str, object] | None:
    """
    Camera selection, screen size, MediaPipe IPD, webcam offset, focal length, VFOV → calibration.json.
    """
    path = calibration_path or cfg.CALIBRATION_PATH
    cal.load(path)
    rt = cal.runtime
    window_flags = cv2.WINDOW_NORMAL | getattr(cv2, "WINDOW_KEEPRATIO", 0)
    cv2.namedWindow(WIZARD_WINDOW_TITLE, window_flags)
    cv2.setMouseCallback(WIZARD_WINDOW_TITLE, _on_wizard_mouse)
    _configure_wizard_window()
    _focus_wizard_window()
    _clear_mouse_clicks()

    phase = "camera"
    calib_step = 0
    skip_countdown = False
    cap: cv2.VideoCapture | None = None
    selected_camera: CameraInfo | None = None
    landmarker = None
    timestamp_state = {"last_timestamp_ms": -1}

    w_guess, h_guess = _try_get_monitor_size_m()
    screen_width_m = float(w_guess if w_guess is not None else rt.screen_width_m)
    screen_height_m = float(h_guess if h_guess is not None else rt.screen_height_m)
    pupil_distance_norm: float | None = rt.mediapipe_pupil_distance_norm
    offset_x_m = float(rt.webcam_offset_x_m)
    offset_y_m = float(rt.webcam_offset_y_m)
    offset_z_m = float(rt.webcam_offset_z_m)
    focal_length_m = float(rt.focal_length_m)
    render_vfov = float(rt.render_camera_vfov_deg)
    z_reference_depth_m = float(rt.z_reference_depth_m)
    render_min_eye_distance_m = float(rt.render_min_eye_distance) / float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)
    render_max_eye_distance_m = float(rt.render_max_eye_distance) / float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)
    try:
        while True:
            if phase == "camera":
                _draw_status_screen(
                    WIZARD_WINDOW_TITLE,
                    ["Laden...", "Kameraauswahl wird vorbereitet."],
                )
                cv2.waitKey(1)
                if cap is not None:
                    camera.release_camera(cap)
                    cap = None
                cap, selected_camera = _select_camera_with_prompt()
                phase = "preview"
                skip_countdown = True
                continue

            if phase == "preview":
                preview = _show_live_preview(cap, include_back=True)
                if preview is WIZARD_BACK:
                    phase = "camera"
                    continue
                if preview is not True:
                    logger.info("Calibration cancelled during camera preview.")
                    return None
                if landmarker is None:
                    _draw_status_screen(
                        WIZARD_WINDOW_TITLE,
                        ["Laden...", "Gesichtstracking-Modell wird initialisiert."],
                    )
                    cv2.waitKey(1)
                    landmarker = tracking.initialize_landmarker()
                phase = "calib"
                calib_step = 0
                skip_countdown = False
                continue

            if phase != "calib":
                continue

            if calib_step == 0:
                if not skip_countdown:
                    countdown = _show_countdown_notice(
                        "Schritt 1/5 - Bildschirm",
                        ["Physische Breite und Hoehe des Monitors in Metern bestaetigen."],
                    )
                    if countdown is WIZARD_BACK:
                        phase = "preview"
                        skip_countdown = True
                        continue
                    if countdown is not True:
                        return None
                screen_dims = _prompt_screen_dimensions(
                    initial_width_m=screen_width_m,
                    initial_height_m=screen_height_m,
                )
                if screen_dims is WIZARD_BACK:
                    phase = "preview"
                    skip_countdown = True
                    continue
                if screen_dims is None:
                    return None
                screen_width_m, screen_height_m = screen_dims
                calib_step = 1
                skip_countdown = False
                continue

            if calib_step == 1:
                if not skip_countdown:
                    countdown = _show_countdown_notice(
                        "Schritt 2/5 - Pupillenabstand",
                        ["Gesicht zur Kamera. MediaPipe misst die Iris-IPD (normalisiert)."],
                    )
                    if countdown is WIZARD_BACK:
                        calib_step = 0
                        skip_countdown = True
                        continue
                    if countdown is not True:
                        return None
                ipd_result = _collect_pupil_distance_samples(cap, landmarker, timestamp_state)
                if ipd_result is WIZARD_BACK:
                    calib_step = 0
                    skip_countdown = True
                    continue
                if ipd_result is None:
                    raise RuntimeError(
                        "Zu wenige MediaPipe-Pupillenabstand-Samples. Gesicht sichtbar halten.",
                    )
                pupil_distance_norm = float(ipd_result)
                calib_step = 2
                skip_countdown = False
                continue

            if calib_step == 2:
                if not skip_countdown:
                    countdown = _show_countdown_notice(
                        "Schritt 3/5 - Kamera-Offset",
                        ["Webcam-Position relativ zum Bildschirmzentrum einstellen."],
                    )
                    if countdown is WIZARD_BACK:
                        calib_step = 1
                        skip_countdown = True
                        continue
                    if countdown is not True:
                        return None
                offsets = _prompt_webcam_translation(
                    cap,
                    initial_offset_x_m=offset_x_m,
                    initial_offset_y_m=offset_y_m,
                    initial_offset_z_m=offset_z_m,
                )
                if offsets is WIZARD_BACK:
                    calib_step = 1
                    skip_countdown = True
                    continue
                if offsets is None:
                    return None
                offset_x_m, offset_y_m, offset_z_m = offsets
                calib_step = 3
                skip_countdown = False
                continue

            if calib_step == 3:
                focal_result = _prompt_scalar_metres(
                    title="Brennweite",
                    subtitle_lines=[
                        "Physikalische Brennweite der Webcam in Metern.",
                        f"Vorgabe (config): {cfg.FOCAL_LENGTH_M:.5f} m",
                        "B/RUECK = zurueck.",
                    ],
                    label="f [m]",
                    initial_m=focal_length_m,
                    min_m=1e-5,
                    step_m=_NUMERIC_STEP_FOCAL_M,
                    step_index="Schritt 4/5",
                )
                if focal_result is WIZARD_BACK:
                    calib_step = 2
                    skip_countdown = True
                    continue
                if focal_result is None:
                    return None
                focal_length_m = float(focal_result)
                calib_step = 4
                continue

            if calib_step == 4:
                vfov_result = _prompt_vfov_degrees(initial_vfov=render_vfov)
                if vfov_result is WIZARD_BACK:
                    calib_step = 3
                    continue
                if vfov_result is None:
                    return None
                render_vfov = float(vfov_result)
                break

        m2s = float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)
        payload = cal.build_calibration_payload(
            screen_width_m=screen_width_m,
            screen_height_m=screen_height_m,
            mediapipe_pupil_distance_norm=float(pupil_distance_norm),
            webcam_offset_x_m=offset_x_m,
            webcam_offset_y_m=offset_y_m,
            webcam_offset_z_m=offset_z_m,
            focal_length_m=focal_length_m,
            render_camera_vfov_deg=render_vfov,
            z_reference_depth_m=z_reference_depth_m,
            render_min_eye_distance_m=render_min_eye_distance_m,
            render_max_eye_distance_m=render_max_eye_distance_m,
            metres_to_scene=m2s,
            preferred_camera_index=(
                int(selected_camera.index) if selected_camera is not None else cfg.FORCE_CAMERA_INDEX
            ),
            preferred_camera_backend=(
                int(selected_camera.backend)
                if selected_camera is not None
                else cfg.FORCE_CAMERA_BACKEND
            ),
            created_at_unix_s=float(time.time()),
        )

        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        cal.load(path)
        cfg.reload_calibration()

        summary = [
            f"Bildschirm: {screen_width_m:.3f} x {screen_height_m:.3f} m",
            f"MediaPipe IPD_norm: {pupil_distance_norm:.5f}",
            f"Kamera-Offset [m]: x={offset_x_m:+.4f} y={offset_y_m:+.4f} z={offset_z_m:+.4f}",
            f"Brennweite: {focal_length_m:.5f} m",
            f"VFOV: {render_vfov:.2f} Grad",
        ]
        _show_completion_screen(path=path, summary_lines=summary)
        return payload
    finally:
        if cap is not None:
            camera.release_camera(cap)
        cv2.destroyWindow(WIZARD_WINDOW_TITLE)

