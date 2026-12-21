"""
Head-coupled 3D "window" demo.

Webcam face tracking drives the Panda3D camera. Default path: pinhole unprojection with
IPD-based depth (:func:`coords_transformation.compute_screen_to_world_coords` →
:func:`coords_transformation.real_world_metres_to_panda_eye_scene`) and
:meth:`panda3D_renderer.Renderer.update_view_from_eye_offset`. Optional calibration
wizard, OpenCV debug dashboard (:mod:`debug_tool`), and UDP pose export for Unity.

CLI: ``python src/main.py`` (wizard follows ``config.AUTO_START_CALIBRATION_WIZARD``),
``--no-wizard``, ``--wizard``.
"""

import logging
import time
import argparse
import ctypes
from concurrent.futures import ThreadPoolExecutor
from collections import deque
import cv2

import calibration_runtime as cal
import camera
import calibration_wizard
import config as cfg
import display
import debug_tool
import coords_transformation
import tracking
import tracking_smoothing
from panda3D_renderer import Renderer

logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Hotkeys
# -----------------------------------------------------------------------------

def _is_toggle_hotkey(key: int) -> bool:
    """Return True for OpenCV keycodes that should toggle fullscreen mode."""
    return key in (ord("f"), ord("F"))


def _global_hotkeys_available() -> bool:
    """Return True when Win32 global key polling can be used."""
    return hasattr(ctypes, "windll")


def _poll_global_hotkeys(key_state: dict[str, bool]) -> tuple[bool, bool, bool]:
    """
    Poll global keyboard state on Windows.
    Returns (fullscreen_pressed, coordinate_pressed, quit_pressed) with edge detection.
    """
    if not hasattr(ctypes, "windll"):
        return False, False, False

    user32 = ctypes.windll.user32
    VK_F = 0x46
    VK_C = 0x43
    VK_ESCAPE = 0x1B

    f_down = bool(user32.GetAsyncKeyState(VK_F) & 0x8000)
    c_down = bool(user32.GetAsyncKeyState(VK_C) & 0x8000)
    esc_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)

    fullscreen_pressed = f_down and not key_state.get("f_down", False)
    coordinate_pressed = c_down and not key_state.get("c_down", False)
    quit_pressed = esc_down and not key_state.get("esc_down", False)

    key_state["f_down"] = f_down
    key_state["c_down"] = c_down
    key_state["esc_down"] = esc_down
    return fullscreen_pressed, coordinate_pressed, quit_pressed


# -----------------------------------------------------------------------------
# Camera: device enumeration and opening (config overrides, robust backends)
# -----------------------------------------------------------------------------


def select_camera():
    """
    Open the webcam for the main loop.

    Priority: ``FORCE_CAMERA_INDEX`` → ``PREFERRED_*`` from calibration.json → auto-enumerate.
    """
    if cfg.FORCE_CAMERA_INDEX is not None:
        logger.info(
            "Opening forced camera index=%s%s without enumeration.",
            cfg.FORCE_CAMERA_INDEX,
            f", backend={cfg.FORCE_CAMERA_BACKEND}" if cfg.FORCE_CAMERA_BACKEND is not None else "",
        )
        return camera.open_camera_index(cfg.FORCE_CAMERA_INDEX, cfg.FORCE_CAMERA_BACKEND)

    # Enumerate once, then open candidates in order — avoids double-opening every device at startup.
    cameras = camera.list_cameras(test_access=False)
    if not cameras:
        logger.error("No cameras available. Exiting.")
        raise RuntimeError("No cameras available.")

    preferred_index = cfg.PREFERRED_CAMERA_INDEX
    preferred_backend = cfg.PREFERRED_CAMERA_BACKEND
    if preferred_index is not None and preferred_backend is not None:
        for cam in cameras:
            if int(cam.index) == int(preferred_index) and int(cam.backend) == int(preferred_backend):
                try:
                    logger.info("Auto-selecting preferred calibration camera: %s", camera.to_string(cam))
                    return camera.open_camera(cam)
                except IOError:
                    logger.warning("Preferred camera failed to open; trying remaining cameras.")
                    break
        logger.warning(
            "Preferred calibration camera (index=%s, backend=%s) not found. Falling back to first detected camera.",
            preferred_index,
            preferred_backend,
        )

    if len(cameras) == 1:
        logger.info(f"Only one camera found. Automatically selecting: {camera.to_string(cameras[0])}")

    for cam in cameras:
        try:
            logger.info("Trying camera: %s", camera.to_string(cam))
            return camera.open_camera(cam)
        except IOError:
            logger.warning("Camera failed to open, trying next candidate: %s", camera.to_string(cam))

    logger.error("Detected cameras but none could be opened.")
    raise RuntimeError("No detected camera could be opened.")


