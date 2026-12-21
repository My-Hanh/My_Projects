"""Values loaded from calibration.json (written by the calibration wizard)."""

from __future__ import annotations



import json

import logging

from dataclasses import dataclass

from pathlib import Path



logger = logging.getLogger(__name__)



HEAD_MAX_NORMALIZED_OFFSET = 0.7



# Must match config.METRES_TO_PANDA3D_SCENE_UNITS (no import: config loads this module).

_METRES_TO_SCENE = 1.0

# Fallback when calibration.json is missing or omits keys (aligned with config.py).

_DEFAULT_Z_REFERENCE_DEPTH_M = 0.30

_DEFAULT_MIN_EYE_DISTANCE_M = 0.129

_DEFAULT_MAX_EYE_DISTANCE_M = 0.686



DEFAULT_SCREEN_WIDTH_M = 0.53

DEFAULT_SCREEN_HEIGHT_M = 0.30

DEFAULT_FOCAL_LENGTH_M = 0.00367

DEFAULT_RENDER_CAMERA_VFOV_DEG = 45.0

DEFAULT_WEBCAM_OFFSET_X_M = 0.0

DEFAULT_WEBCAM_OFFSET_Y_M = 0.30

DEFAULT_WEBCAM_OFFSET_Z_M = 0.0

DEFAULT_RENDER_SCENE_SCREEN_HEIGHT = DEFAULT_SCREEN_HEIGHT_M * _METRES_TO_SCENE

DEFAULT_RENDER_NOMINAL_EYE_DISTANCE = _DEFAULT_Z_REFERENCE_DEPTH_M * _METRES_TO_SCENE

DEFAULT_RENDER_MIN_EYE_DISTANCE = _DEFAULT_MIN_EYE_DISTANCE_M * _METRES_TO_SCENE

DEFAULT_RENDER_MAX_EYE_DISTANCE = _DEFAULT_MAX_EYE_DISTANCE_M * _METRES_TO_SCENE





@dataclass

class CalibrationRuntime:

    """Mutable calibration state loaded from ``calibration.json`` by :func:`load`."""



    preferred_camera_index: int | None = None

    preferred_camera_backend: int | None = None

    render_scene_screen_height: float = DEFAULT_RENDER_SCENE_SCREEN_HEIGHT

    render_nominal_eye_distance: float = DEFAULT_RENDER_NOMINAL_EYE_DISTANCE

    render_min_eye_distance: float = DEFAULT_RENDER_MIN_EYE_DISTANCE

    render_max_eye_distance: float = DEFAULT_RENDER_MAX_EYE_DISTANCE

    screen_width_m: float = DEFAULT_SCREEN_WIDTH_M

    screen_height_m: float = DEFAULT_SCREEN_HEIGHT_M

    mediapipe_pupil_distance_norm: float | None = None

    webcam_offset_x_m: float = DEFAULT_WEBCAM_OFFSET_X_M

    webcam_offset_y_m: float = DEFAULT_WEBCAM_OFFSET_Y_M

    webcam_offset_z_m: float = DEFAULT_WEBCAM_OFFSET_Z_M

    focal_length_m: float = DEFAULT_FOCAL_LENGTH_M

    render_camera_vfov_deg: float = DEFAULT_RENDER_CAMERA_VFOV_DEG
    z_reference_depth_m: float = _DEFAULT_Z_REFERENCE_DEPTH_M


runtime = CalibrationRuntime()





def _float_or(

    payload: dict[str, object],

    key: str,

    default: float,

) -> float:

    value = payload.get(key, default)

    try:

        return float(value)

    except (TypeError, ValueError):

        return float(default)





def _optional_float(payload: dict[str, object], key: str) -> float | None:

    if key not in payload:

        return None

    try:

        return float(payload[key])

    except (TypeError, ValueError):

        return None





def _infer_z_reference_depth_m(payload: dict[str, object]) -> float:
    """Read ``z_reference_depth_m`` or infer from legacy ``render_nominal_eye_distance`` [m]."""
    if "z_reference_depth_m" in payload:
        return _float_or(payload, "z_reference_depth_m", _DEFAULT_Z_REFERENCE_DEPTH_M)
    raw_nom = _float_or(
        payload,
        "render_nominal_eye_distance",
        _DEFAULT_Z_REFERENCE_DEPTH_M,
    )
    if raw_nom < 4.0:
        return float(raw_nom)
    return float(raw_nom) / _METRES_TO_SCENE


def _as_scene_units(raw: float, metres_to_scene: float) -> float:
    """Legacy JSON stored render distances in metres when ``metres_to_scene`` was 25."""
    v = float(raw)
    if float(metres_to_scene) > 1.5 and v < 4.0:
        return v * float(metres_to_scene)
    return v





