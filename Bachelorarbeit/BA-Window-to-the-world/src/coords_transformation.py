"""
Map MediaPipe face tracking to real-world metres and Panda3D eye offsets.

Display-centred world frame (OpenCV-style, monitor centre origin):

- **+X** left (user facing the screen)
- **+Y** down
- **+Z** out of the screen toward the viewer

Image pinhole uses ``u`` right, ``v`` down; world **X** uses ``(c_x - u)`` so image-right → world-left.
Panda3D uses its own basis; see :func:`real_world_metres_to_panda_eye_scene`.
"""
from __future__ import annotations
from panda3d.core import PerspectiveLens
import math
from dataclasses import dataclass
import numpy as np
import config as cfg


def nominal_eye_distance_scene() -> float:
    """Nominal eye-to-screen distance in Panda3D scene units (``Z_REFERENCE_DEPTH`` × scene scale)."""
    return cfg.metres_to_scene(float(getattr(cfg, "Z_REFERENCE_DEPTH", 0.30)))


def screen_plane_y_scene() -> float:
    """World Y of the virtual monitor plane (``RENDER_MODEL_POS[1]`` unless overridden)."""
    explicit = getattr(cfg, "RENDER_SCREEN_PLANE_Y", None)
    if explicit is not None:
        return float(explicit)
    return float(getattr(cfg, "RENDER_MODEL_POS", (0.0, 0.0, 0.0))[1])


def tracking_world_origin_scene() -> tuple[float, float, float]:
    """Panda world origin for the display-centred frame: screen plane centre ``(0, Y, 0)``."""
    return (0.0, float(screen_plane_y_scene()), 0.0)


def neutral_eye_position_scene() -> tuple[float, float, float]:
    """
    Panda camera pose when head offset is zero (neutral tracking ``(0, 0, 0)`` [m]).

    On the +Y side of the screen plane, ``Z_REFERENCE_DEPTH`` from
    :func:`tracking_world_origin_scene`.
    """
    ox, oy, oz = tracking_world_origin_scene()
    return (ox, float(oy) + float(nominal_eye_distance_scene()), oz)

# ---------------------------------------------------------------------------
# mediaPipe tracker → world / Panda3D
# ---------------------------------------------------------------------------


def depth_metres_from_ipd(f_px: float, frame_w: float) -> float | None:
    """
    Depth along the optical axis [m] from similar triangles:

    ``z_m ≈ f_px * (IPD_real / IPD_pixel)`` with ``IPD_pixel = MEDIAPIPE_PUPIL_DISTANCE * frame_w``.
    """
    ipd_norm = cfg.MEDIAPIPE_PUPIL_DISTANCE
    if ipd_norm is None or float(ipd_norm) <= 0.0:
        return None

    ipd_px = float(ipd_norm) * float(frame_w)
    return float(f_px) * (float(cfg.REAL_PUPIL_DISTANCE) / ipd_px)


def tracker_depth_metres(
    pos: tuple[float, float, float] | None,
    frame: np.ndarray,
) -> float | None:
    """Measured eye depth ``z_m`` [m] for the current frame (IPD similar triangles)."""
    if pos is None:
        return None
    _, _, _, _, f_px = tracker_pixels(pos, frame)
    return depth_metres_from_ipd(f_px, float(frame.shape[1]))


def focal_length_pixels(frame_h: float) -> float:
    """Focal length in pixels (``f_px``) from vertical FOV and image height."""
    vfov_deg = float(getattr(cfg, "RENDER_CAMERA_VFOV"))
    half_fov = math.radians(vfov_deg) * 0.5
    return max((float(frame_h) * 0.5) / math.tan(half_fov), 1e-6)


def tracker_pixels(
    pos: tuple[float, float, float],
    frame: np.ndarray,
) -> tuple[float, float, float, float, float]:
    """Return ``u, v, c_x, c_y, f_px`` for pinhole unprojection (all SI-ready inputs)."""
    screen_height_px, screen_width_px = frame.shape[0], frame.shape[1]

    u = float(pos[0]) * screen_width_px
    v = float(pos[1]) * screen_height_px
    c_x = screen_width_px / 2.0
    c_y = screen_height_px / 2.0
    f_px = focal_length_pixels(screen_height_px)
    return u, v, c_x, c_y, f_px


