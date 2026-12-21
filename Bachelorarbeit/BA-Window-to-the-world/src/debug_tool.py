"""
OpenCV debug dashboard for the head-coupled window demo.

Vertical layout (top → bottom):

1. **Webcam frame banner** — pinhole axes ``+x_c`` (right), ``+y_c`` (down), ``+z_c`` (out of image).
2. **Live strip** — calibration readout, tracking numbers, letterboxed camera preview with overlay.
3. **Charts** — lateral X/Y trajectory, frame-to-frame jitter, MediaPipe relative Z history.
4. **Schematic** — camera image plane vs Panda3D world axes (when pose data is available).
5. **Control bar** — keyboard shortcuts (mirrors README).

Coordinate frames used in labels:

- **Camera** ``(x_c, y_c)``: normalized MediaPipe UV in ``[0, 1]``; optical centre = image midpoint.
- **Pinhole world [m]**: from :func:`coords_transformation.compute_screen_to_world_coords` (OpenCV: +X links, +Y unten, +Z aus Screen).
- **Panda3D head offset** (scene units): :func:`coords_transformation.real_world_metres_to_panda_eye_scene`
  on display-centred ``Welt [m]`` (same frame as UDP): ``(-x, z, -y)``; passed 1:1 to
  :meth:`panda3D_renderer.Renderer.update_view_from_eye_offset`.

Public API (called from :mod:`main`): :func:`build_debug_dashboard`, :func:`build_startup_dashboard`.
"""

from __future__ import annotations

import ctypes
import math
import sys
from collections import deque

import cv2
import numpy as np

import config as cfg
import display

# --- Dashboard layout tuning (see module docstring) ---
TRAJECTORY_CLEAR_INTERVAL_S = 3.5
TRAJECTORY_MAX_POINTS = 240
Z_HISTORY_MAX_POINTS = 240
JITTER_HISTORY_MAX_POINTS = 240
LIVE_PANEL_HEIGHT_RATIO = 0.52
# Share of monitor width for the OpenCV debug column (side-by-side with Panda3D).
DEBUG_WINDOW_WIDTH_RATIO = 0.44
# Inset when tiling debug + Panda inside the monitor work area (taskbar-safe).
DEBUG_LAYOUT_MARGIN_PX = 8
# OpenCV ``WINDOW_NORMAL``: approximate extra vertical chrome so the window bottom stays on-screen.
OPENCV_WINDOW_CHROME_H = 44
# Minimal height reserved for trajectory + Z row (compact, live image gets the rest).
DEBUG_BOTTOM_ROW_MIN_H = 124
# Fallback schematic height when building without a known window size (see target_hw path).
SCHEMATIC_PANEL_HEIGHT = 168
# Upper cap: live preview height as a fraction of the camera strip (below Tracking-Debug header).
LIVE_IMAGE_MAX_STRIP_FRAC = 0.46
# Fixed strip at the very top: real webcam coordinate frame (+x_c, +y_c, +z_c).
REAL_CAMERA_COORD_BANNER_H = 78

# Layout/font tuning was written for ~920 px min(window w, h); laptops are often smaller / HiDPI.
_DEBUG_UI_REF_MIN_DIM = 920.0
_DEBUG_UI_FONT_MULT = 1.0


def _windows_display_scale() -> float:
    """Windows display scale (1.0 = 96 DPI); boosts glyphs when OS scaling is > 100%."""
    if sys.platform != "win32":
        return 1.0
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        return max(1.0, min(1.55, dpi / 96.0))
    except Exception:
        return 1.0


def _compute_debug_ui_font_mult(target_hw: tuple[int, int] | None) -> float:
    dim_mult = 1.0
    if target_hw is not None:
        w, h = max(1, int(target_hw[0])), max(1, int(target_hw[1]))
        min_dim = float(min(w, h))
        dim_mult = max(1.0, min(1.75, _DEBUG_UI_REF_MIN_DIM / max(380.0, min_dim)))
    return max(1.0, min(2.25, dim_mult * _windows_display_scale()))


def _set_debug_ui_font_mult(target_hw: tuple[int, int] | None) -> None:
    global _DEBUG_UI_FONT_MULT
    _DEBUG_UI_FONT_MULT = _compute_debug_ui_font_mult(target_hw)


def _fs(scale: float) -> float:
    """Scale OpenCV ``font_scale`` for the current debug window / display."""
    return float(scale) * _DEBUG_UI_FONT_MULT


def _ft(thickness: int) -> int:
    return max(1, int(round(thickness * min(2.0, _DEBUG_UI_FONT_MULT))))


def _coord_banner_height() -> int:
    return int(round(REAL_CAMERA_COORD_BANNER_H * min(1.35, _DEBUG_UI_FONT_MULT)))


def _ensure_bgr(image: np.ndarray) -> np.ndarray:
    """Return a 3-channel BGR image for consistent dashboard composition."""
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.ndim == 3 and image.shape[2] == 1:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    return image


def _draw_arrow_tip(
    frame: np.ndarray,
    tip: tuple[int, int],
    direction: tuple[float, float],
    size: float = 10.0,
    color: tuple[int, int, int] = (200, 200, 200),
    thickness: int = 1,
) -> None:
    """Draw a small arrow head at ``tip`` pointing along ``direction`` (unit vector)."""
    dx, dy = direction
    length = max(1e-6, (dx * dx + dy * dy) ** 0.5)
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    t1 = (int(tip[0] - ux * size + px * (size * 0.55)), int(tip[1] - uy * size + py * (size * 0.55)))
    t2 = (int(tip[0] - ux * size - px * (size * 0.55)), int(tip[1] - uy * size - py * (size * 0.55)))
    cv2.line(frame, tip, t1, color, thickness, cv2.LINE_AA)
    cv2.line(frame, tip, t2, color, thickness, cv2.LINE_AA)


def _put_text(
    img: np.ndarray,
    text: str,
    org: tuple[int, int],
    font_face: int,
    font_scale: float,
    color: tuple[int, int, int],
    thickness: int,
    line_type: int = cv2.LINE_AA,
) -> None:
    cv2.putText(
        img,
        text,
        org,
        font_face,
        _fs(font_scale),
        color,
        _ft(thickness),
        line_type,
    )


def _put_text_clipped_line(
    img: np.ndarray,
    text: str,
    org: tuple[int, int],
    font_face: int,
    font_scale: float,
    color: tuple[int, int, int],
    thickness: int,
    max_right_x: int,
) -> None:
    """Draw one line; truncate with ``...`` if it would extend past ``max_right_x``."""
    x0, y0 = int(org[0]), int(org[1])
    max_w = max(24, int(max_right_x) - x0)
    fs = _fs(font_scale)
    ft = _ft(thickness)
    (tw, _), _ = cv2.getTextSize(text, font_face, fs, ft)
    if tw <= max_w:
        cv2.putText(img, text, (x0, y0), font_face, fs, color, ft, cv2.LINE_AA)
        return
    ell = "..."
    t = text
    while len(t) > 0:
        line = t + ell
        (tw2, _), _ = cv2.getTextSize(line, font_face, fs, ft)
        if tw2 <= max_w:
            cv2.putText(img, line, (x0, y0), font_face, fs, color, ft, cv2.LINE_AA)
            return
        t = t[:-1]
    cv2.putText(img, ell, (x0, y0), font_face, fs, color, ft, cv2.LINE_AA)


