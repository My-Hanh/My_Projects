"""Webcam enumeration and capture for the calibration wizard and main loop."""
import logging
import time
import cv2
from cv2_enumerate_cameras import enumerate_cameras
from cv2_enumerate_cameras.camera_info import CameraInfo
import mediapipe as mp

logger = logging.getLogger(__name__)


def _can_read_frame(cap: cv2.VideoCapture, attempts: int = 10, sleep_s: float = 0.03) -> bool:
    """Return True when the capture produces at least one frame."""
    for _ in range(max(1, attempts)):
        ok, _ = cap.read()
        if ok:
            return True
        if sleep_s > 0:
            time.sleep(sleep_s)
    return False


def _open_camera_candidate(
    index: int,
    backend: int | None,
    read_attempts: int,
    read_sleep_s: float,
) -> cv2.VideoCapture | None:
    """Open and validate one camera candidate; return None on failure."""
    if backend is None:
        cap = cv2.VideoCapture(index)
    else:
        cap = cv2.VideoCapture(index, backend)

    if not cap.isOpened():
        cap.release()
        return None
    if not _can_read_frame(cap, attempts=read_attempts, sleep_s=read_sleep_s):
        cap.release()
        return None
    return cap


def _decoded_index_candidates(index: int) -> list[tuple[int, int]]:
    """
    Decode backend-encoded indices returned by some camera enumerators.

    Example: 1400 can mean device index 0 on CAP_MSMF (1400 + 0),
    and 700 can mean device index 0 on CAP_DSHOW (700 + 0).
    """
    decoded: list[tuple[int, int]] = []
    for backend in (int(cv2.CAP_DSHOW), int(cv2.CAP_MSMF)):
        device_idx = int(index) - backend
        if 0 <= device_idx <= 32:
            decoded.append((device_idx, backend))
    return decoded


def to_string(camera: CameraInfo | cv2.VideoCapture, verbose: bool = True) -> str:
    """Formats a CameraInfo or VideoCapture object into a human-readable string for logging or display purposes.
    :param verbose: If True, includes detailed information about the camera (index, name, backend). If False, only provides the name.
    :param camera: A CameraInfo or VideoCapture object to be formatted.
    :return: A string representation of the camera information, formatted according to the verbosity level. For CameraInfo, it includes index, name, and optionally backend. For VideoCapture, it indicates whether the camera is opened.
    """

    if isinstance(camera, CameraInfo):
        if verbose:
            return str(camera)
        else:
            return f"Camera: {camera.name}"
    elif isinstance(camera, cv2.VideoCapture):
        if verbose:
            return f"VideoCapture object (Opened: {camera.isOpened()}, Backend: {camera.getBackendName()})"
        else:
            return f"VideoCapture object (Opened: {camera.isOpened()})"
    else:
        raise TypeError("Unsupported camera type for formatting.")


def list_cameras(test_access=True) -> list[CameraInfo]:
    """Return ``CameraInfo`` entries; optionally probe open/read for each device."""

    cameras = enumerate_cameras()
    if not cameras:
        logger.warning(f"No cameras found. Cameras not opened.")
        return []

    logger.debug(f"Found {len(cameras)} camera(s): {[to_string(cam) for cam in cameras]}")

    if test_access:
        logger.debug("Testing camera access...")
        for cam in cameras:
            try:
                cap = open_camera(cam)
                cap.release()
                logger.debug(f"Camera {cam} is accessible.")
            except IOError as e:
                logger.warning(f"Camera {cam} is not accessible: {e}")
                cameras.remove(cam)

    logger.info(f"Available cameras: {[to_string(cam) for cam in cameras]}")
    return cameras


def open_camera(camera_info: CameraInfo) -> cv2.VideoCapture:
    """Opens a camera using the provided camera information. Returns the VideoCapture object.
    :param camera_info: A CameraInfo object containing the index and backend information for the camera to be opened.
    :return: A VideoCapture object representing the opened camera.
    :raises IOError: If the camera cannot be opened with the provided information.
    """

    return open_camera_index(camera_info.index, camera_info.backend)


