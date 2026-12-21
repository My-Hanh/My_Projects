"""Send Panda3D camera positions over UDP (``x,y,z`` ASCII, Unity-compatible)."""

from __future__ import annotations

import atexit
import logging
import os
import socket
from typing import Sequence

logger = logging.getLogger(__name__)

HOST = os.getenv("TRACKING_UDP_HOST", "127.0.0.1")
PORT = int(os.getenv("TRACKING_UDP_PORT", "1337"))
RECV_TIMEOUT_SEC = 2.0

_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def _close_socket() -> None:
    try:
        _sock.close()
    except OSError:
        pass


atexit.register(_close_socket)


def format_position(x: float, y: float, z: float) -> bytes:
    """Encode a 3D position as ``x,y,z`` (invariant culture)."""
    return f"{float(x):.6f},{float(y):.6f},{float(z):.6f}".encode("ascii")


def format_camera_position(x: float, y: float, z: float) -> bytes:
    """Encode Panda3D camera position as ``x,y,z`` (invariant culture)."""
    return format_position(x, y, z)


def format_camera_position_from(pos: Sequence[float]) -> bytes:
    return format_camera_position(float(pos[0]), float(pos[1]), float(pos[2]))


def send_position(x: float, y: float, z: float) -> None:
    """Send a 3D position to the configured UDP host."""
    try:
        _sock.sendto(format_position(x, y, z), (HOST, PORT))
    except OSError as exc:
        logger.warning("Failed to send position to %s:%s", HOST, PORT, exc_info=exc)


def send_real_world_position(x: float, y: float, z: float) -> None:
    """Send OpenCV world coordinates [m] (+X left, +Y down, +Z toward viewer)."""
    send_position(x, y, z)


def send_camera_position(x: float, y: float, z: float) -> None:
    """Send Panda3D camera coordinates to the configured UDP host."""
    send_position(x, y, z)


def send_camera_position_from(pos: Sequence[float]) -> None:
    send_camera_position(float(pos[0]), float(pos[1]), float(pos[2]))


def send_camera_position_and_receive(
    x: float, y: float, z: float, *, timeout_sec: float = RECV_TIMEOUT_SEC
) -> tuple[bytes, tuple[str, int] | None]:
    """Send position and wait for an optional echo reply (e.g. Unity ``echoPayload``)."""
    message = format_camera_position(x, y, z)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(message, (HOST, PORT))
        sock.settimeout(timeout_sec)
        try:
            return sock.recvfrom(4096)
        except socket.timeout:
            return b"", None
    finally:
        sock.close()


def close() -> None:
    _close_socket()


if __name__ == "__main__":
    # Example Panda3D eye position (scene units); run main.py for live tracking data.
    x, y, z = 0.12, 1.85, 0.04
    payload = format_camera_position(x, y, z)
    print(f"sending {len(payload)} bytes to {HOST}:{PORT} -> {payload!r}")
    reply, addr = send_camera_position_and_receive(x, y, z)
    if addr is None:
        print("no reply (is the server running?)")
    else:
        print(f"reply from {addr}: {reply!r}")