# -----------------------------------------------------------------------------
# Debug UI: OpenCV dashboard (live camera, trajectory, Z history, control bar)
# -----------------------------------------------------------------------------


def _preview_letterbox_layout(
    src_fh: int,
    src_fw: int,
    panel_h: int,
    panel_w: int,
) -> tuple[float, int, int, int, int]:
    """Match :func:`display.resizing_without_distortion`: uniform scale and top-left offset of the image patch."""
    scale = min(panel_w / max(src_fw, 1), panel_h / max(src_fh, 1))
    new_w = int(src_fw * scale)
    new_h = int(src_fh * scale)
    x_off = (panel_w - new_w) // 2
    y_off = (panel_h - new_h) // 2
    return scale, x_off, y_off, new_w, new_h


def _panel_xy_from_norm_uv(
    pos_xy01: tuple[float, float],
    src_fh: int,
    src_fw: int,
    panel_h: int,
    panel_w: int,
) -> tuple[int, int]:
    """Map normalized tracker x,y to pixel coordinates inside the letterboxed preview panel."""
    scale, x_off, y_off, _nw, _nh = _preview_letterbox_layout(src_fh, src_fw, panel_h, panel_w)
    u = float(pos_xy01[0]) * float(src_fw)
    v = float(pos_xy01[1]) * float(src_fh)
    px = int(np.clip(int(x_off + u * scale), 0, panel_w - 1))
    py = int(np.clip(int(y_off + v * scale), 0, panel_h - 1))
    return px, py


def _optical_center_in_panel(
    src_fh: int,
    src_fw: int,
    panel_h: int,
    panel_w: int,
) -> tuple[int, int]:
    """Pixel in the preview where the principal point (image centre) lands after letterboxing."""
    _sc, x_off, y_off, new_w, new_h = _preview_letterbox_layout(src_fh, src_fw, panel_h, panel_w)
    cx = x_off + new_w // 2
    cy = y_off + new_h // 2
    return cx, cy


def _draw_screen_panel_axes_inset_readout(
    band: np.ndarray,
    *,
    thickness: int = 1,
) -> None:
    """Mini-Achsen OpenCV-Welt [m] im Leseband (+X links, +Y unten)."""
    _bh, bw = band.shape[:2]
    axis_len = 34 if bw < 420 else 42
    block = axis_len + 58
    ox = max(axis_len + 12, bw - block)
    oy = 12
    x_left = (max(8, ox - axis_len), oy)
    cv2.line(band, (ox, oy), x_left, (210, 210, 255), thickness, cv2.LINE_AA)
    _draw_arrow_tip(band, x_left, (-1.0, 0.0), size=10.0, color=(210, 210, 255), thickness=thickness)
    y_down = (ox, min(_bh - 8, oy + axis_len))
    cv2.line(band, (ox, oy), y_down, (180, 255, 190), thickness, cv2.LINE_AA)
    _draw_arrow_tip(band, y_down, (0.0, 1.0), size=10.0, color=(180, 255, 190), thickness=thickness)
    _put_text_clipped_line(
        band,
        "+X +Y Welt",
        (max(6, ox - 4), oy + axis_len + 14),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.35,
        (195, 200, 215),
        1,
        ox - 2,
    )
    _put_text_clipped_line(
        band,
        "(0,0) oben links",
        (max(6, ox - 92), oy - 4),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.32,
        (140, 145, 160),
        1,
        max(ox - 2, 40),
    )


def _draw_tracking_debug_image_only(
    frame: np.ndarray,
    pos,
    *,
    src_frame_hw: tuple[int, int],
    show_coordinate_system: bool = False,
) -> None:
    """Nur Geometrie auf dem Letterbox-Bild: Achsen, Fadenkreuz, Tracking-Marker — kein Text."""
    panel_h, panel_w = frame.shape[:2]
    src_fh, src_fw = int(src_frame_hw[0]), int(src_frame_hw[1])
    cx, cy = _optical_center_in_panel(src_fh, src_fw, panel_h, panel_w)
    margin = 10
    y_max = panel_h - margin

    if show_coordinate_system:
        axis_len = min(
            max(46, int(min(panel_w, panel_h) * 0.30)),
            max(26, cy - margin),
            max(26, y_max - cy - margin),
        )
        x_end = (min(cx + axis_len, panel_w - margin), cy)
        cv2.line(frame, (cx, cy), x_end, (0, 0, 255), 3, cv2.LINE_AA)
        _draw_arrow_tip(frame, x_end, (1.0, 0.0), size=14.0, color=(0, 0, 255), thickness=2)
        y_end = (cx, min(cy + axis_len, y_max))
        cv2.line(frame, (cx, cy), y_end, (0, 255, 0), 3, cv2.LINE_AA)
        _draw_arrow_tip(frame, y_end, (0.0, 1.0), size=14.0, color=(0, 255, 0), thickness=2)
        cv2.circle(frame, (cx, cy), 5, (240, 240, 240), -1, cv2.LINE_AA)
    else:
        cv2.line(frame, (cx, 0), (cx, panel_h), (70, 70, 70), 1)
        cv2.line(frame, (0, cy), (panel_w, cy), (70, 70, 70), 1)

    if pos is None:
        return

    px, py = _panel_xy_from_norm_uv((float(pos[0]), float(pos[1])), src_fh, src_fw, panel_h, panel_w)
    cv2.circle(frame, (px, py), 7, (0, 255, 0), -1, cv2.LINE_AA)
    cv2.circle(frame, (px, py), 24, (0, 255, 0), 1, cv2.LINE_AA)
    cv2.line(frame, (px - 14, py), (px + 14, py), (0, 255, 0), 1)
    cv2.line(frame, (px, py - 14), (px, py + 14), (0, 255, 0), 1)


