"""
Application defaults and scene tuning.

Camera geometry (focal length, FOV, webcam offset, screen size, eye distance) is loaded
from ``calibration.json`` via :func:`reload_calibration` on import.

Scene assets (window GLTF, landscape GLTF) and tracking modes are defined here; see
``README.md`` for the full data-flow diagram.
"""

import logging
from pathlib import Path

from calibration_runtime import (
    DEFAULT_FOCAL_LENGTH_M,
    DEFAULT_RENDER_CAMERA_VFOV_DEG,
    DEFAULT_SCREEN_HEIGHT_M,
    DEFAULT_SCREEN_WIDTH_M,
    DEFAULT_WEBCAM_OFFSET_X_M,
    DEFAULT_WEBCAM_OFFSET_Y_M,
    DEFAULT_WEBCAM_OFFSET_Z_M,
    apply_runtime_to_config_globals,
    load as load_calibration_runtime,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------
# Camera parameters (always from calibration.json via reload_calibration)
# ------------------------------------------------------------
# Initial placeholders = calibration_runtime defaults; overwritten on import/reload.
# Webcam position vs display centre (OpenCV world: +X links, +Y unten, +Z aus Screen).
# Positive WEBCAM_OFFSET_X = webcam left of centre; Y = above centre; Z = toward viewer.
FOCAL_LENGTH_M: float = DEFAULT_FOCAL_LENGTH_M
RENDER_CAMERA_VFOV: float = DEFAULT_RENDER_CAMERA_VFOV_DEG
WEBCAM_OFFSET_X: float = DEFAULT_WEBCAM_OFFSET_X_M
WEBCAM_OFFSET_Y: float = DEFAULT_WEBCAM_OFFSET_Y_M
WEBCAM_OFFSET_Z: float = DEFAULT_WEBCAM_OFFSET_Z_M

# ------------------------------------------------------------
# tracking tuning (defaults; some values synced from calibration.json)
# ------------------------------------------------------------

# Reference eye depth Z_ref [m] at the calibrated neutral pose → nominal Panda distance via m2s.
Z_REFERENCE_DEPTH = 0.30

# True (default): pinhole unprojection + IPD depth → Panda3D eye offset.
# False: map lateral pose [-1,1] directly via coords_transformation.lateral_pose_to_panda_eye_offset.
RENDER_USE_IMAGE_TO_WORLD_CAMERA = True

# Metres → Panda3D scene units (tracking depth / parallax). GLTF layout uses scene units below.
METRES_TO_PANDA3D_SCENE_UNITS = 5.0

# Real interpupillary distance [m] (IPD_real); used for SCALE_FACTOR / debug, not absolute depth.
REAL_PUPIL_DISTANCE = 0.065
# Normalized 2D iris IPD in [0, 1]; set each frame from MediaPipe (tracking.pupil_distance_2d_norm).
MEDIAPIPE_PUPIL_DISTANCE: float | None = None
SCALE_FACTOR: float | None = None

# True (default): off-axis frustum tied to virtual screen corners (head-coupled window).
# False: symmetric perspective from RENDER_CAMERA_VFOV (camera still follows tracking).
ASYMMETRIC_VIEW_FRUSTUM_ENABLED = False
# Off-axis frustum clip planes; also used as near/far when ASYMMETRIC_VIEW_FRUSTUM_ENABLED is False.
ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_NEAR_PLANE = 0.01
ASYMMETRIC_VIEW_FRUSTUM_PROJECTION_FAR_PLANE = 1000.0

# ------------------------------------------------------------
# Model paths and calibration
# ------------------------------------------------------------
MODEL_PATH = str((Path(__file__).resolve().parent / "face_landmarker.task").resolve())
CALIBRATION_PATH = (Path(__file__).resolve().parent / "calibration.json").resolve()
MAX_FACES = 1
WINDOW_NAME = "Tracking-Debug"
AUTO_START_CALIBRATION_WIZARD = True
FORCE_CAMERA_INDEX: int | None = None
FORCE_CAMERA_BACKEND: int | None = None
# From calibration.json (wizard); used when FORCE_CAMERA_INDEX is None.
PREFERRED_CAMERA_INDEX: int | None = None
PREFERRED_CAMERA_BACKEND: int | None = None

# Calibrated at runtime via reload_calibration() (defaults from calibration_runtime).
SCREEN_WIDTH_M: float = DEFAULT_SCREEN_WIDTH_M
SCREEN_HEIGHT_M: float = DEFAULT_SCREEN_HEIGHT_M
# Eye-distance clamp [m]; scene units via metres_to_scene() where needed.
RENDER_MIN_EYE_DISTANCE_M = 0.129
RENDER_MAX_EYE_DISTANCE_M = 0.686


# ------------------------------------------------------------
# GLTF scene assets (paths relative to src/)
# ------------------------------------------------------------
RENDER_MODEL_PATH = "window_frame/window.glb"
RENDER_LANDSCAPE_MODEL_PATH = "tree_mountain_terrain/free_mountain_terrain_rock_and_tree.glb"

# False: no window GLTF (e.g. window_frame/window.glb); landscape-only view.
RENDER_WINDOW_FRAME_ENABLED = True

# 3D placement (scene units). Panda: +X right, +Z up; camera HPR(0,0,0) looks −Y.
# Fensterrahmen: Zielposition in der Welt bei neutraler Kopfhaltung; wird kamera-lokal
# abgelegt, damit der Rahmen am Eye Point fix bleibt (kein Parallax mit der Landschaft).
# Screen plane Y = RENDER_SCREEN_PLANE_Y; eye ≈ screen Y + Z_REFERENCE_DEPTH.
RENDER_MODEL_POS = (0.0, 8.0, 0.0)
RENDER_MODEL_HPR = (0.0, 0.0, 0.0)
RENDER_MODEL_SCALE = 0.08


# Beyond the window along −Y (~40 units past screen Y=6); not +Y (that is behind the eye).
RENDER_LANDSCAPE_POS = (0.0, 40.0, -2.0)
RENDER_LANDSCAPE_HPR = (90.0, 0.0, 0.0)
RENDER_LANDSCAPE_SCALE = 0.8

# Panda world XYZ helper (toggle c/C); world origin in Panda scene units.
RENDER_WORLD_COORDINATE_ORIGIN = (0.0, 0.0, 0.0)
# Arrow length factor (smaller = shorter axes).
RENDER_WORLD_COORDINATE_AXIS_SCALE = 0.2


# EMA smoothing in the main loop (smaller alpha = smoother, more lag).
TRACKING_EMA_ALPHA_X = 0.2
TRACKING_EMA_ALPHA_Y = 0.2
TRACKING_EMA_ALPHA_Z = 0.12
TRACKING_EMA_ALPHA_IPD = 0.08

# Panda: +X right, +Z up, camera looks −Y. +Y points from the screen toward the eye (depth axis).
# Off-axis frustum uses this Y; defaults to RENDER_MODEL_POS[1] when RENDER_SCREEN_PLANE_Y is unset.
RENDER_SCREEN_PLANE_Y = 0
# ------------------------------------------------------------


def metres_to_scene(metres: float) -> float:
    """Convert a physical distance [m] to Panda3D scene units."""
    return float(metres) * float(METRES_TO_PANDA3D_SCENE_UNITS)


def sync_tracking_scale() -> None:
    """Derive ``SCALE_FACTOR`` from the latest MediaPipe pupil distance (lateral / debug)."""
    global SCALE_FACTOR
    if MEDIAPIPE_PUPIL_DISTANCE is None:
        SCALE_FACTOR = None
        return
    SCALE_FACTOR = REAL_PUPIL_DISTANCE / MEDIAPIPE_PUPIL_DISTANCE


def reload_calibration() -> None:
    """Reload calibration.json into :mod:`calibration_runtime` and sync ``config`` module globals."""
    if not CALIBRATION_PATH.exists():
        logger.warning(
            "calibration.json not found at %s — camera parameters use built-in defaults. "
            "Run the calibration wizard to calibrate.",
            CALIBRATION_PATH,
        )

    load_calibration_runtime(CALIBRATION_PATH)
    apply_runtime_to_config_globals()

    sync_tracking_scale()


reload_calibration()

