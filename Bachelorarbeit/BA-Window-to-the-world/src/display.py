"""
OpenCV HighGUI helpers and Panda3D/OpenCV window layout.

Letterboxes frames with :func:`resizing_without_distortion`, queries monitor geometry via wx
(work area excludes the taskbar on Windows), and tiles or fullscreen-positions the debug
dashboard beside the Panda3D renderer (Win32 placement helpers on Windows).
"""
import ctypes
import logging
import time

import cv2
import numpy as np
import wx
from panda3d.core import WindowProperties

import config as cfg
import debug_tool
from panda3D_renderer import Renderer

logger = logging.getLogger(__name__)

wx_app_object = wx.App()
_last_valid_window_size: tuple[int, int] = (1280, 720)


def resizing_without_distortion(image: cv2.Mat, window_width: int, window_height: int):
    """Scale ``image`` to fit inside the window, letterboxed on a black canvas (aspect preserved)."""

    h, w = image.shape[:2]

    scale = min(window_width / w, window_height / h)
    new_w = int(w * scale)
    new_h = int(h * scale)

    resized = cv2.resize(image, (new_w, new_h))

    if resized.ndim == 2:
        canvas = np.zeros((window_height, window_width), dtype=np.uint8)
    else:
        canvas = np.zeros((window_height, window_width, resized.shape[2]), dtype=np.uint8)

    x_offset = (window_width - new_w) // 2
    y_offset = (window_height - new_h) // 2

    canvas[y_offset:y_offset + new_h, x_offset:x_offset + new_w] = resized

    return canvas


def get_display_window_size(window_name: str = cfg.WINDOW_NAME) -> tuple[int, int]:
    """Return (width, height) from OpenCV, or the last known size / (1280, 720) on failure."""

    global _last_valid_window_size

    try:
        _, _, window_width, window_height = cv2.getWindowImageRect(window_name)
        if window_width > 0 and window_height > 0:
            _last_valid_window_size = (window_width, window_height)
            return _last_valid_window_size
    except Exception as e:
        logger.error("Error getting display window size", exc_info=e)

    return _last_valid_window_size


def get_screen_size() -> tuple[int, int]:
    """Primary display size via wx, or (1920, 1080) if wx fails."""

    try:
        screen_width, screen_height = wx.GetDisplaySize()
        return screen_width, screen_height
    except Exception as e:
        logger.error(f"Error getting screen size", exc_info=e)
        return 1920, 1080


def _wx_screen_geometry_from_point(px: int, py: int) -> tuple[int, int, int, int]:
    """Full monitor rectangle ``(x, y, width, height)`` for the display containing ``(px, py)``."""
    display_index = wx.Display.GetFromPoint((int(px), int(py)))
    if display_index == wx.NOT_FOUND:
        display_index = 0
    geometry = wx.Display(display_index).GetGeometry()
    return int(geometry.x), int(geometry.y), int(geometry.width), int(geometry.height)


def get_work_area_for_monitor_point(px: int, py: int) -> tuple[int, int, int, int]:
    """Return the usable (work) area for the monitor containing *(px, py)* in screen pixels.

    On Windows this typically excludes the taskbar so tiled windows do not extend past
    the visible desktop edge.
    """
    try:
        display_index = wx.Display.GetFromPoint((int(px), int(py)))
        if display_index == wx.NOT_FOUND:
            display_index = 0
        r = wx.Display(int(display_index)).GetClientArea()
        rw, rh = int(r.width), int(r.height)
        if rw > 0 and rh > 0:
            return int(r.x), int(r.y), rw, rh
    except Exception as e:
        logger.debug("get_work_area_for_monitor_point failed", exc_info=e)
    return _wx_screen_geometry_from_point(px, py)