def _draw_camera_readout_band(
    band: np.ndarray,
    pos,
    _lateral_pose,
    *,
    src_frame_hw: tuple[int, int],
    image_strip_hw: tuple[int, int],
    real_world_m: tuple[float, float, float] | None = None,
    show_coordinate_system: bool = False,
) -> None:
    """Eigenes Feld unter dem Livebild: alle Zahlen und Legenden, Bildschirm-Mini-Achsen rechts."""
    _band_h, bw = band.shape[:2]
    band[:] = (22, 22, 26)
    cv2.line(band, (0, 0), (bw - 1, 0), (80, 80, 92), 1)

    compact = _band_h < 104
    step = 18 if compact else 20
    text_max = max(48, bw - (158 if show_coordinate_system else 12))

    if show_coordinate_system:
        _put_text_clipped_line(
            band,
            "Kamera: Rot=+x_c  Gruen=+y_c  |  +z_c = opt. Achse (Tiefe)",
            (8, 18),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.37,
            (210, 205, 195),
            1,
            text_max,
        )
        _put_text_clipped_line(
            band,
            "Achsenkreuz = Hauptpunkt (Bildmitte)",
            (8, 36),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.35,
            (180, 180, 190),
            1,
            text_max,
        )

    if pos is None:
        _put_text_clipped_line(
            band,
            "Kein Gesicht — Zahlen folgen mit Tracking",
            (8, 62),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            (120, 120, 130),
            1,
            text_max,
        )
        if show_coordinate_system:
            _draw_screen_panel_axes_inset_readout(band, thickness=2)
        return

    src_fh, src_fw = int(src_frame_hw[0]), int(src_frame_hw[1])
    im_h, im_w = int(image_strip_hw[0]), int(image_strip_hw[1])
    px, py = _panel_xy_from_norm_uv((float(pos[0]), float(pos[1])), src_fh, src_fw, im_h, im_w)
    u_px = float(pos[0]) * float(src_fw)
    v_px = float(pos[1]) * float(src_fh)
    du = u_px - 0.5 * float(src_fw)
    dv = v_px - 0.5 * float(src_fh)

    y0 = (48 if compact else 54) if show_coordinate_system else (22 if compact else 26)
    line = 0
    if real_world_m is not None:
        real_world_x, real_world_y, real_world_z = real_world_m
        _put_text_clipped_line(
            band,
            f"Welt [m] (+X links): x={real_world_x:+.4f} y={real_world_y:+.4f} z={real_world_z:+.4f}",
            (8, y0 + line * step),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.38,
            (170, 245, 255),
            1,
            text_max,
        )
        line += 1
    _put_text_clipped_line(
        band,
        f"Bild u,v={u_px:.0f},{v_px:.0f}px   du,dv={du:+.0f},{dv:+.0f}",
        (8, y0 + line * step),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.38,
        (200, 255, 255),
        1,
        text_max,
    )
    line += 1
    _put_text_clipped_line(
        band,
        f"Panel x,y={px},{py} (Vorschau {im_w}x{im_h})",
        (8, y0 + line * step),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.38,
        (220, 210, 255),
        1,
        text_max,
    )

    if show_coordinate_system:
        _draw_screen_panel_axes_inset_readout(band, thickness=2)


