"""
Exponential moving average smoothing for MediaPipe pose and pupil distance (IPD).
"""
import numpy as np

import config as cfg

_s_mediapipe_pose: np.ndarray | None = None
_s_mediapipe_pupil_distance: float | None = None


def smooth_mediapipe_pose(pos: np.ndarray | None) -> np.ndarray | None:
    """Exponential moving average on raw MediaPipe ``(x, y, z)`` using ``TRACKING_EMA_ALPHA_*``."""
    global _s_mediapipe_pose
    if pos is None:
        _s_mediapipe_pose = None
        return None
    if _s_mediapipe_pose is None:
        _s_mediapipe_pose = pos.copy()
        return _s_mediapipe_pose
    alpha_x, alpha_y, alpha_z = cfg.TRACKING_EMA_ALPHA_X, cfg.TRACKING_EMA_ALPHA_Y, cfg.TRACKING_EMA_ALPHA_Z
    _s_mediapipe_pose[0] = alpha_x * pos[0] + (1 - alpha_x) * _s_mediapipe_pose[0]
    _s_mediapipe_pose[1] = alpha_y * pos[1] + (1 - alpha_y) * _s_mediapipe_pose[1]
    _s_mediapipe_pose[2] = alpha_z * pos[2] + (1 - alpha_z) * _s_mediapipe_pose[2]
    return _s_mediapipe_pose


def smooth_mediapipe_pupil_distance(d: float | None) -> float | None:
    """EMA on normalized inter-pupil distance from MediaPipe."""
    global _s_mediapipe_pupil_distance
    if d is None:
        _s_mediapipe_pupil_distance = None
        return None
    if _s_mediapipe_pupil_distance is None:
        _s_mediapipe_pupil_distance = d
        return _s_mediapipe_pupil_distance
    alpha = cfg.TRACKING_EMA_ALPHA_IPD
    _s_mediapipe_pupil_distance = alpha * d + (1 - alpha) * _s_mediapipe_pupil_distance
    return _s_mediapipe_pupil_distance


def apply_smoothed_tracking(
    pos: np.ndarray | None,
    pupil_distance: float | None,
) -> np.ndarray | None:
    """EMA on pose + IPD, then write smoothed IPD to config once per frame."""
    pos = smooth_mediapipe_pose(pos)
    ipd = smooth_mediapipe_pupil_distance(pupil_distance)
    cfg.MEDIAPIPE_PUPIL_DISTANCE = ipd
    cfg.sync_tracking_scale()
    return pos