def build_calibration_payload(

    *,

    screen_width_m: float,

    screen_height_m: float,

    mediapipe_pupil_distance_norm: float,

    webcam_offset_x_m: float,

    webcam_offset_y_m: float,

    webcam_offset_z_m: float,

    focal_length_m: float,

    render_camera_vfov_deg: float,

    z_reference_depth_m: float = _DEFAULT_Z_REFERENCE_DEPTH_M,

    render_min_eye_distance_m: float = _DEFAULT_MIN_EYE_DISTANCE_M,

    render_max_eye_distance_m: float = _DEFAULT_MAX_EYE_DISTANCE_M,

    preferred_camera_index: int | None,

    preferred_camera_backend: int | None,

    created_at_unix_s: float,

    metres_to_scene: float | None = None,

) -> dict[str, object]:

    """Build the JSON object persisted by :func:`calibration_wizard.run_calibration_wizard`."""

    m2s = float(_METRES_TO_SCENE if metres_to_scene is None else metres_to_scene)

    return {

        "screen_width_m": float(screen_width_m),

        "screen_height_m": float(screen_height_m),

        "mediapipe_pupil_distance_norm": float(mediapipe_pupil_distance_norm),

        "webcam_offset_x_m": float(webcam_offset_x_m),

        "webcam_offset_y_m": float(webcam_offset_y_m),

        "webcam_offset_z_m": float(webcam_offset_z_m),

        "focal_length_m": float(focal_length_m),

        "render_camera_vfov_deg": float(render_camera_vfov_deg),
        "z_reference_depth_m": float(z_reference_depth_m),
        "render_scene_screen_height": float(screen_height_m) * m2s,
        "render_nominal_eye_distance": float(z_reference_depth_m) * m2s,

        "render_min_eye_distance": float(render_min_eye_distance_m) * m2s,

        "render_max_eye_distance": float(render_max_eye_distance_m) * m2s,

        "preferred_camera_index": preferred_camera_index,

        "preferred_camera_backend": preferred_camera_backend,

        "created_at_unix_s": float(created_at_unix_s),

    }





def load(path: Path) -> None:

    """Load wizard calibration from JSON; reset to defaults when the file is missing."""

    global runtime

    runtime = CalibrationRuntime()

    if not path.exists():

        return



    try:

        payload = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, json.JSONDecodeError) as exc:

        logger.warning("Failed to load calibration file %s", path, exc_info=exc)

        return



    runtime.z_reference_depth_m = _infer_z_reference_depth_m(payload)
    runtime.render_scene_screen_height = _float_or(
        payload,
        "render_scene_screen_height",
        runtime.render_scene_screen_height,
    )
    runtime.render_nominal_eye_distance = _float_or(
        payload,
        "render_nominal_eye_distance",
        runtime.render_nominal_eye_distance,
    )
    runtime.render_min_eye_distance = _float_or(
        payload,
        "render_min_eye_distance",
        runtime.render_min_eye_distance,
    )
    runtime.render_max_eye_distance = _float_or(
        payload,
        "render_max_eye_distance",
        runtime.render_max_eye_distance,
    )

    runtime.screen_width_m = _float_or(payload, "screen_width_m", runtime.screen_width_m)

    runtime.screen_height_m = _float_or(payload, "screen_height_m", runtime.screen_height_m)

    runtime.webcam_offset_x_m = _float_or(payload, "webcam_offset_x_m", runtime.webcam_offset_x_m)

    runtime.webcam_offset_y_m = _float_or(payload, "webcam_offset_y_m", runtime.webcam_offset_y_m)

    runtime.webcam_offset_z_m = _float_or(payload, "webcam_offset_z_m", runtime.webcam_offset_z_m)

    runtime.focal_length_m = _float_or(payload, "focal_length_m", runtime.focal_length_m)

    runtime.render_camera_vfov_deg = _float_or(

        payload,

        "render_camera_vfov_deg",

        runtime.render_camera_vfov_deg,

    )

    ipd = _optional_float(payload, "mediapipe_pupil_distance_norm")

    if ipd is not None and ipd > 0.0:

        runtime.mediapipe_pupil_distance_norm = ipd



    camera_index = payload.get("preferred_camera_index", runtime.preferred_camera_index)

    camera_backend = payload.get("preferred_camera_backend", runtime.preferred_camera_backend)

    runtime.preferred_camera_index = int(camera_index) if camera_index is not None else None

    runtime.preferred_camera_backend = int(camera_backend) if camera_backend is not None else None





def apply_runtime_to_config_globals() -> None:

    """

    Copy :data:`runtime` into ``config`` module globals (scene layout + camera geometry).



    Called from :func:`config.reload_calibration` after :func:`load`.

    """

    import config as cfg



    m2s = float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)

    rt = runtime



    cfg.SCREEN_WIDTH_M = float(rt.screen_width_m)

    cfg.SCREEN_HEIGHT_M = float(rt.screen_height_m)

    cfg.FOCAL_LENGTH_M = float(rt.focal_length_m)

    cfg.RENDER_CAMERA_VFOV = float(rt.render_camera_vfov_deg)

    cfg.WEBCAM_OFFSET_X = float(rt.webcam_offset_x_m)

    cfg.WEBCAM_OFFSET_Y = float(rt.webcam_offset_y_m)

    cfg.WEBCAM_OFFSET_Z = float(rt.webcam_offset_z_m)

    cfg.PREFERRED_CAMERA_INDEX = rt.preferred_camera_index

    cfg.PREFERRED_CAMERA_BACKEND = rt.preferred_camera_backend

    if rt.mediapipe_pupil_distance_norm is not None:

        cfg.MEDIAPIPE_PUPIL_DISTANCE = float(rt.mediapipe_pupil_distance_norm)



    cfg.Z_REFERENCE_DEPTH = float(rt.z_reference_depth_m)
    cfg.RENDER_MIN_EYE_DISTANCE_M = _as_scene_units(rt.render_min_eye_distance, m2s) / m2s
    cfg.RENDER_MAX_EYE_DISTANCE_M = _as_scene_units(rt.render_max_eye_distance, m2s) / m2s