def open_camera_index(index: int, backend: int | None = None, quick: bool = False) -> cv2.VideoCapture:
    """Open camera by index with backend fallbacks and frame validation.

    quick=True reduces retries for faster UX (used by calibration wizard).
    """
    attempts: list[tuple[int, int | None]] = []
    if backend is not None and int(backend) != 0:
        attempts.append((int(index), int(backend)))

    # Always try decoded backend/index pairs because some enumerators encode
    # index as backend + device_id (e.g. 1400, 701).
    attempts.extend((idx, b) for idx, b in _decoded_index_candidates(int(index)))

    # Generic fallbacks.
    if quick:
        attempts.extend(
            [
                (int(index), None),
                (int(index), int(cv2.CAP_DSHOW)),
                (int(index), int(cv2.CAP_MSMF)),
            ]
        )
        # Wizard startup should still be fast, but many webcams need a short
        # warm-up before the first readable frame appears.
        read_attempts = 8
        read_sleep_s = 0.02
    else:
        attempts.extend(
            [
                (int(index), None),
                (int(index), int(cv2.CAP_DSHOW)),
                (int(index), int(cv2.CAP_MSMF)),
            ]
        )
        # Also try decoded variants in robust mode even when backend is set.
        attempts.extend((idx, b) for idx, b in _decoded_index_candidates(int(index)))
        read_attempts = 10
        read_sleep_s = 0.03

    # Preserve order and remove duplicates.
    seen: set[tuple[int, int | None]] = set()
    ordered_attempts: list[tuple[int, int | None]] = []
    for attempt in attempts:
        if attempt in seen:
            continue
        seen.add(attempt)
        ordered_attempts.append(attempt)

    for attempt_index, attempt_backend in ordered_attempts:
        cap = _open_camera_candidate(
            index=attempt_index,
            backend=attempt_backend,
            read_attempts=read_attempts,
            read_sleep_s=read_sleep_s,
        )
        if cap is None:
            logger.debug(
                "Camera open attempt failed (index=%s, backend=%s).",
                attempt_index,
                "default" if attempt_backend is None else attempt_backend,
            )
            continue
        logger.info(
            "Opened camera by index=%s%s.",
            attempt_index,
            "" if attempt_backend is None else f", backend={attempt_backend}",
        )
        return cap

    backend_msg = f" requested_backend={backend}" if backend is not None else ""
    raise IOError(f"Cannot open camera index={index}.{backend_msg}")


def read_frame(cap: cv2.VideoCapture, gray: bool = False) -> cv2.Mat:
    """Reads a single frame from the provided VideoCapture object. Optionally converts the frame to grayscale.
    :param cap: A VideoCapture object representing the opened camera from which to read a frame.
    :param gray: Whether to convert the captured frame to grayscale.
    :return: The captured frame as a numpy array.
    :raises IOError: If reading from the camera fails.
    """

    if not cap.isOpened():
        logger.error(f"Attempted to read from camera {cap} which is not opened.")
        raise IOError("Camera is not opened. Cannot read frame.")

    ret, frame = cap.read()
    if not ret:
        raise IOError("Failed to read frame from camera.")
    if gray:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    return frame


def parse_frame(frame: cv2.Mat) -> mp.Image:
    """Converts an OpenCV frame to a MediaPipe Image format.
    :param frame: A numpy array representing the video frame captured by OpenCV, typically in BGR color format.
    :return: A MediaPipe Image object containing the frame data in RGB format, suitable for processing with MediaPipe's vision tasks.
    """

    if frame.ndim == 2:
        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB)
    elif frame.ndim == 3 and frame.shape[2] == 3:
        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    else:
        raise ValueError("Unsupported frame format. Expected grayscale or BGR image.")
    mp_image = mp.Image(
        image_format=mp.ImageFormat.SRGB,
        data=frame_rgb
    )
    return mp_image


def release_camera(cap: cv2.VideoCapture) -> None:
    """Releases the provided VideoCapture object, freeing the camera resource.
    :param cap: A VideoCapture object representing the opened camera to be released.
    """

    cap.release()
    logger.info("Camera released.")