def compute_screen_to_world_coords_without_offset(
    pos: tuple[float, float, float] | None,
    frame: np.ndarray,
) -> tuple[float, float, float] | None:
    """Pinhole [m] at webcam optical centre; no ``WEBCAM_OFFSET_*`` (OpenCV world axes)."""
    if pos is None:
        return None
    u, v, c_x, c_y, f_px = tracker_pixels(pos, frame)
    z_m = depth_metres_from_ipd(f_px, float(frame.shape[1]))
    if z_m is None:
        return None

    x_w = -z_m * (c_x - u) / f_px
    y_w = z_m * (v - c_y) / f_px
    z_w = z_m
    return (float(x_w), float(y_w), float(z_w))


def compute_screen_to_world_coords(
    pos: tuple[float, float, float] | None,
    frame: np.ndarray,
) -> tuple[float, float, float] | None:
    """Pinhole coords at display centre (OpenCV: +X links, +Y unten, +Z aus Screen); applies ``WEBCAM_OFFSET_*``."""
    if pos is None:
        return None

    world_coords_without_offset = compute_screen_to_world_coords_without_offset(pos, frame)
    if world_coords_without_offset is None:
        return None
    x_w, y_w, z_w = world_coords_without_offset
    return (
        x_w - float(cfg.WEBCAM_OFFSET_X),
        y_w - float(cfg.WEBCAM_OFFSET_Y),
        z_w - float(cfg.WEBCAM_OFFSET_Z),
    )


def real_world_metres_to_panda_eye_scene(x_m: float, y_m: float, z_m: float) -> tuple[float, float, float]:
    """
    OpenCV world [m] → Panda3D head offset (scene units), relative to neutral pose.

    Input is the tuple from :func:`compute_screen_to_world_coords` (webcam offsets already applied).
    Third component ``z_m`` is ``z_w`` (depth minus ``Z_REFERENCE_DEPTH``). Neutral pose maps to
    ``(0, 0, 0)``; :meth:`panda3D_renderer.Renderer.update_view_from_eye_offset` adds this to the
    camera base.

    OpenCV: +X links, +Y unten, +Z aus Screen. Panda: +X rechts, +Z oben, Blick −Y.
    """
    return (
        -float(cfg.metres_to_scene(x_m)),
        -float(cfg.metres_to_scene(z_m)),
        -float(cfg.metres_to_scene(y_m + cfg.WEBCAM_OFFSET_Y)),
    )

# ---------------------------------------------------------------------------
# Asymmetric view frustum projection
# ---------------------------------------------------------------------------


def _nominal_camera_base_scene() -> np.ndarray:
    """Neutral Panda camera pose (same default as ``panda3D_renderer.Renderer``)."""
    base = getattr(cfg, "RENDER_CAMERA_INITIAL_POS", None)
    if base is not None:
        return np.asarray(base, dtype=float)
    return np.array(neutral_eye_position_scene(), dtype=float)


def _unit_vector(vector: np.ndarray) -> np.ndarray:
    """Return a unit vector; fall back to the input when the norm is near zero."""
    v = np.asarray(vector, dtype=float)
    norm = float(np.linalg.norm(v))
    if norm < 1e-12:
        return v
    return v / norm