def _draw_axis_out_of_screen(
    panel: np.ndarray,
    center: tuple[int, int],
    *,
    radius: int,
    color: tuple[int, int, int] = (255, 200, 120),
    thickness: int = 2,
) -> None:
    """Circle + centre dot: +Z axis arrow pointing out of the 2D plane (toward the viewer)."""
    cx, cy = int(center[0]), int(center[1])
    cv2.circle(panel, (cx, cy), int(radius), color, thickness, cv2.LINE_AA)
    cv2.circle(panel, (cx, cy), max(3, int(radius) // 3), color, -1, cv2.LINE_AA)


def _draw_real_camera_coordinate_banner(panel: np.ndarray) -> None:
    """
    Top-of-dashboard strip: orientation of the real webcam / pinhole camera frame.

    Axes: +x_c right, +y_c down (image), +z_c optical axis (depth into the scene).
    """
    h, w = panel.shape[:2]
    panel[:] = (14, 16, 22)
    cv2.line(panel, (0, h - 1), (w - 1, h - 1), (58, 62, 78), 1)

    _put_text(
        panel,
        "Koordinatensystem Webcam (reale Kamera)",
        (12, 22),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.58,
        (175, 210, 255),
        1,
        cv2.LINE_AA,
    )

    ox = min(118, max(72, w // 7))
    oy = h // 2 + 6
    axis_len = min(50, max(34, h - 22), w // 8)
    tip = max(9.0, axis_len * 0.22)

    # +x_c: right (red)
    x_end = (min(ox + axis_len, w - 24), oy)
    cv2.line(panel, (ox, oy), x_end, (0, 0, 255), 2, cv2.LINE_AA)
    _draw_arrow_tip(panel, x_end, (1.0, 0.0), size=tip, color=(0, 0, 255), thickness=2)
    _put_text(
        panel,
        "+x_c",
        (x_end[0] + 4, oy - 5),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (120, 120, 255),
        1,
        cv2.LINE_AA,
    )

    # +y_c: down (green)
    y_end = (ox, min(oy + axis_len, h - 10))
    cv2.line(panel, (ox, oy), y_end, (0, 255, 0), 2, cv2.LINE_AA)
    _draw_arrow_tip(panel, y_end, (0.0, 1.0), size=tip, color=(0, 255, 0), thickness=2)
    _put_text(
        panel,
        "+y_c",
        (ox + 6, min(y_end[1] + 2, h - 14)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (120, 255, 120),
        1,
        cv2.LINE_AA,
    )

    # +z_c: at origin — circle + dot (arrow out of the image plane / toward viewer)
    z_radius = max(7, int(axis_len * 0.20))
    _draw_axis_out_of_screen(panel, (ox, oy), radius=z_radius, color=(255, 200, 120))
    _put_text(
        panel,
        "+z_c",
        (max(8, ox - 14), max(12, oy - z_radius - 10)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (255, 210, 150),
        1,
        cv2.LINE_AA,
    )

    legend_x = min(w - 12, ox + axis_len + 36)
    legend_y = 38
    for line, color in (
        ("+x_c  nach rechts", (200, 200, 255)),
        ("+y_c  nach unten", (200, 255, 200)),
        ("+z_c  aus Bild (zum Betrachter)", (200, 200, 200)),
        ("Hauptpunkt = Bildmitte (u,v)", (170, 175, 190)),
    ):
        _put_text_clipped_line(
            panel,
            line,
            (legend_x, legend_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            color,
            1,
            w - 8,
        )
        legend_y += 16


def _build_webcam_coord_banner(width: int) -> np.ndarray:
    """Top strip: real webcam / pinhole camera frame (+x_c, +y_c, +z_c)."""
    w = max(320, int(width))
    banner = np.zeros((_coord_banner_height(), w, 3), dtype=np.uint8)
    _draw_real_camera_coordinate_banner(banner)
    return banner


def _focal_length_pixels(frame_h: float) -> float:
    """Vertical focal length in pixels (``f_px``) from ``RENDER_CAMERA_VFOV`` and frame height."""
    half_fov = math.radians(float(cfg.RENDER_CAMERA_VFOV)) * 0.5
    return max((float(frame_h) * 0.5) / math.tan(half_fov), 1e-6)


def _pupil_distance_metres(
    frame_hw: tuple[int, int] | None,
    *,
    depth_m: float | None = None,
) -> float:
    """
    Interpupillary distance [m] for the debug readout.

    With a live face: pinhole ``IPD_m = IPD_px * z / f_px`` (``z`` from depth estimate).
    Otherwise: configured ``REAL_PUPIL_DISTANCE`` [m].
    """
    ref_m = float(cfg.REAL_PUPIL_DISTANCE)
    ipd_norm = cfg.MEDIAPIPE_PUPIL_DISTANCE
    if ipd_norm is None or frame_hw is None:
        return ref_m
    fh, fw = int(frame_hw[0]), int(frame_hw[1])
    f_px = _focal_length_pixels(float(fh))
    ipd_px = float(ipd_norm) * float(fw)
    if ipd_px <= 1e-9 or f_px <= 1e-9:
        return ref_m
    if depth_m is None or not math.isfinite(depth_m) or depth_m <= 0.0:
        depth_m = f_px * ref_m / ipd_px
    return float(ipd_px) * float(depth_m) / f_px


def _draw_calibration_readout(
    panel: np.ndarray,
    *,
    tx_max: int,
    frame_hw: tuple[int, int] | None = None,
    depth_m: float | None = None,
) -> int:
    """Draw IPD, focal length, VFOV and webcam offsets from :mod:`config`; return Y for lines below."""
    ipd_m = _pupil_distance_metres(frame_hw, depth_m=depth_m)
    line_ipd_fov = (
        f"IPD {ipd_m:.4f} m   |   f {float(cfg.FOCAL_LENGTH_M):.5f} m   |   "
        f"VFOV {float(cfg.RENDER_CAMERA_VFOV):.1f} deg"
    )
    line_offsets = (
        f"Kamera-Offset [m]:  X={float(cfg.WEBCAM_OFFSET_X):+.4f}   "
        f"Y={float(cfg.WEBCAM_OFFSET_Y):+.4f}   Z={float(cfg.WEBCAM_OFFSET_Z):+.4f}"
    )
    line_gap = max(17, int(18 * min(1.35, _DEBUG_UI_FONT_MULT)))
    y = max(20, int(20 * min(1.2, _DEBUG_UI_FONT_MULT)))
    _put_text(
        panel,
        "Kalibrierung",
        (12, y),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        (170, 200, 255),
        1,
        cv2.LINE_AA,
    )
    y += line_gap
    _put_text_clipped_line(
        panel,
        line_ipd_fov,
        (12, y),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.46,
        (200, 215, 230),
        1,
        tx_max,
    )
    y += max(16, line_gap - 1)
    _put_text_clipped_line(
        panel,
        line_offsets,
        (12, y),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.46,
        (200, 215, 230),
        1,
        tx_max,
    )
    cv2.line(panel, (8, y + 8), (tx_max + 4, y + 8), (55, 58, 68), 1)
    return y + 20


def _draw_tracking_debug_text_panel(
    panel,
    pos,
    *,
    real_world_m: tuple[float, float, float] | None = None,
    panda_eye: tuple[float, float, float] | None = None,
    frame_hw: tuple[int, int] | None = None,
) -> None:
    """
    Header above the live preview: calibration row with MediaPipe UV, lateral pose, pinhole [m], Panda3D eye.

    When ``RENDER_USE_IMAGE_TO_WORLD_CAMERA`` is true, shows up to four numeric lines; otherwise lateral only.
    """
    panel[:] = (12, 12, 12)
    h, _w = panel.shape[:2]
    tx_max = _w - 12
    depth_m = float(real_world_m[2]) if real_world_m is not None else None
    title_y = _draw_calibration_readout(
        panel,
        tx_max=tx_max,
        frame_hw=frame_hw,
        depth_m=depth_m,
    )
    max_y = h - 6
    use_world_path = bool(getattr(cfg, "RENDER_USE_IMAGE_TO_WORLD_CAMERA", True))

    _put_text(
        panel,
        "Tracking-Debug",
        (12, min(title_y, max_y)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (210, 210, 210),
        1,
        cv2.LINE_AA,
    )
    title_y += 18

    if pos is None:
        _put_text(
            panel,
            "Kein Gesicht",
            (12, min(title_y + 14, max_y)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.68,
            (0, 0, 255),
            2,
            cv2.LINE_AA,
        )
        return

    if not use_world_path:
        line_step = max(14, min(20, (max_y - title_y) // 3))
        y = title_y + line_step
        _put_text_clipped_line(
            panel,
            f"MediaPipe: x={pos[0]:.4f}  y={pos[1]:.4f}  z={pos[2]:.5f}",
            (12, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (0, 255, 255),
            1,
            tx_max,
        )
        y += line_step
        y = min(y, max_y)
        _put_text_clipped_line(
            panel,
            "Kamera-Pfad: lateral (RENDER_USE_IMAGE_TO_WORLD_CAMERA=False)",
            (12, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.48,
            (140, 200, 255),
            1,
            tx_max,
        )
        return

    if frame_hw is not None:
        fh_i, fw_i = int(frame_hw[0]), int(frame_hw[1])
        u_px = float(pos[0]) * float(fw_i)
        v_px = float(pos[1]) * float(fh_i)
    else:
        u_px = float(pos[0])
        v_px = float(pos[1])

    if real_world_m is not None:
        real_world_x, real_world_y, real_world_z = real_world_m
    else:
        real_world_x = real_world_y = real_world_z = float("nan")

    if panda_eye is not None:
        px, py, pz = (float(panda_eye[0]), float(panda_eye[1]), float(panda_eye[2]))
    else:
        px = py = pz = float("nan")

    def _fmt3(x: float, y: float, z: float) -> str:
        if not all(math.isfinite(v) for v in (x, y, z)):
            return "—"
        return f"x={x:+.4f}  y={y:+.4f}  z={z:+.4f}"

    rows = (
        ("MediaPipe", _fmt3(float(pos[0]), float(pos[1]), float(pos[2])), (0, 255, 255)),
        ("Bildschirm u,v", f"u={u_px:.1f}  v={v_px:.1f} px", (200, 255, 255)),
        ("Welt [m] OpenCV", _fmt3(real_world_x, real_world_y, real_world_z), (200, 200, 140)),
        ("Panda3D Offset", _fmt3(px, py, pz), (140, 220, 255)),
    )

    n_rows = len(rows)
    line_step = max(14, min(18, (max_y - title_y - 4) // max(n_rows, 1)))
    y = title_y + line_step
    for label, value, color in rows:
        if y > max_y - 8:
            break
        _put_text_clipped_line(
            panel,
            f"{label}: {value}",
            (12, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.48,
            color,
            1,
            tx_max,
        )
        y += line_step


def _draw_trajectory_panel(
    panel,
    trajectory_points: deque[tuple[float, float]],
    clear_countdown_s: float,
    lateral_pose,
    *,
    show_coordinate_system: bool = False,
) -> None:
    """Draw short head trajectory that auto-clears regularly."""
    h, w = panel.shape[:2]
    panel[:] = (15, 15, 15)
    _put_text(panel, "Tracking X/Y (norm.)", (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 220, 220), 1, cv2.LINE_AA)

    footer_h = 40 if show_coordinate_system else 34
    top_m = 26
    cx, cy = w // 2, h // 2
    if show_coordinate_system:
        cv2.line(panel, (cx, top_m), (cx, h - footer_h), (60, 60, 100), 2, cv2.LINE_AA)
        cv2.line(panel, (10, cy), (w - 10, cy), (60, 100, 60), 2, cv2.LINE_AA)
        _put_text(panel, "+Y", (min(cx + 4, w - 28), min(top_m + 26, h - footer_h - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 220, 0), 1, cv2.LINE_AA)
        (_tw, _th), _ = cv2.getTextSize("+X", cv2.FONT_HERSHEY_SIMPLEX, _fs(0.52), _ft(1))
        _px = int(np.clip(w - _tw - 8, cx + 8, w - 4))
        _put_text(
            panel,
            "+X",
            (_px, int(np.clip(cy - 6, top_m + 12, h - footer_h - 8))),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (0, 0, 255),
            1,
            cv2.LINE_AA,
        )
        _put_text_clipped_line(
            panel,
            "normiert -1..+1",
            (10, h - 26),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            (130, 130, 130),
            1,
            w - 8,
        )
    else:
        cv2.line(panel, (cx, top_m), (cx, h - footer_h), (70, 70, 70), 1)
        cv2.line(panel, (10, cy), (w - 10, cy), (70, 70, 70), 1)

    plot_top = top_m + 6
    plot_bot = h - footer_h

    def to_pixel(x_norm: float, y_norm: float) -> tuple[int, int]:
        usable_h = max(22, plot_bot - plot_top)
        px = int(np.clip((x_norm + 1.0) * 0.5 * (w - 20) + 10, 10, w - 10))
        py = int(
            np.clip(
                (y_norm + 1.0) * 0.5 * usable_h + plot_top,
                plot_top,
                plot_bot - 2,
            )
        )
        return px, py

    if len(trajectory_points) > 1:
        pts = [to_pixel(x, y) for x, y in trajectory_points]
        for i in range(1, len(pts)):
            age_ratio = i / max(1, len(pts) - 1)
            color = (int(50 + 205 * age_ratio), int(180 * age_ratio), 255)
            cv2.line(panel, pts[i - 1], pts[i], color, 2)

    if lateral_pose is not None:
        px, py = to_pixel(float(lateral_pose[0]), float(lateral_pose[1]))
        cv2.circle(panel, (px, py), 5, (0, 255, 0), -1)

    _put_text(
        panel,
        f"Loeschen in: {max(clear_countdown_s, 0.0):.1f}s",
        (10, h - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (190, 190, 190),
        1,
        cv2.LINE_AA,
    )


def _draw_z_axis_panel(
    panel,
    z_history: deque[float],
    lateral_pose,
) -> None:
    """MediaPipe face landmark z is model-relative depth (units are not metres)."""
    h, w = panel.shape[:2]
    panel[:] = (14, 14, 20)
    _put_text(panel, "MediaPipe Z (rel.)", (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (220, 220, 220), 1, cv2.LINE_AA)

    plot_left, plot_right = 12, w - 12
    plot_top, plot_bottom = 34, h - 30
    cv2.rectangle(panel, (plot_left, plot_top), (plot_right, plot_bottom), (70, 70, 70), 1)

    z0_y = int(plot_top + 0.5 * (plot_bottom - plot_top))
    cv2.line(panel, (plot_left, z0_y), (plot_right, z0_y), (60, 90, 120), 1)
    _put_text(panel, "kleiner Z", (plot_right - 80, plot_top + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (150, 220, 150), 1, cv2.LINE_AA)
    _put_text(panel, "groesser Z", (plot_right - 80, plot_bottom - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (150, 220, 150), 1, cv2.LINE_AA)
    _put_text(panel, "Z Mittel", (plot_right - 72, z0_y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (120, 150, 170), 1, cv2.LINE_AA)

    if len(z_history) > 1:
        points = []
        n = len(z_history)
        for i, z in enumerate(z_history):
            x = int(plot_left + (i / max(1, n - 1)) * (plot_right - plot_left))
            z_clamped = float(np.clip(z, -0.15, 0.15))
            y = int(plot_bottom - ((z_clamped + 0.15) / 0.3) * (plot_bottom - plot_top))
            points.append((x, y))
        for i in range(1, len(points)):
            cv2.line(panel, points[i - 1], points[i], (100, 230, 120), 2)

    if lateral_pose is not None:
        current_z = float(lateral_pose[2])
        _put_text(
            panel,
            f"z jetzt: {current_z:+.5f}",
            (12, h - 8),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (180, 230, 180),
            1,
            cv2.LINE_AA,
        )
    else:
        _put_text(
            panel,
            "Warte auf Tracking...",
            (12, h - 8),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (140, 140, 140),
            1,
            cv2.LINE_AA,
        )


def _draw_jitter_sparkline(
    panel: np.ndarray,
    *,
    plot_left: int,
    plot_right: int,
    plot_top: int,
    plot_bottom: int,
    history: deque[float],
    label: str,
    ymin_floor: float,
) -> None:
    """One jitter strip."""
    cv2.rectangle(panel, (plot_left, plot_top), (plot_right, plot_bottom), (65, 65, 75), 1)
    compact = plot_bottom - plot_top < 44
    label_scale = 0.32 if compact else 0.36
    _put_text(
        panel,
        label,
        (plot_left + 4, plot_top + (11 if compact else 14)),
        cv2.FONT_HERSHEY_SIMPLEX,
        label_scale,
        (200, 200, 210),
        1,
        cv2.LINE_AA,
    )
    if len(history) < 2:
        return

    vals = np.array(list(history), dtype=np.float64)
    n = len(vals)
    data_max = float(vals.max())
    scale_floor = ymin_floor if data_max >= ymin_floor * 0.25 else max(1e-9, data_max * 0.25)
    ymax = float(max(scale_floor, np.percentile(vals, 95) * 1.35, data_max * 1.15))
    plot_h = max(6, plot_bottom - plot_top - 4)
    plot_w = max(6, plot_right - plot_left)
    inner_top = plot_top + (12 if compact else 18)
    inner_bot = plot_bottom - 2

    for i, v in enumerate(vals):
        x = int(plot_left + (i / max(1, n - 1)) * plot_w)
        y = int(inner_bot - (float(v) / ymax) * (inner_bot - inner_top))
        t = float(np.clip(v / ymax, 0.0, 1.0))
        color = (int(80 + 175 * (1.0 - t)), int(40 + 120 * (1.0 - t)), int(60 + 195 * t))
        if i > 0:
            x0 = int(plot_left + ((i - 1) / max(1, n - 1)) * plot_w)
            y0 = int(inner_bot - (float(vals[i - 1]) / ymax) * (inner_bot - inner_top))
            cv2.line(panel, (x0, y0), (x, y), color, 2, cv2.LINE_AA)
        cv2.circle(panel, (x, y), 2, color, -1, cv2.LINE_AA)


def _draw_jitter_panel(
    panel: np.ndarray,
    jitter_x_history: deque[float],
    jitter_y_history: deque[float],
    jitter_z_history: deque[float],
) -> None:
    """Per-axis frame-to-frame |Δ| (lateral x,y norm.; z = MediaPipe relative)."""
    h, w = panel.shape[:2]
    panel[:] = (10, 10, 16)
    _put_text(
        panel,
        "Jitter / Frame",
        (10, 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.45,
        (220, 220, 220),
        1,
        cv2.LINE_AA,
    )

    plot_left, plot_right = 8, w - 8
    title_h = 24
    plot_top = title_h + 2
    plot_bot = h - 4
    strips = (
        (jitter_x_history, "|dx| lat.x", 0.002),
        (jitter_y_history, "|dy| lat.y", 0.002),
        (jitter_z_history, "|dz| MP z", 1e-9),
    )
    n_strips = len(strips)
    gap = 2
    total_gap = gap * (n_strips - 1)
    strip_h = max(14, (plot_bot - plot_top - total_gap) // n_strips)

    has_data = False
    for i, (history, label, ymin_floor) in enumerate(strips):
        y0 = plot_top + i * (strip_h + gap)
        y1 = y0 + strip_h
        _draw_jitter_sparkline(
            panel,
            plot_left=plot_left,
            plot_right=plot_right,
            plot_top=y0,
            plot_bottom=y1,
            history=history,
            label=label,
            ymin_floor=ymin_floor,
        )
        if len(history) >= 2:
            has_data = True

    if not has_data:
        _put_text(
            panel,
            "Warte auf Bewegung...",
            (12, h - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (130, 130, 140),
            1,
            cv2.LINE_AA,
        )


def _draw_coordinate_schematic_panel(
    panel: np.ndarray,
    pos,
    frame_shape: tuple[int, int],
    *,
    real_world_m: tuple[float, float, float] | None = None,
    panda_eye: tuple[float, float, float] | None = None,
    show_coordinate_system: bool = False,
) -> None:
    """
    Side-by-side schematic: camera UV plane (left) and Panda3D world axes (right).

    The right panel is labelled in scene units when ``panda_eye`` is set, otherwise in metres via
    ``real_world_m`` from the pinhole path.
    """
    h, w = panel.shape[:2]
    panel[:] = (18, 18, 22)
    mid_x = w // 2
    # Slightly tighter vertical margins so the axis figures use more panel height.
    pad_top = min(24, max(12, h // 5))
    pad_bot = min(36, max(12, int(h * 0.24)))
    draw_top = pad_top
    draw_bot = h - pad_bot
    if draw_bot <= draw_top + 16:
        mid = h // 2
        draw_top = max(14, mid - 16)
        draw_bot = min(h - 10, mid + 16)
    cv2.line(panel, (mid_x, draw_top), (mid_x, draw_bot), (55, 55, 75), 1)

    fh, fw = int(frame_shape[0]), int(frame_shape[1])
    axis_muted = (75, 75, 90) if not show_coordinate_system else (95, 95, 115)
    thickness = 2 if show_coordinate_system else 1

    title_scale = 0.42 if w < 560 else 0.48
    _put_text_clipped_line(
        panel,
        "Kamera (x_c,y_c)",
        (10, 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        title_scale,
        (220, 220, 230),
        1,
        mid_x - 8,
    )
    w_title = "Panda3D Kamera" if w < mid_x + 220 else "Panda3D Kamera (Basis)"
    _put_text_clipped_line(
        panel,
        w_title,
        (mid_x + 8, 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        title_scale,
        (220, 220, 230),
        1,
        w - 6,
    )

    draw_h = max(32, draw_bot - draw_top)
    cx_l = mid_x // 2
    cy_l = draw_top + draw_h // 2
    axis_len = max(42, min(draw_h // 2 + 18, mid_x // 2 - 8, 102))

    if pos is None:
        _put_text(
            panel,
            "—",
            (cx_l - 4, cy_l),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (110, 110, 120),
            1,
            cv2.LINE_AA,
        )
    else:
        x_end = (min(cx_l + axis_len, mid_x - 12), cy_l)
        cv2.line(panel, (cx_l, cy_l), x_end, (60, 60, 255), thickness, cv2.LINE_AA)
        _draw_arrow_tip(panel, x_end, (1.0, 0.0), size=11.0, color=(60, 60, 255), thickness=thickness)
        if x_end[0] + 36 < mid_x - 4:
            _put_text(
                panel,
                "+x_c",
                (x_end[0] + 2, cy_l - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.4,
                (130, 130, 255),
                1,
                cv2.LINE_AA,
            )
        y_end = (cx_l, min(cy_l + axis_len, draw_bot - 8))
        cv2.line(panel, (cx_l, cy_l), y_end, (60, 255, 60), thickness, cv2.LINE_AA)
        _draw_arrow_tip(panel, y_end, (0.0, 1.0), size=11.0, color=(60, 255, 60), thickness=thickness)
        if y_end[1] + 18 < draw_bot - 4:
            _put_text(
                panel,
                "+y_c",
                (cx_l + 6, y_end[1] + 14),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.4,
                (130, 255, 130),
                1,
                cv2.LINE_AA,
            )
        u = float(pos[0]) * float(fw)
        v = float(pos[1]) * float(fh)
        scale = (axis_len * 1.2) / max(float(fw), float(fh), 1.0)
        px = int(np.clip(cx_l + (u - float(fw) * 0.5) * scale, 8.0, float(mid_x - 10)))
        py = int(np.clip(cy_l + (v - float(fh) * 0.5) * scale, float(draw_top + 8), float(draw_bot - 8)))
        cv2.circle(panel, (px, py), 5, (0, 230, 230), -1, cv2.LINE_AA)
        cv2.circle(panel, (px, py), 7, (0, 180, 180), 1, cv2.LINE_AA)

    _put_text_clipped_line(
        panel,
        "+z_c: opt. Achse",
        (10, h - 32),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.34,
        (255, 170, 130),
        1,
        mid_x - 8,
    )
    _put_text_clipped_line(
        panel,
        "du=u-c_x, dv=v-c_y",
        (10, h - 12),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.33,
        axis_muted,
        1,
        mid_x - 8,
    )

    rx0 = mid_x + (w - mid_x) // 2
    ry0 = draw_top + draw_h // 2

    if panda_eye is None and real_world_m is None:
        msg = "Kein Gesicht" if pos is None else "Keine Kameradaten"
        _put_text_clipped_line(
            panel,
            msg,
            (mid_x + 12, ry0),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.44,
            (150, 160, 180),
            1,
            w - 8,
        )
    else:
        # Panda3D default basis: +X right, +Z up; camera view along −Y (HPR 0).
        x_ax = (min(rx0 + 66, w - 14), ry0)
        cv2.line(panel, (rx0, ry0), x_ax, (60, 60, 255), thickness, cv2.LINE_AA)
        _draw_arrow_tip(panel, x_ax, (1.0, 0.0), size=11.0, color=(60, 60, 255), thickness=thickness)
        if x_ax[0] + 4 < w - 30:
            _put_text(panel, "+X", (x_ax[0] + 2, x_ax[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (200, 200, 255), 1, cv2.LINE_AA)
        z_ax = (rx0, max(ry0 - 64, draw_top + 10))
        cv2.line(panel, (rx0, ry0), z_ax, (60, 255, 60), thickness, cv2.LINE_AA)
        _draw_arrow_tip(panel, z_ax, (0.0, -1.0), size=11.0, color=(60, 255, 60), thickness=thickness)
        _put_text(panel, "+Z", (rx0 + 8, z_ax[1] - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (180, 255, 180), 1, cv2.LINE_AA)
        y_tip = (max(rx0 - 54, 14), min(ry0 + 50, draw_bot - 8))
        cv2.line(panel, (rx0, ry0), y_tip, (255, 120, 60), thickness, cv2.LINE_AA)
        _draw_arrow_tip(panel, y_tip, (-0.78, 0.88), size=10.0, color=(255, 120, 60), thickness=thickness)
        _put_text(panel, "-Y", (y_tip[0] - 22, y_tip[1] + 6), cv2.FONT_HERSHEY_SIMPLEX, 0.40, (255, 170, 120), 1, cv2.LINE_AA)
        cv2.circle(panel, (rx0, ry0), 6, (255, 255, 120), -1, cv2.LINE_AA)
        cv2.circle(panel, (rx0, ry0), 9, (40, 40, 40), 1, cv2.LINE_AA)

        _put_text_clipped_line(
            panel,
            "-Y = Blick (Panda HPR 0)",
            (mid_x + 8, h - 44),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.33,
            axis_muted,
            1,
            w - 6,
        )
        if panda_eye is not None:
            ex, ey, ez = panda_eye
            footer = f"Auge: {ex:+.2f} {ey:+.2f} {ez:+.2f}"
        elif real_world_m is not None:
            real_world_x, real_world_y, real_world_z = real_world_m
            footer = f"Welt [m] (+X links): {real_world_x:+.4f} {real_world_y:+.4f} {real_world_z:+.4f}"
        else:
            footer = ""
        _put_text_clipped_line(
            panel,
            footer,
            (mid_x + 8, h - 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.32,
            (170, 255, 200),
            1,
            w - 6,
        )


def _draw_debug_control_bar(panel: np.ndarray, *, show_coordinate_system: bool = False) -> None:
    """Draw the available keyboard controls in a dedicated footer bar."""
    h, w = panel.shape[:2]
    panel[:] = (10, 10, 10)
    cv2.line(panel, (0, 0), (w - 1, 0), (85, 85, 85), 1)

    coord_hint = "an" if show_coordinate_system else "aus"
    _put_text(
        panel,
        "Tastatur",
        (14, 24),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (220, 220, 220),
        1,
        cv2.LINE_AA,
    )
    _put_text_clipped_line(
        panel,
        f"c/C: Debug-Koordinaten OpenCV ({coord_hint}); Panda-Achsen immer an",
        (14, min(h - 10, 50)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.45,
        (180, 220, 255),
        1,
        w - 8,
    )
    _put_text_clipped_line(
        panel,
        "f/F: Vollbild  |  W/A/S/D: Kamerabasis  |  Q/ESC: beenden",
        (14, min(h - 10, 72)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.43,
        (185, 185, 185),
        1,
        w - 8,
    )


def _build_debug_dashboard(
    frame,
    pos,
    lateral_pose,
    trajectory_points: deque[tuple[float, float]],
    z_history: deque[float],
    jitter_x_history: deque[float],
    jitter_y_history: deque[float],
    jitter_z_history: deque[float],
    clear_countdown_s: float,
    *,
    real_world_m: tuple[float, float, float] | None = None,
    panda_eye: tuple[float, float, float] | None = None,
    show_coordinate_system: bool = False,
    target_hw: tuple[int, int] | None = None,
) -> np.ndarray:
    """Compose live tracking UI: wide letterboxed camera strip, then charts and legend rows.

    When ``target_hw`` is set to the OpenCV debug window (w, h), the bitmap matches that size so
    :func:`display.show_frame` needs little scaling and the live preview uses the full panel width.

    ``src_cam`` dimensions are always the raw camera frame; overlays stay aligned with undistorted
    letterboxing via :func:`display.resizing_without_distortion`.
    """
    frame = _ensure_bgr(frame)
    src_cam_h, src_cam_w = frame.shape[:2]
    frame_hw = (int(src_cam_h), int(src_cam_w))
    _set_debug_ui_font_mult(target_hw)

    if target_hw is not None:
        w = max(320, int(target_hw[0]))
        h = max(260, int(target_hw[1]))
        control_h = max(int(68 * _DEBUG_UI_FONT_MULT), min(int(96 * _DEBUG_UI_FONT_MULT), int(h * 0.074)))
        coord_banner_h = _coord_banner_height()
        inner_h = h - control_h - coord_banner_h
        bottom_h = max(DEBUG_BOTTOM_ROW_MIN_H, min(152, int(inner_h * 0.135)))
        schematic_h = max(118, min(198, int(inner_h * 0.17)))
        top_h = inner_h - bottom_h - schematic_h
        min_top = max(200, int(inner_h * float(LIVE_PANEL_HEIGHT_RATIO)))
        if top_h < min_top:
            deficit = min_top - top_h
            take = schematic_h - 118
            if take > 0:
                d = min(deficit, take)
                schematic_h -= d
                deficit -= d
            if deficit > 0:
                bottom_h = max(DEBUG_BOTTOM_ROW_MIN_H, bottom_h - deficit)
            top_h = inner_h - bottom_h - schematic_h
        if top_h < 130:
            d = 130 - top_h
            bottom_h = max(72, bottom_h - d)
            top_h = inner_h - bottom_h - schematic_h
        top_h = max(1, top_h)
        # Compact header: calibration readout + tracking text; maximize image_h within top_h.
        calib_extra = int(58 * min(1.35, _DEBUG_UI_FONT_MULT))
        base_header = min(118, max(64, int(top_h * 0.095)) + calib_extra)
        if real_world_m is not None or panda_eye is not None:
            header_h = min(max(top_h - 50, 0), max(base_header, 132 + calib_extra))
        else:
            header_h = base_header
        header_h = max(52 + calib_extra, min(header_h, max(top_h - 44, 52 + calib_extra)))
        camera_strip_h = max(1, top_h - header_h)
        image_h = camera_strip_h
        if image_h < 40:
            image_h = 40
        max_ih = max(72, int(camera_strip_h * float(LIVE_IMAGE_MAX_STRIP_FRAC)))
        if image_h > max_ih:
            image_h = max_ih
    else:
        # Legacy: layout tied to camera frame height (may letterbox heavily in the OpenCV window).
        w = max(320, src_cam_w)
        control_h = max(86, int(86 * _DEBUG_UI_FONT_MULT))
        coord_banner_h = _coord_banner_height()
        schematic_h = SCHEMATIC_PANEL_HEIGHT
        content_h = max(1, src_cam_h - control_h - coord_banner_h)
        top_h = max(
            240,
            min(
                int(content_h * LIVE_PANEL_HEIGHT_RATIO),
                content_h - DEBUG_BOTTOM_ROW_MIN_H,
            ),
        )
        bottom_h = content_h - top_h
        calib_extra = int(58 * min(1.35, _DEBUG_UI_FONT_MULT))
        base_header = min(118, max(96, int(top_h * 0.19)) + calib_extra)
        if real_world_m is not None or panda_eye is not None:
            header_h = min(top_h - 72, max(base_header, 132 + calib_extra))
        else:
            header_h = base_header
        camera_strip_h = max(80, top_h - header_h)
        image_h = camera_strip_h
        if image_h < 40:
            image_h = 40
        max_ih = max(72, int(camera_strip_h * float(LIVE_IMAGE_MAX_STRIP_FRAC)))
        if image_h > max_ih:
            image_h = max_ih

    text_panel = np.zeros((header_h, w, 3), dtype=np.uint8)
    _draw_tracking_debug_text_panel(
        text_panel,
        pos,
        real_world_m=real_world_m,
        panda_eye=panda_eye,
        frame_hw=frame_hw,
    )

    image_strip = _ensure_bgr(display.resizing_without_distortion(frame, w, image_h))
    _draw_tracking_debug_image_only(
        image_strip,
        pos,
        src_frame_hw=(src_cam_h, src_cam_w),
        show_coordinate_system=show_coordinate_system,
    )
    camera_panel = image_strip
    camera_h = image_h
    if camera_panel.shape[0] != camera_h:
        ch = camera_panel.shape[0]
        if ch < camera_h:
            camera_panel = np.vstack((camera_panel, np.zeros((camera_h - ch, w, 3), dtype=np.uint8)))
        else:
            camera_panel = camera_panel[:camera_h, :, :]

    top_panel = np.zeros((top_h, w, 3), dtype=np.uint8)
    top_panel[:header_h, :] = text_panel
    top_panel[header_h : header_h + camera_h, :] = camera_panel[:camera_h, :]
    cv2.line(top_panel, (0, header_h), (w - 1, header_h), (90, 90, 90), 1)

    col_w = max(96, w // 3)
    trajectory_w = col_w
    jitter_w = col_w
    z_w = max(96, w - trajectory_w - jitter_w)
    trajectory_panel = np.zeros((bottom_h, trajectory_w, 3), dtype=np.uint8)
    _draw_trajectory_panel(
        trajectory_panel,
        trajectory_points,
        clear_countdown_s,
        lateral_pose,
        show_coordinate_system=show_coordinate_system,
    )
    jitter_panel = np.zeros((bottom_h, jitter_w, 3), dtype=np.uint8)
    _draw_jitter_panel(jitter_panel, jitter_x_history, jitter_y_history, jitter_z_history)
    z_panel = np.zeros((bottom_h, z_w, 3), dtype=np.uint8)
    _draw_z_axis_panel(z_panel, z_history, lateral_pose)
    bottom_panel = np.hstack((trajectory_panel, jitter_panel, z_panel))

    schematic_panel = np.zeros((schematic_h, w, 3), dtype=np.uint8)
    _draw_coordinate_schematic_panel(
        schematic_panel,
        pos,
        frame_hw,
        real_world_m=real_world_m,
        panda_eye=panda_eye,
        show_coordinate_system=show_coordinate_system,
    )

    control_bar = np.zeros((control_h, w, 3), dtype=np.uint8)
    _draw_debug_control_bar(control_bar, show_coordinate_system=show_coordinate_system)

    camera_coord_banner = _build_webcam_coord_banner(w)

    dashboard = np.vstack((camera_coord_banner, top_panel, bottom_panel, schematic_panel, control_bar))
    return dashboard


def _build_startup_dashboard(tick: int = 0) -> np.ndarray:
    """Build a placeholder frame while camera/tracking boot in background."""
    sx, sy, sw, sh = display.get_screen_geometry_for_window(cfg.WINDOW_NAME)
    cx, cy = int(sx + max(sw, 1) // 2), int(sy + max(sh, 1) // 2)
    _wx, _wy, ww, wh = display.get_work_area_for_monitor_point(cx, cy)
    m = int(DEBUG_LAYOUT_MARGIN_PX)
    ww = max(320, ww - 2 * m)
    wh = max(260, wh - 2 * m)
    debug_w = max(200, min(ww - 220, int(ww * float(DEBUG_WINDOW_WIDTH_RATIO))))
    h = max(200, wh - OPENCV_WINDOW_CHROME_H)
    _set_debug_ui_font_mult((debug_w, h))
    coord_banner_h = _coord_banner_height()
    banner = _build_webcam_coord_banner(debug_w)
    body_h = max(120, h - coord_banner_h)
    body = np.zeros((body_h, debug_w, 3), dtype=np.uint8)
    dots = "." * ((tick % 3) + 1)
    _draw_calibration_readout(body, tx_max=debug_w - 24, frame_hw=None, depth_m=None)
    _put_text(body, "Kamera und Tracker starten", (24, 88), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (220, 220, 220), 2, cv2.LINE_AA)
    _put_text(body, f"Bitte warten{dots}", (24, 128), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (180, 180, 180), 2, cv2.LINE_AA)
    _put_text(body, "f/F: Querformat-Vollbild", (24, body_h - 54), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (160, 160, 160), 1, cv2.LINE_AA)
    _put_text(body, "Q oder ESC: abbrechen", (24, body_h - 28), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (140, 140, 140), 1, cv2.LINE_AA)
    return np.vstack((banner, body))


# Public API used by :mod:`main`.
build_debug_dashboard = _build_debug_dashboard
build_startup_dashboard = _build_startup_dashboard