def get_screen_geometry_for_window(
    window_name: str = cfg.WINDOW_NAME,
    *,
    fallback_probe_xy: tuple[int, int] | None = None,
) -> tuple[int, int, int, int]:
    """Monitor (x, y, w, h) for the display hosting the OpenCV window.

    If the window is missing (e.g. fullscreen without debug), use ``fallback_probe_xy``
    in screen pixels (e.g. Panda3D window centre) to pick a monitor.
    """

    try:
        win_x, win_y, win_w, win_h = cv2.getWindowImageRect(window_name)
        if win_w <= 0 or win_h <= 0:
            raise ValueError("OpenCV window has non-positive size")
        probe_x = int(win_x + max(win_w, 1) / 2)
        probe_y = int(win_y + max(win_h, 1) / 2)
        return _wx_screen_geometry_from_point(probe_x, probe_y)
    except (cv2.error, ValueError) as e:
        logger.debug(
            "OpenCV window %r unavailable for monitor lookup (%s); using fallback.",
            window_name,
            e,
        )
    except Exception as e:
        logger.error("Unexpected error reading OpenCV window geometry", exc_info=e)

    if fallback_probe_xy is not None:
        try:
            return _wx_screen_geometry_from_point(fallback_probe_xy[0], fallback_probe_xy[1])
        except Exception as e:
            logger.debug("wx geometry from fallback_probe_xy failed: %s", e, exc_info=True)

    try:
        primary_geometry = wx.Display(0).GetGeometry()
        return (
            int(primary_geometry.x),
            int(primary_geometry.y),
            int(primary_geometry.width),
            int(primary_geometry.height),
        )
    except Exception as e:
        logger.error("Error getting primary screen geometry", exc_info=e)
        return 0, 0, 1920, 1080


def show_frame(frame, window_name: str = cfg.WINDOW_NAME) -> None:
    """Letterbox ``frame`` into ``window_name`` via :func:`resizing_without_distortion`."""

    if frame is None:
        logger.warning("Received None frame to display.")
        return

    window_width, window_height = get_display_window_size(window_name)

    try:
        canvas = resizing_without_distortion(frame, window_width, window_height)
        cv2.imshow(window_name, canvas)
    except Exception as e:
        logger.error(f"Error displaying frame", exc_info=e)


def close_display_window(window_name: str = cfg.WINDOW_NAME) -> None:
    """Destroy the named HighGUI window."""

    try:
        cv2.destroyWindow(window_name)
    except Exception as e:
        logger.error(f"Error closing display window", exc_info=e)


def create_display_window(window_name: str = cfg.WINDOW_NAME, fullscreen: bool = True) -> None:
    """Create the OpenCV HighGUI window used for the debug dashboard (``cfg.WINDOW_NAME``)."""

    try:
        cv2.namedWindow(window_name, cv2.WINDOW_FULLSCREEN if fullscreen else cv2.WINDOW_NORMAL)
        cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN,
                              cv2.WINDOW_FULLSCREEN if fullscreen else cv2.WINDOW_NORMAL)
    except Exception as e:
        logger.error(f"Error creating display window", exc_info=e)


# -----------------------------------------------------------------------------
# Panda3D + OpenCV window layout, fullscreen, Win32 placement
# -----------------------------------------------------------------------------


