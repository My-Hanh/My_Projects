"""MediaPipe face tracking, lateral pose, and optional UDP export for Unity.

Landmark indices follow the MediaPipe Face Landmarker model (478 points); only eye regions are used.
"""
import logging
import math
from typing import Any

import mediapipe as mp
import numpy as np
from numpy import dtype, float64, ndarray

import config as cfg
from udp_client import send_real_world_position

logger = logging.getLogger(__name__)

# Eye landmark index lists (MediaPipe Face Landmarker).
LEFT_EYE = [362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398]
RIGHT_EYE = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
LEFT_IRIS = 468
RIGHT_IRIS = 473
EYES = LEFT_EYE + RIGHT_EYE

BaseOptions = mp.tasks.BaseOptions
FaceLandmarker = mp.tasks.vision.FaceLandmarker
FaceLandmarkerOptions = mp.tasks.vision.FaceLandmarkerOptions
RunningMode = mp.tasks.vision.RunningMode

options = FaceLandmarkerOptions(
    base_options=BaseOptions(model_asset_path=cfg.MODEL_PATH),
    running_mode=RunningMode.VIDEO,
    num_faces=cfg.MAX_FACES,
    min_face_detection_confidence=0.5,
    min_face_presence_confidence=0.5,
    min_tracking_confidence=0.5,
)


def initialize_landmarker() -> FaceLandmarker:
    """Initialises and returns a MediaPipe FaceLandmarker instance with the specified options.
    :return: An initialised FaceLandmarker instance ready for use in video processing.
    """

    try:
        landmarker = FaceLandmarker.create_from_options(options)
        logger.info("FaceLandmarker initialized successfully.")
        return landmarker
    except Exception as e:
        logger.critical("Error initializing FaceLandmarker", exc_info=e)
        raise RuntimeError(f"Failed to initialize FaceLandmarker: {e}") from e


def pupil_distance_2d_norm(face: Any) -> float:
    """Relative interpupillary distance from iris centers (x,y in [0,1])."""
    left = face[LEFT_IRIS]
    right = face[RIGHT_IRIS]
    return math.hypot(left.x - right.x, left.y - right.y)


def track_eyes(
    frame: mp.Image,
    landmarker: FaceLandmarker,
    timestamp: int,
    only_eyes: bool = True,
) -> tuple[ndarray[tuple[Any, ...], dtype[float64]] | None, float | None]:
    """
    Median eye (x,y,z) in MediaPipe image space (x,y in [0,1]) and raw iris IPD.

    Returns ``(None, None)`` when no face is detected. IPD / scale are not written to
    :mod:`config` here — apply smoothing and :func:`config.sync_tracking_scale` once
    per frame in the main loop.
    """

    results = landmarker.detect_for_video(frame, timestamp)

    if results.face_landmarks:
        for face in results.face_landmarks:
            try:
                pupil_distance = pupil_distance_2d_norm(face)
            except (IndexError, AttributeError, TypeError):
                pupil_distance = None
            eye_coords = (
                [(face[i].x, face[i].y, face[i].z) for i in EYES]
                if only_eyes
                else [(lm.x, lm.y, lm.z) for lm in face]
            )
            median = np.median(eye_coords, axis=0)
            logger.debug(
                "Eyes median: %s, pupil_distance_2d: %s",
                median,
                pupil_distance,
            )
            return median, pupil_distance

    return None, None


def lateral_pose_from_tracker(pos: ndarray[tuple[Any, ...], dtype[float64]]) -> ndarray[tuple[Any, ...], dtype[float64]]:
    """
    Lateral offsets for renderer / debug trajectory: centre image x,y from [0,1] to [-1, 1].

    Formula: `(coord - 0.5) * 2`.  z is unchanged (MediaPipe depth is model-relative).
    """
    return np.array(
        [
            (float(pos[0]) - 0.5) * 2.0,  # lateral x center of the image to [-1, 1]
            (float(pos[1]) - 0.5) * 2.0,  # lateral y center of the image to [-1, 1]    
            float(pos[2]),  # z is unchanged (MediaPipe depth is model-relative)
        ],
        dtype=np.float64,
    )


def send_real_world_udp(real_world_m: tuple[float, float, float]) -> None:
    """
    Send OpenCV world coordinates [m] to Unity over UDP (``x,y,z`` ASCII).

    Frame: +X left, +Y down, +Z toward viewer — from
    :func:`coords_transformation.compute_screen_to_world_coords`.
    """
    send_real_world_position(float(real_world_m[0]), float(real_world_m[1]), float(real_world_m[2]))