def virtual_screen_frustum_geometry() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Virtual monitor corners and axes from calibrated ``SCREEN_*_M`` and ``RENDER_SCREEN_PLANE_Y``."""
    scale = float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)
    half_w = float(cfg.SCREEN_WIDTH_M) * 0.5 * scale
    half_h = float(cfg.SCREEN_HEIGHT_M) * 0.5 * scale
    screen_y = screen_plane_y_scene()
    corner_a = np.array([-half_w, screen_y, -half_h], dtype=float)
    corner_b = np.array([half_w, screen_y, -half_h], dtype=float)
    corner_c = np.array([-half_w, screen_y, half_h], dtype=float)
    s_r = _unit_vector(corner_b - corner_a)
    s_u = _unit_vector(corner_c - corner_a)
    # Screen normal (toward eye): eye Y > screen Y with default camera / off-axis layout.
    s_n = _unit_vector(np.cross(s_u, s_r))
    return corner_a, corner_b, corner_c, s_r, s_u, s_n


def compute_off_axis_frustum_bounds(
    camera_node_path,
    *,
    n: float | None = None,
) -> dict[str, float]:
    """Off-axis frustum edges ``l,r,b,t`` on the near plane (Kooima / screen-corner method)."""
    n_plane = float(
        cfg.ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_NEAR_PLANE if n is None else n
    )

    p_e = np.asarray(camera_node_path.getPos(), dtype=float)
    corner_a, corner_b, corner_c, s_r, s_u, s_n = virtual_screen_frustum_geometry()

    vector_a = corner_a - p_e
    vector_b = corner_b - p_e
    vector_c = corner_c - p_e

    # Panda: camera on +Y side of screen at Y=screen_plane, looks −Y.
    distance_d = float(p_e[1]) - screen_plane_y_scene()
    if distance_d <= 1e-6:
        distance_d = max(float(nominal_eye_distance_scene()), 1e-3)

    scale = n_plane / distance_d

    return {
        "l": scale * float(np.dot(s_r, vector_a)),
        "r": scale * float(np.dot(s_r, vector_b)),
        "b": scale * float(np.dot(s_u, vector_a)),
        "t": scale * float(np.dot(s_u, vector_c)),
        "near": n_plane,
        "distance_d": distance_d,
    }


def asymmetric_view_frustum_enabled() -> bool:
    """Whether the renderer uses the off-axis screen-corner frustum."""
    return bool(getattr(cfg, "ASYMMETRIC_VIEW_FRUSTUM_ENABLED", True))


def apply_symmetric_lens(
    camera_node_path,
    *,
    vfov_deg: float | None = None,
    n: float | None = None,
    f: float | None = None,
) -> dict[str, float]:
    """Apply a standard symmetric perspective lens (vertical FOV from calibration)."""
    n_plane = float(
        cfg.ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_NEAR_PLANE if n is None else n
    )
    f_plane = float(
        cfg.ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_FAR_PLANE if f is None else f
    )
    vfov_deg = float(cfg.RENDER_CAMERA_VFOV if vfov_deg is None else vfov_deg)
    aspect_wh = float(cfg.SCREEN_WIDTH_M) / max(float(cfg.SCREEN_HEIGHT_M), 1e-9)
    half_v = math.radians(vfov_deg) * 0.5
    half_h = math.atan(math.tan(half_v) * aspect_wh)
    hfov_deg = math.degrees(2.0 * half_h)
    t = n_plane * math.tan(half_v)
    b = -t
    r = n_plane * math.tan(half_h)
    l = -r

    lens = PerspectiveLens()
    lens.setNearFar(n_plane, f_plane)
    # ``RENDER_CAMERA_VFOV`` is vertical; Panda ``setFov(single)`` sets horizontal FOV.
    lens.setFilmSize(aspect_wh, 1.0)
    lens.setFov(hfov_deg, vfov_deg)
    camera_node_path.node().setLens(lens)

    p_e = np.asarray(camera_node_path.getPos(), dtype=float)
    distance_d = float(p_e[1]) - screen_plane_y_scene()
    if distance_d <= 1e-6:
        distance_d = max(float(nominal_eye_distance_scene()), 1e-3)

    return {
        "near": n_plane,
        "far": f_plane,
        "l": l,
        "r": r,
        "b": b,
        "t": t,
        "film_width": r - l,
        "film_height": t - b,
        "film_offset_x": 0.0,
        "film_offset_y": 0.0,
        "distance_d": distance_d,
    }


def apply_viewport_lens(
    camera_node_path,
    *,
    vfov_deg: float | None = None,
    n: float | None = None,
    f: float | None = None,
) -> dict[str, float]:
    """Apply off-axis or symmetric lens per ``ASYMMETRIC_VIEW_FRUSTUM_ENABLED``."""
    if asymmetric_view_frustum_enabled():
        return apply_off_axis_lens(camera_node_path, n=n, f=f)
    return apply_symmetric_lens(camera_node_path, vfov_deg=vfov_deg, n=n, f=f)


def apply_off_axis_lens(
    camera_node_path,
    *,
    n: float | None = None,
    f: float | None = None,
) -> dict[str, float]:
    """Apply an asymmetric (off-axis) perspective lens tied to the virtual screen corners."""
    n_plane = float(
        cfg.ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_NEAR_PLANE if n is None else n
    )
    f_plane = float(
        cfg.ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_FAR_PLANE if f is None else f
    )
    bounds = compute_off_axis_frustum_bounds(camera_node_path, n=n_plane)
    l, r, b, t = bounds["l"], bounds["r"], bounds["b"], bounds["t"]

    lens = PerspectiveLens()
    lens.setNearFar(n_plane, f_plane)
    lens.setFilmSize(r - l, t - b)
    lens.setFilmOffset((r + l) / 2.0, (t + b) / 2.0)
    lens.setFocalLength(n_plane)
    camera_node_path.node().setLens(lens)

    bounds["far"] = f_plane
    bounds["film_width"] = r - l
    bounds["film_height"] = t - b
    bounds["film_offset_x"] = (r + l) / 2.0
    bounds["film_offset_y"] = (t + b) / 2.0
    return bounds