def _panda_window_center_screen_xy(renderer: Renderer) -> tuple[int, int] | None:
    """Screen-space center of the Panda3D framebuffer (for wx monitor lookup when OpenCV is closed)."""
    try:
        win = renderer.win
        if win is None or not win.hasSize():
            return None
        return (
            int(win.getXOrigin() + max(win.getXSize(), 1) // 2),
            int(win.getYOrigin() + max(win.getYSize(), 1) // 2),
        )
    except Exception:
        return None


def _monitor_geometry(renderer: Renderer) -> tuple[int, int, int, int]:
    """Monitor ``(x, y, width, height)`` for tiling debug + Panda3D windows."""
    probe = _panda_window_center_screen_xy(renderer)
    return get_screen_geometry_for_window(cfg.WINDOW_NAME, fallback_probe_xy=probe)


def _calibrated_screen_aspect_wh() -> float:
    """Width/height of the virtual monitor (must match off-axis film aspect)."""
    return float(cfg.SCREEN_WIDTH_M) / max(float(cfg.SCREEN_HEIGHT_M), 1e-6)


def _fit_size_to_aspect(max_w: int, max_h: int, aspect_wh: float) -> tuple[int, int]:
    """Largest integer size that fits in *max_w*×*max_h* without changing aspect."""
    max_w = max(1, int(max_w))
    max_h = max(1, int(max_h))
    aspect_wh = max(float(aspect_wh), 1e-6)
    if max_w / max_h > aspect_wh:
        return int(max_h * aspect_wh), max_h
    return max_w, int(max_w / aspect_wh)


def _work_area_side_by_side_layout(renderer: Renderer) -> tuple[int, int, int, int, int, int]:
    """Pixel geometry for tiling: (debug_x, debug_y, debug_w, debug_h, panda_w, panda_h)."""
    sx, sy, sw, sh = _monitor_geometry(renderer)
    cx, cy = int(sx + max(sw, 1) // 2), int(sy + max(sh, 1) // 2)
    wx0, wy0, ww, wh = get_work_area_for_monitor_point(cx, cy)
    m = int(debug_tool.DEBUG_LAYOUT_MARGIN_PX)
    wx0 += m
    wy0 += m
    ww = max(320, ww - 2 * m)
    wh = max(260, wh - 2 * m)

    debug_w = max(200, min(ww - 220, int(ww * float(debug_tool.DEBUG_WINDOW_WIDTH_RATIO))))
    avail_panda_w = max(220, ww - debug_w)
    if debug_w + avail_panda_w > ww:
        shrink = debug_w + avail_panda_w - ww
        debug_w = max(200, debug_w - shrink)
        avail_panda_w = max(220, ww - debug_w)

    inner_h = max(200, wh - debug_tool.OPENCV_WINDOW_CHROME_H)
    panda_w, panda_h = _fit_size_to_aspect(avail_panda_w, inner_h, _calibrated_screen_aspect_wh())
    return wx0, wy0, int(debug_w), int(inner_h), int(panda_w), int(panda_h)


def configure_side_by_side_windows(renderer: Renderer) -> None:
    """Place OpenCV and Panda3D windows side by side on one monitor."""
    dbg_x, dbg_y, debug_w, dbg_h, panda_w, panda_h = _work_area_side_by_side_layout(renderer)

    cv2.resizeWindow(cfg.WINDOW_NAME, debug_w, dbg_h)
    cv2.moveWindow(cfg.WINDOW_NAME, dbg_x, dbg_y)

    # Win32 often needs repeated property + native SetWindowPos updates when exiting fullscreen.
    for _ in range(3):
        clear_fullscreen = WindowProperties()
        clear_fullscreen.setFullscreen(False)
        clear_fullscreen.setUndecorated(False)
        clear_fullscreen.setForeground(True)
        renderer.win.requestProperties(clear_fullscreen)
        renderer.taskMgr.step()
        time.sleep(0.02)

        props = WindowProperties()
        props.setFullscreen(False)
        props.setSize(panda_w, panda_h)
        props.setOrigin(dbg_x + debug_w, dbg_y)
        props.setUndecorated(True)
        props.setForeground(True)
        renderer.win.requestProperties(props)
        renderer.taskMgr.step()
        time.sleep(0.02)

        _set_panda_window_bounds_native(
            renderer,
            x=dbg_x + debug_w,
            y=dbg_y,
            width=panda_w,
            height=panda_h,
            topmost=True,
        )
        renderer.taskMgr.step()
        time.sleep(0.02)

        try:
            win_props = renderer.win.getProperties()
            width_ok = abs(int(win_props.getXSize()) - int(panda_w)) <= 8
            height_ok = abs(int(win_props.getYSize()) - int(panda_h)) <= 8
            if (not bool(win_props.getFullscreen())) and width_ok and height_ok:
                break
        except Exception:
            logger.debug("Could not verify Panda3D side-by-side state.", exc_info=True)
        time.sleep(0.02)
    renderer.rebind_simplepbr_to_current_window()
    for _ in range(2):
        renderer.taskMgr.step()
    _ensure_debug_window_not_topmost()


def recreate_renderer_window_side_by_side(renderer: Renderer) -> bool:
    """
    Recreate Panda3D main window in side-by-side mode.
    This is the most reliable way to leave fullscreen on Windows.
    """
    dbg_x, dbg_y, debug_w, dbg_h, panda_w, panda_h = _work_area_side_by_side_layout(renderer)

    props = WindowProperties()
    props.setFullscreen(False)
    props.setUndecorated(True)
    props.setSize(panda_w, panda_h)
    props.setOrigin(dbg_x + debug_w, dbg_y)
    props.setForeground(True)

    try:
        current_win = renderer.win
        if current_win is not None:
            renderer.closeWindow(current_win)
            renderer.taskMgr.step()
            time.sleep(0.03)

        opened = renderer.openMainWindow(props=props)
        renderer.taskMgr.step()
        if not opened or renderer.win is None:
            logger.warning("Panda3D window recreate (side-by-side) failed; using property fallback.")
            return False

        _set_panda_window_bounds_native(
            renderer,
            x=dbg_x + debug_w,
            y=dbg_y,
            width=panda_w,
            height=panda_h,
            topmost=True,
        )
        renderer.taskMgr.step()
        renderer.rebind_simplepbr_to_current_window()
        return True
    except Exception:
        logger.warning("Panda3D window recreate failed; using property fallback.", exc_info=True)
        return False


def configure_renderer_fullscreen(renderer: Renderer) -> None:
    """Expand Panda3D renderer to fullscreen on the current monitor."""
    screen_x, screen_y, screen_w, screen_h = _monitor_geometry(renderer)
    panda_w, panda_h = _fit_size_to_aspect(screen_w, screen_h, _calibrated_screen_aspect_wh())
    origin_x = screen_x + max(0, (screen_w - panda_w) // 2)
    origin_y = screen_y + max(0, (screen_h - panda_h) // 2)
    props = WindowProperties()
    props.setFullscreen(True)
    props.setUndecorated(True)
    props.setSize(max(1, panda_w), max(1, panda_h))
    props.setOrigin(origin_x, origin_y)
    props.setForeground(True)
    renderer.win.requestProperties(props)
    renderer.taskMgr.step()
    _set_panda_window_bounds_native(
        renderer,
        x=origin_x,
        y=origin_y,
        width=max(1, panda_w),
        height=max(1, panda_h),
        topmost=True,
    )
    renderer.rebind_simplepbr_to_current_window()
    for _ in range(2):
        renderer.taskMgr.step()


def _ensure_debug_window_not_topmost() -> None:
    """OpenCV debug window behaves like a normal window (not always-on-top)."""
    if not hasattr(cv2, "WND_PROP_TOPMOST"):
        return
    try:
        cv2.setWindowProperty(cfg.WINDOW_NAME, cv2.WND_PROP_TOPMOST, 0)
    except Exception:
        logger.debug("Could not clear debug window topmost.", exc_info=True)


def bring_windows_to_foreground(renderer: Renderer, debug_window_visible: bool) -> None:
    """Bring Panda3D to foreground; keep the debug window a normal (non-topmost) window."""
    try:
        props = WindowProperties()
        props.setForeground(True)
        renderer.win.requestProperties(props)
    except Exception:
        logger.debug("Could not set Panda3D window foreground.", exc_info=True)
    _set_panda_window_topmost_native(renderer)

    if debug_window_visible:
        _ensure_debug_window_not_topmost()


def _set_panda_window_topmost_native(renderer: Renderer) -> None:
    """On Windows, force Panda3D window above all applications."""
    try:
        if not hasattr(ctypes, "windll"):
            return
        window_handle = renderer.win.getWindowHandle()
        if window_handle is None:
            return
        if not hasattr(window_handle, "getIntHandle"):
            return
        hwnd = int(window_handle.getIntHandle())
        if hwnd == 0:
            return

        user32 = ctypes.windll.user32
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    except Exception:
        logger.debug("Could not force Panda3D topmost via Win32 API.", exc_info=True)


def _set_panda_window_bounds_native(
    renderer: Renderer,
    x: int,
    y: int,
    width: int,
    height: int,
    topmost: bool = True,
) -> None:
    """On Windows, force Panda3D window bounds using Win32 SetWindowPos."""
    try:
        if not hasattr(ctypes, "windll"):
            return
        window_handle = renderer.win.getWindowHandle()
        if window_handle is None or not hasattr(window_handle, "getIntHandle"):
            return
        hwnd = int(window_handle.getIntHandle())
        if hwnd == 0:
            return

        user32 = ctypes.windll.user32
        HWND_TOPMOST = -1
        HWND_NOTOPMOST = -2
        SWP_SHOWWINDOW = 0x0040
        SWP_FRAMECHANGED = 0x0020
        user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST if topmost else HWND_NOTOPMOST,
            int(x),
            int(y),
            int(max(1, width)),
            int(max(1, height)),
            SWP_SHOWWINDOW | SWP_FRAMECHANGED,
        )
    except Exception:
        logger.debug("Could not force Panda3D bounds via Win32 API.", exc_info=True)


def force_panda_foreground(renderer: Renderer, pulses: int = 4) -> None:
    """
    Aggressively nudge Panda3D to foreground over a few frames.
    Useful right after hiding the wizard/debug window.
    """
    for _ in range(max(1, pulses)):
        bring_windows_to_foreground(renderer, debug_window_visible=False)
        renderer.taskMgr.step()