def main(run_wizard: bool = False):
    """
    Application entry: optional wizard, Panda3D renderer, debug dashboard, tracking loop.

    Spawns camera + MediaPipe init on a worker thread so the GL window stays responsive at startup.
    """
    logging.basicConfig(level=logging.INFO)
    logger.info('Started')

    # --- Calibration (optional interactive wizard) ---
    if run_wizard:
        payload = calibration_wizard.run_calibration_wizard()
        if payload is None:
            logger.warning("Calibration wizard did not complete successfully.")
        else:
            cfg.reload_calibration()
            logger.info("Calibration applied from %s", cfg.CALIBRATION_PATH)

    # --- Renderer: Panda3D scene (landscape, window GLTF, head-translated symmetric camera) ---
    renderer = Renderer()
    debug_window_visible = True
    last_toggle_time = 0.0
    toggle_cooldown_s = 0.20
    display.create_display_window(fullscreen=False)
    display.configure_side_by_side_windows(renderer)
    renderer.complete_window_layout()
    display.bring_windows_to_foreground(renderer, debug_window_visible=debug_window_visible)
    if not run_wizard:
        display.force_panda_foreground(renderer)

    # --- Window modes: side-by-side (debug + renderer) vs fullscreen landscape ---
    def _toggle_fullscreen_landscape_mode() -> None:
        nonlocal debug_window_visible, last_toggle_time
        now = time.perf_counter()
        if now - last_toggle_time < toggle_cooldown_s:
            return
        last_toggle_time = now

        renderer_is_fullscreen = False
        try:
            renderer_is_fullscreen = bool(renderer.win.getProperties().getFullscreen())
        except Exception:
            logger.debug("Could not read Panda3D fullscreen state; using debug visibility fallback.", exc_info=True)
            renderer_is_fullscreen = not debug_window_visible

        if renderer_is_fullscreen:
            # Return to deterministic side-by-side (1/3 debug, 2/3 Panda3D).
            debug_window_visible = True
            display.create_display_window(fullscreen=False)
            recreated = display.recreate_renderer_window_side_by_side(renderer)
            if not recreated:
                display.configure_side_by_side_windows(renderer)
            renderer.complete_window_layout()
            display.force_panda_foreground(renderer)
            logger.info("Fullscreen landscape disabled. Side-by-side restored.")
        else:
            debug_window_visible = False
            display.close_display_window()
            display.configure_renderer_fullscreen(renderer)
            renderer.complete_window_layout()
            display.force_panda_foreground(renderer)
            logger.info("Fullscreen landscape enabled. Debug window hidden.")
        display.bring_windows_to_foreground(renderer, debug_window_visible=debug_window_visible)

    # Avoid Panda3D key bindings here: global polling + cv2 key events already handle F/f.
    # This prevents duplicate toggles in the same frame.
    # Fullscreen toggle uses Win32/OpenCV keys only (no duplicate Panda3D key bindings for F).

    # --- Background init: webcam + MediaPipe (main thread stays responsive) ---
    cap = None
    global_key_state = {"f_down": False, "esc_down": False}
    with ThreadPoolExecutor(max_workers=1) as executor:
        init_future = executor.submit(lambda: (select_camera(), tracking.initialize_landmarker()))
        startup_tick = 0
        next_foreground_refresh = time.perf_counter()
        while not init_future.done():
            renderer.taskMgr.step()
            toggle_pressed, _coordinate_pressed, quit_pressed = _poll_global_hotkeys(global_key_state)
            if toggle_pressed:
                _toggle_fullscreen_landscape_mode()
                renderer.complete_window_layout()
            if quit_pressed:
                logger.info("Startup cancelled by user (global ESC).")
                renderer.destroy()
                display.close_display_window()
                return
            now_perf = time.perf_counter()
            if now_perf >= next_foreground_refresh:
                display.bring_windows_to_foreground(renderer, debug_window_visible=debug_window_visible)
                next_foreground_refresh = now_perf + 0.8
            if debug_window_visible:
                display.show_frame(debug_tool.build_startup_dashboard(startup_tick))
            startup_tick += 1
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                logger.info("Startup cancelled by user.")
                renderer.destroy()
                display.close_display_window()
                return
            if _is_toggle_hotkey(key):
                _toggle_fullscreen_landscape_mode()
                renderer.complete_window_layout()
            if renderer.should_close:
                logger.info("Startup cancelled by user.")
                renderer.destroy()
                display.close_display_window()
                return
            time.sleep(0.02)

        cap, landmarker = init_future.result()

    start_time = time.perf_counter()
    last_trail_clear_time = start_time
    trajectory_points: deque[tuple[float, float]] = deque(maxlen=debug_tool.TRAJECTORY_MAX_POINTS)
    z_history: deque[float] = deque(maxlen=debug_tool.Z_HISTORY_MAX_POINTS)
    jitter_x_history: deque[float] = deque(maxlen=debug_tool.JITTER_HISTORY_MAX_POINTS)
    jitter_y_history: deque[float] = deque(maxlen=debug_tool.JITTER_HISTORY_MAX_POINTS)
    jitter_z_history: deque[float] = deque(maxlen=debug_tool.JITTER_HISTORY_MAX_POINTS)
    prev_lateral_pose: tuple[float, float, float] | None = None
    show_coordinate_system = False
    renderer.set_world_coordinate_system_visible(show_coordinate_system)
    # --- Main loop: tracking, parallax / camera update, debug dashboard, input ---
    try:
        next_foreground_refresh = time.perf_counter()
        while True:
            frame = camera.read_frame(cap, gray=False)
            image = camera.parse_frame(frame)
            timestamp_ms = int((time.perf_counter() - start_time) * 1000)
            pos, pupil_distance = tracking.track_eyes(image, landmarker, timestamp_ms)
            pos = tracking_smoothing.apply_smoothed_tracking(pos, pupil_distance)

            lateral_pose = None
            real_world = coords_transformation.compute_screen_to_world_coords(pos, frame)
            panda_eye = None

            if pos is not None:
                lateral_pose = tracking.lateral_pose_from_tracker(pos)
                print(
                    f"Tracking xy[0..1]: x={pos[0]:.3f}, y={pos[1]:.3f}, z(MP)={pos[2]:.5f} | "
                    f"Lateral xy (Mitte±1): x={lateral_pose[0]:.3f}, y={lateral_pose[1]:.3f}"
                )

                panda_eye = (
                    coords_transformation.real_world_metres_to_panda_eye_scene(*real_world)
                    if real_world is not None
                    else None
                )
                eye_offset = (
                    panda_eye
                    if bool(getattr(cfg, "RENDER_USE_IMAGE_TO_WORLD_CAMERA", True))
                    else None
                )
                if eye_offset is None:
                    if bool(getattr(cfg, "RENDER_USE_IMAGE_TO_WORLD_CAMERA", True)):
                        logger.warning(
                            "Panda3D eye offset missing despite RENDER_USE_IMAGE_TO_WORLD_CAMERA.",
                        )
                else:
                    renderer.update_view_from_eye_offset(eye_offset)
                renderer.sync_viewport_lens()
                renderer.taskMgr.step()
                if real_world is not None:
                    tracking.send_real_world_udp(real_world)
            else:
                renderer.taskMgr.step()

            # --- Input: fullscreen toggle, world axes overlay, quit ---
            now = time.perf_counter()
            toggle_pressed, coordinate_pressed, quit_pressed = _poll_global_hotkeys(global_key_state)
            if toggle_pressed:
                _toggle_fullscreen_landscape_mode()
            if coordinate_pressed:
                show_coordinate_system = not show_coordinate_system
                renderer.set_world_coordinate_system_visible(show_coordinate_system)
            if quit_pressed:
                break
            if now >= next_foreground_refresh:
                display.bring_windows_to_foreground(renderer, debug_window_visible=debug_window_visible)
                next_foreground_refresh = now + 0.8
            if lateral_pose is not None:
                lx, ly, lz = float(lateral_pose[0]), float(lateral_pose[1]), float(lateral_pose[2]) 
                trajectory_points.append((lx, ly))
                z_history.append(lz)
                if prev_lateral_pose is not None:
                    jitter_x_history.append(abs(lx - prev_lateral_pose[0]))
                    jitter_y_history.append(abs(ly - prev_lateral_pose[1]))
                    jitter_z_history.append(abs(lz - prev_lateral_pose[2]))
                prev_lateral_pose = (lx, ly, lz)
            else:
                prev_lateral_pose = None
            if now - last_trail_clear_time >= debug_tool.TRAJECTORY_CLEAR_INTERVAL_S:
                trajectory_points.clear()
                jitter_x_history.clear()
                jitter_y_history.clear()
                jitter_z_history.clear()
                last_trail_clear_time = now

            dash_w, dash_h = display.get_display_window_size(cfg.WINDOW_NAME)
            frame = debug_tool.build_debug_dashboard(
                frame=frame,
                pos=pos,
                lateral_pose=lateral_pose,
                trajectory_points=trajectory_points,
                z_history=z_history,
                jitter_x_history=jitter_x_history,
                jitter_y_history=jitter_y_history,
                jitter_z_history=jitter_z_history,
                clear_countdown_s=max(
                    0.0,
                    debug_tool.TRAJECTORY_CLEAR_INTERVAL_S - (now - last_trail_clear_time),
                ),
                real_world_m=real_world,
                panda_eye=panda_eye,
                show_coordinate_system=show_coordinate_system,
                target_hw=(dash_w, dash_h),
            )
            
            if debug_window_visible:
                display.show_frame(frame)
            key = cv2.waitKey(1) & 0xFF
            if _is_toggle_hotkey(key):
                _toggle_fullscreen_landscape_mode()
            if key in (ord("c"), ord("C")) and not _global_hotkeys_available():
                show_coordinate_system = not show_coordinate_system
                renderer.set_world_coordinate_system_visible(show_coordinate_system)
            if key in (ord("q"), 27) or renderer.should_close:
                break

    finally:
        if cap is not None:
            camera.release_camera(cap)
        renderer.destroy()
        display.close_display_window()
        logger.info('Finished')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Kopfgekoppelter Renderer (Fenster zur Welt)")
    parser.add_argument(
        "--wizard",
        action="store_true",
        help="Kalibrierungsassistenten vor dem Start erzwingen.",
    )
    parser.add_argument(
        "--no-wizard",
        action="store_true",
        help="Assistenten ueberspringen (auch wenn Auto-Start aktiv ist).",
    )
    args = parser.parse_args()
    should_run_wizard = cfg.AUTO_START_CALIBRATION_WIZARD
    if args.no_wizard:
        should_run_wizard = False
    if args.wizard:
        should_run_wizard = True
    main(run_wizard=should_run_wizard)