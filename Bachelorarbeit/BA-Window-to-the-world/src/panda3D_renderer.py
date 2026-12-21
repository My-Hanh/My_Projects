"""Panda3D scene: off-axis screen frustum, GLTF window/landscape, optional simplepbr, Unity payload API.

Scene axes (Panda3D official): +X right, +Z up; camera forward = −Y at ``HPR(0,0,0)``.
Head-coupled motion translates the camera; the landscape stays world-fixed. The GLTF window
frame is camera-attached at the eye point so it stays screen-fixed; orientation uses ``RENDER_MODEL_HPR``.
"""
import math
import time
import numpy as np
from direct.filter.FilterManager import FilterManager
from direct.showbase.ShowBase import ShowBase
import panda3d.core as p3d
from panda3d.core import (
    AmbientLight,
    DirectionalLight,
    TransparencyAttrib,
    Material,
)
import inspect
import logging
import sys
from pathlib import Path
from typing import Optional
import calibration_runtime as cal
import config as cfg
import coords_transformation

logger = logging.getLogger(__name__)


class Renderer(ShowBase):
    """
    Head-coupled translation: camera moves with tracking; projection uses an off-axis frustum
    aligned to the virtual screen plane (``coords_transformation.apply_off_axis_lens``).

    Landscape GLTF under ``render``; window frame GLTF under ``camera`` (eye-fixed overlay).
    Frame placement uses ``RENDER_MODEL_*`` relative to the neutral eye pose. Eye = camera base
    (WASD in X/Z only) plus head-tracked offset.
    """

    # --- Scene constants: virtual screen plane, clip range, lens FOV, head-to-screen mapping ---

    # Virtual monitor plane Y (world); synced from config / window GLTF placement.
    SCREEN_PLANE_Y = 10.0
    # Default window placement (overridden by config values at runtime).
    MODEL_CENTER_Y = 6.0
    MODEL_SCALE = 2.2

    # Camera / lens configuration.
    NEAR_PLANE = 0.2
    FAR_PLANE = 400.0
    CAMERA_VFOV_DEG = 45.0
    NOMINAL_EYE_DISTANCE = 14.0
    MIN_EYE_DISTANCE = 6.0
    MAX_EYE_DISTANCE = 32.0

    # 1:1 mapping from normalized tracker coordinates to window extents.
    HEAD_X_TO_SCREEN = 1.0
    HEAD_Y_TO_SCREEN = 1.0

    MAX_NORMALIZED_HEAD_OFFSET = 0.7
    # Fallback when ``RENDER_WORLD_COORDINATE_AXIS_SCALE`` is unset (see config).
    WORLD_COORDINATE_AXIS_SCALE = 0.2

    def __init__(self):
        # -------------------------------------------------------------------------
        # Config / runtime tuning
        # -------------------------------------------------------------------------
        # Runtime tuning source:
        # - Base defaults in config.py (`RENDER_*`).
        # - User-specific overrides in calibration.json written by the wizard.
        # Values from ``config`` defaults plus optional ``calibration.json`` overrides.
        self.camera_vfov_deg = float(np.clip(getattr(cfg, "RENDER_CAMERA_VFOV", self.CAMERA_VFOV_DEG), 5.0, 89.0))
        self.window_frame_enabled = bool(getattr(cfg, "RENDER_WINDOW_FRAME_ENABLED", True))
        self.NOMINAL_EYE_DISTANCE = coords_transformation.nominal_eye_distance_scene()
        self.SCREEN_PLANE_Y = coords_transformation.screen_plane_y_scene()
        self.MIN_EYE_DISTANCE = cfg.metres_to_scene(cfg.RENDER_MIN_EYE_DISTANCE_M)
        self.MAX_EYE_DISTANCE = cfg.metres_to_scene(cfg.RENDER_MAX_EYE_DISTANCE_M)
        self.FAR_PLANE = float(getattr(cfg, "RENDER_FAR_PLANE", self.FAR_PLANE))
        self.model_scale = float(getattr(cfg, "RENDER_MODEL_SCALE", self.MODEL_SCALE))
        self.model_pos = tuple(getattr(cfg, "RENDER_MODEL_POS", (0.0, self.MODEL_CENTER_Y, 0.0)))
        self.model_hpr = tuple(getattr(cfg, "RENDER_MODEL_HPR", (0.0, 0.0, 0.0)))
        self.model_focus_node_names = tuple(
            getattr(cfg, "RENDER_MODEL_FOCUS_NODE_NAMES", ("Material2", "Material2.001", "Material2.003")),
        )
        self.model_glass_node_names = tuple(getattr(cfg, "RENDER_MODEL_GLASS_NODE_NAMES", ("Material2.003",)))
        self.model_glass_opacity = float(np.clip(getattr(cfg, "RENDER_MODEL_GLASS_OPACITY", 0.08), 0.0, 1.0))
        glass_tint_raw = getattr(cfg, "RENDER_MODEL_GLASS_TINT", (0.96, 0.98, 1.00))
        self.model_glass_tint = tuple(float(np.clip(v, 0.0, 1.0)) for v in glass_tint_raw[:3])
        self.model_glass_roughness = float(np.clip(getattr(cfg, "RENDER_MODEL_GLASS_ROUGHNESS", 0.05), 0.0, 1.0))
        self.view_strafe_step = float(np.clip(getattr(cfg, "RENDER_VIEW_STRAFE_STEP", 0.0075), 1e-6, 1e3))
        cam_init = getattr(cfg, "RENDER_CAMERA_INITIAL_POS", None)
        if cam_init is None:
            cam_init = coords_transformation.neutral_eye_position_scene()
        self._camera_base_position = np.array(cam_init, dtype=float)
        self.landscape_model_path = str(
            getattr(
                cfg,
                "RENDER_LANDSCAPE_MODEL_PATH",
                "tree_mountain_terrain/free_mountain_terrain_rock_and_tree.glb",
            ),
        ).strip()
        self.landscape_scale = float(cfg.RENDER_LANDSCAPE_SCALE)
        self.landscape_pos = tuple(cfg.RENDER_LANDSCAPE_POS)
        self.landscape_hpr = tuple(cfg.RENDER_LANDSCAPE_HPR)

        self.MAX_NORMALIZED_HEAD_OFFSET = float(cal.HEAD_MAX_NORMALIZED_OFFSET)

        self.last_head_pose = np.array([0.0, 0.0, 0.0], dtype=float)
        self.last_world_pose = np.array([0.0, 0.0, 0.0], dtype=float)
        # Head-tracked offset; neutral virtual-camera pose maps to Panda origin (0, 0, 0).
        self._eye_head_offset = np.array([0.0, 0.0, 0.0], dtype=float)
        self.eye_position = self._camera_base_position + self._eye_head_offset
        self.last_projection_payload: dict[str, object] = {}
        self._last_window_size: tuple[int, int] | None = None
        self.should_close = False
        self._simplepbr_pipeline: object | None = None
        self._world_axes_root: p3d.NodePath | None = None

        # -------------------------------------------------------------------------
        # ShowBase: mouse off, background, escape; WASD moves camera *base* only (X/Z)
        # -------------------------------------------------------------------------
        ShowBase.__init__(self)
        self.disableMouse()  # Manual camera position / lens updates.
        # Soft cool sky tint as background so the frame is not framed by near-black,
        # which previously made the GLTF window frame read as too dark by contrast.
        self.setBackgroundColor(0.55, 0.66, 0.78, 1.0)  # Light sky so the dark frame reads correctly.
        self.accept("escape", self.request_close)
        step = self.view_strafe_step
        # W/S in world Z (parallel to the screen plane). Not Y: changing Y alters eye-to-plane distance.
        # W/S move base in world Z (parallel to screen). Avoid Y: it rescales view vs. fixed frame.
        self.accept("w", self._apply_camera_base_delta, [0.0, 0.0, step])
        self.accept("w-repeat", self._apply_camera_base_delta, [0.0, 0.0, step])
        self.accept("s", self._apply_camera_base_delta, [0.0, 0.0, -step])
        self.accept("s-repeat", self._apply_camera_base_delta, [0.0, 0.0, -step])
        self.accept("a", self._apply_camera_base_delta, [-step, 0.0, 0.0])
        self.accept("a-repeat", self._apply_camera_base_delta, [-step, 0.0, 0.0])
        self.accept("d", self._apply_camera_base_delta, [step, 0.0, 0.0])
        self.accept("d-repeat", self._apply_camera_base_delta, [step, 0.0, 0.0])
        # -------------------------------------------------------------------------
        # Rendering pipeline: try panda3d-simplepbr *before* lights and geometry
        # -------------------------------------------------------------------------
        # Enable a real PBR pipeline before lights/models: simplepbr installs shaders that read
        # GLTF baseColor / metallic / roughness; without it the classic auto-shader often shows black.
        # simplepbr before lights/models: classic auto-shader often renders PBR GLTF black.
        self._pbr_active = self._init_pbr_pipeline()
        self._setup_lighting()
        self._enable_gltf_loader_support()

        width, height = self.get_size()
        self._last_window_size = (width, height)
        # Build order: world-fixed landscape, then camera-attached window frame overlay.
        self._build_landscape()
        if self.window_frame_enabled:
            self._build_window_model()
        else:
            logger.info(
                "Window frame GLTF skipped (RENDER_WINDOW_FRAME_ENABLED=False, path=%s).",
                getattr(cfg, "RENDER_MODEL_PATH", ""),
            )
        self._build_world_coordinate_system()
        self._apply_head_coupled_view(self.eye_position)

    def _init_pbr_pipeline(self) -> bool:
        """
        Enable panda3d-simplepbr when ``RENDER_USE_SIMPLEPBR`` is true.

        Replaces the default pipeline with PBR-aware shading for GLTF metallic/roughness.
        Returns False if disabled, import fails, or init throws; callers then use auto-shader workarounds.
        When True, suppress manual ``setShaderAuto`` on PBR geometry so simplepbr shaders are not overwritten.
        """
        if not bool(getattr(cfg, "RENDER_USE_SIMPLEPBR", True)):
            logger.info("RENDER_USE_SIMPLEPBR=False: using classic shader path.")
            return False

        try:
            import simplepbr  # type: ignore
        except Exception:
            logger.error(
                "RENDER_USE_SIMPLEPBR is true but panda3d-simplepbr is not installed "
                "(pip install panda3d-simplepbr).",
            )
            return False

        max_lights = int(getattr(cfg, "RENDER_SIMPLEPBR_MAX_LIGHTS", 12))
        msaa_raw = int(getattr(cfg, "RENDER_SIMPLEPBR_MSAA_SAMPLES", 4))
        msaa_allowed = (0, 2, 4, 8, 16)
        msaa_samples = msaa_raw if msaa_raw in msaa_allowed else 4
        if msaa_raw != msaa_samples:
            logger.warning(
                "RENDER_SIMPLEPBR_MSAA_SAMPLES=%s invalid; using %s.",
                msaa_raw,
                msaa_samples,
            )
        exposure = float(getattr(cfg, "RENDER_SIMPLEPBR_EXPOSURE", 0.0))
        use_normals = bool(getattr(cfg, "RENDER_SIMPLEPBR_USE_NORMAL_MAPS", True))
        use_emit = bool(getattr(cfg, "RENDER_SIMPLEPBR_USE_EMISSION_MAPS", True))
        use_occ = bool(getattr(cfg, "RENDER_SIMPLEPBR_USE_OCCLUSION_MAPS", True))
        calc_nm_blue = bool(getattr(cfg, "RENDER_SIMPLEPBR_CALCULATE_NORMALMAP_BLUE", True))
        enable_shadows = bool(getattr(cfg, "RENDER_SIMPLEPBR_ENABLE_SHADOWS", True))
        shadow_bias = float(getattr(cfg, "RENDER_SIMPLEPBR_SHADOW_BIAS", 0.005))
        env_raw = getattr(cfg, "RENDER_SIMPLEPBR_ENV_MAP", None)
        env_map: str | None
        if isinstance(env_raw, str) and env_raw.strip():
            resolved = self._resolve_optional_asset_path(env_raw.strip())
            if resolved is None:
                logger.warning(
                    "RENDER_SIMPLEPBR_ENV_MAP set but file not found: %s",
                    env_raw,
                )
                env_map = None
            else:
                env_map = resolved
                logger.info("simplepbr IBL env_map=%s", env_map)
        else:
            env_map = None

        try:
            ctor = simplepbr.init
            sig = inspect.signature(ctor)
            candidate: dict[str, object] = {
                "render_node": self.render,
                "window": self.win,
                "camera_node": self.cam,
                "taskmgr": self.taskMgr,
                "msaa_samples": msaa_samples,
                "max_lights": max_lights,
                "use_normal_maps": use_normals,
                "use_emission_maps": use_emit,
                "use_occlusion_maps": use_occ,
                "calculate_normalmap_blue": calc_nm_blue,
                "exposure": exposure,
                "enable_shadows": enable_shadows,
                "shadow_bias": shadow_bias,
                "env_map": env_map,
            }
            pip_kwargs = {k: v for k, v in candidate.items() if k in sig.parameters}
            pipeline = ctor(**pip_kwargs)
            pipeline.exposure = exposure
            self._simplepbr_pipeline = pipeline
            logger.info(
                "panda3d-simplepbr active (max_lights=%s, msaa=%s, exposure=%s, normals=%s, ao=%s, ibl=%s, shadows=%s).",
                max_lights,
                msaa_samples,
                exposure,
                use_normals,
                use_occ,
                bool(env_map),
                enable_shadows,
            )
            return True
        except Exception as exc:
            logger.warning(
                "panda3d-simplepbr init failed; falling back to classic auto-shader.",
                exc_info=exc,
            )
            return False

    # --- GLTF loader patching (textures, embedded buffers) ---

    def _enable_gltf_loader_support(self) -> None:
        """
        Patch ShowBase.loader for .gltf/.glb so PBR textures and buffers resolve reliably.
        Prefer explicit patch_loader(); a bare ``import gltf`` does not patch on all versions.
        """
        loader = self.loader
        patched = False
        try:
            import panda3d_gltf  # type: ignore

            pl = getattr(panda3d_gltf, "patch_loader", None)
            if callable(pl):
                pl(loader)
                patched = True
                logger.info("GLTF: panda3d_gltf.patch_loader active.")
        except Exception as exc:
            logger.debug("panda3d_gltf unavailable: %s", exc)

        if not patched:
            try:
                from panda3d_gltf import gltf as pgltf  # type: ignore

                pl2 = getattr(pgltf, "patch_loader", None)
                if callable(pl2):
                    pl2(loader)
                    patched = True
                    logger.info("GLTF: panda3d_gltf.gltf.patch_loader active.")
            except Exception as exc:
                logger.debug("panda3d_gltf.gltf unavailable: %s", exc)

        if not patched:
            try:
                import gltf as standalone_gltf  # type: ignore

                pl3 = getattr(standalone_gltf, "patch_loader", None)
                if callable(pl3):
                    pl3(loader)
                    patched = True
                    logger.info("GLTF: bundled gltf.patch_loader active.")
            except Exception as exc:
                logger.debug("Standalone gltf.patch_loader unavailable: %s", exc)

        if patched:
            return

        try:
            import gltf  # type: ignore  # noqa: F401

            logger.warning(
                "GLTF import without patch_loader; if textures are missing, install panda3d-gltf "
                "in this interpreter (%s).",
                sys.executable,
            )
        except Exception as exc:
            logger.warning(
                "GLTF loader could not be enabled (%s); .gltf/.glb may load without PBR/textures.",
                sys.executable,
                exc_info=exc,
            )

    def _resolve_optional_asset_path(self, raw: str) -> str | None:
        """Resolve a single file path relative to src/ when not absolute."""
        p = Path(raw)
        if p.is_absolute() and p.is_file():
            return str(p.resolve())
        src_dir = Path(__file__).resolve().parent
        cand = src_dir / raw.replace("\\", "/")
        if cand.is_file():
            return str(cand.resolve())
        if p.is_file():
            return str(p.resolve())
        return None

    # --- Model loading (GLTF path rules, Panda loader) ---

    def _load_model_node(self, model_path: str | None):
        """Load a model path, with GLTF-specific path handling when needed."""
        if not model_path:
            return self.loader.loadModel("models/box")

        suffix = Path(model_path).suffix.lower()
        if suffix in (".gltf", ".glb"):
            abs_path = Path(model_path).resolve()
            if not abs_path.is_file():
                logger.warning("GLTF/GLB path not found: %s", abs_path)
                return self.loader.loadModel("models/box")
            # panda3d-gltf resolves embedded buffers and images relative to the directory
            # of the .gltf; Filename must be absolute so Converter.filedir matches disk.
            infile = p3d.Filename.from_os_specific(str(abs_path))
            infile.make_absolute()
            asset_dir = p3d.Filename.from_os_specific(str(abs_path.parent))
            asset_dir.make_absolute()
            p3d.get_model_path().prepend_directory(asset_dir)
            # CamelCase loadModel matches Panda Loader API / test scripts (not load_model).
            return self.loader.loadModel(infile, noCache=True)
        return self.loader.loadModel(model_path)

    def request_close(self) -> None:
        """Signal the main loop to close the application."""
        self.should_close = True

    def _world_coordinate_origin(self) -> tuple[float, float, float]:
        """
        World-space origin for the XYZ helper.

        Default ``None``: display-centred origin on the virtual screen plane (visible from neutral eye).
        """
        raw = getattr(cfg, "RENDER_WORLD_COORDINATE_ORIGIN", None)
        if raw is None:
            return coords_transformation.tracking_world_origin_scene()
        return (float(raw[0]), float(raw[1]), float(raw[2]))

    def _build_world_coordinate_system(self) -> None:
        """Create a toggleable world-space XYZ helper anchored at :data:`RENDER_WORLD_COORDINATE_ORIGIN`."""
        ox, oy, oz = self._world_coordinate_origin()
        root = self.render.attachNewNode("world-coordinate-system")
        root.setPos(ox, oy, oz)
        root.setHpr(0.0, 0.0, 0.0)
        root.setLightOff(1)
        root.setDepthTest(False)
        root.setDepthWrite(False)
        root.setBin("fixed", 50)

        half_w = float(cfg.SCREEN_WIDTH_M) * 0.5 * float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)
        half_h = float(cfg.SCREEN_HEIGHT_M) * 0.5 * float(cfg.METRES_TO_PANDA3D_SCENE_UNITS)
        axis_scale = float(
            getattr(cfg, "RENDER_WORLD_COORDINATE_AXIS_SCALE", self.WORLD_COORDINATE_AXIS_SCALE)
        )
        axis_scale = float(np.clip(axis_scale, 0.05, 2.0))
        view_dist = max(float(self.NOMINAL_EYE_DISTANCE), 0.12)
        base_len = max(
            float(half_h) * 1.95,
            float(half_w) * 0.72,
            view_dist * 0.85,
            0.15,
        )
        axis_len = max(view_dist * 0.30, base_len * axis_scale)
        arrow_len = axis_len * 0.12
        arrow_spread = axis_len * 0.045

        segs = p3d.LineSegs("world-coordinate-system-lines")
        segs.setThickness(max(4.0, 9.0 * axis_scale))

        def draw_axis(
            end: tuple[float, float, float],
            arrow_a: tuple[float, float, float],
            arrow_b: tuple[float, float, float],
            color: tuple[float, float, float, float],
        ) -> None:
            segs.setColor(*color)
            segs.moveTo(0.0, 0.0, 0.0)
            segs.drawTo(*end)
            segs.moveTo(*end)
            segs.drawTo(*arrow_a)
            segs.moveTo(*end)
            segs.drawTo(*arrow_b)

        draw_axis(
            (axis_len, 0.0, 0.0),
            (axis_len - arrow_len, 0.0, arrow_spread),
            (axis_len - arrow_len, 0.0, -arrow_spread),
            (1.0, 0.05, 0.05, 1.0),
        )
        draw_axis(
            (0.0, axis_len, 0.0),
            (arrow_spread, axis_len - arrow_len, 0.0),
            (-arrow_spread, axis_len - arrow_len, 0.0),
            (0.05, 1.0, 0.05, 1.0),
        )
        draw_axis(
            (0.0, 0.0, axis_len),
            (arrow_spread, 0.0, axis_len - arrow_len),
            (-arrow_spread, 0.0, axis_len - arrow_len),
            (0.15, 0.35, 1.0, 1.0),
        )

        root.attachNewNode(segs.create())

        o_lbl = p3d.TextNode("world-coordinate-system-origin-o")
        o_lbl.setText("O (0,0,0)")
        o_lbl.setTextColor(1.0, 1.0, 0.85, 1.0)
        o_lbl.setAlign(p3d.TextNode.ACenter)
        o_np = root.attachNewNode(o_lbl)
        o_np.setPos(0.0, 0.0, 0.0)
        o_np.setScale(axis_len * 0.12)
        o_np.setBillboardPointEye()

        label_specs = (
            ("+X", (axis_len * 1.08, 0.0, 0.0), (1.0, 0.05, 0.05, 1.0)),
            ("+Y", (0.0, axis_len * 1.08, 0.0), (0.05, 1.0, 0.05, 1.0)),
            ("+Z", (0.0, 0.0, axis_len * 1.08), (0.15, 0.35, 1.0, 1.0)),
        )
        for text, pos, color in label_specs:
            label = p3d.TextNode(f"world-coordinate-system-label-{text}")
            label.setText(text)
            label.setTextColor(*color)
            label.setAlign(p3d.TextNode.ACenter)
            label_np = root.attachNewNode(label)
            label_np.setPos(*pos)
            label_np.setScale(axis_len * 0.10)
            label_np.setBillboardPointEye()

        root.hide()
        self._world_axes_root = root

    def set_world_coordinate_system_visible(self, visible: bool) -> None:
        """Show or hide world axes (same toggle as OpenCV coordinate debug)."""
        if self._world_axes_root is not None:
            if visible:
                self._world_axes_root.show()
            else:
                self._world_axes_root.hide()

    # --- Camera base (WASD): world-fixed landscape; frame follows camera ---

    def _apply_camera_base_delta(self, dx: float, dy: float, dz: float) -> None:
        """Move camera base only (WASD in X/Z); landscape stays world-fixed, frame follows camera."""
        self._camera_base_position[0] += float(dx)
        self._camera_base_position[1] += float(dy)
        self._camera_base_position[2] += float(dz)
        self.eye_position = self._camera_base_position + self._eye_head_offset
        self._apply_head_coupled_view(self.eye_position)

    def _resolve_render_model_path(self) -> str | None:
        """Resolve configured window GLTF/GLB path from ``RENDER_MODEL_PATH``."""
        configured = str(getattr(cfg, "RENDER_MODEL_PATH", "test_window_frame")).strip()
        if not configured:
            return None
        if configured.lower() == "models/box":
            return configured

        src_dir = Path(__file__).resolve().parent
        candidates: list[Path] = []
        raw = Path(configured)
        if raw.suffix:
            candidates.append(raw)
            candidates.append(src_dir / raw)
        elif raw.is_dir() or (src_dir / raw).is_dir():
            dir_candidates = [raw, (src_dir / raw)]
            for directory in dir_candidates:
                if not directory.is_dir():
                    continue
                # Prefer glb if present, otherwise first gltf in the folder tree.
                for pattern in ("**/*.glb", "**/*.gltf"):
                    matches = sorted(directory.glob(pattern))
                    if matches:
                        return str(matches[0].resolve())
        else:
            for ext in (".glb", ".gltf"):
                candidates.append(Path(configured + ext))
                candidates.append(src_dir / f"{configured}{ext}")

        # Also try common asset folders for local setups.
        assets_root = src_dir.parent / "assets"
        for ext in (".glb", ".gltf"):
            candidates.append(assets_root / f"{configured}{ext}")
            candidates.append(assets_root / "models" / f"{configured}{ext}")

        for candidate in candidates:
            if candidate.exists():
                return str(candidate.resolve())
        return None

    # --- Window GLTF: camera-fixed overlay at the eye point (not part of the parallax scene) ---

    def _window_frame_camera_local_pos(self) -> tuple[float, float, float]:
        """
        Camera-local position that preserves the neutral-pose layout from ``RENDER_MODEL_POS``.

        At zero head offset the frame appears where it would have sat in world space; when the
        camera moves for parallax the frame stays fixed on screen because it is parented to it.
        """
        neutral_eye = coords_transformation.neutral_eye_position_scene()
        return (
            float(self.model_pos[0]) - float(neutral_eye[0]),
            float(self.model_pos[1]) - float(neutral_eye[1]),
            float(self.model_pos[2]) - float(neutral_eye[2]),
        )

    def _setup_window_frame_lighting(self, frame_root: p3d.NodePath) -> None:
        """Light the eye-fixed frame from the camera so sun angle does not shift with head motion."""
        frame_root.setLightOff(1)
        frame_ambient = AmbientLight("window-frame-ambient")
        frame_ambient.setColor((0.38, 0.40, 0.44, 1.0))
        frame_ambient_np = self.camera.attachNewNode(frame_ambient)
        frame_root.setLight(frame_ambient_np)

        frame_sun = DirectionalLight("window-frame-sun")
        frame_sun.setColor((2.80, 2.55, 2.10, 1.0))
        frame_sun_np = self.camera.attachNewNode(frame_sun)
        frame_sun_np.setHpr(155.0, -25.0, 0.0)
        frame_root.setLight(frame_sun_np)

    def _build_window_model(self) -> None:
        """Load configured window model (GLTF/GLB), parent to camera as an eye-fixed overlay."""
        if not self.window_frame_enabled:
            return

        model_path = self._resolve_render_model_path()
        model_geom = None
        if model_path:
            logger.info("Trying to load window model: %s", model_path)
            try:
                model_geom = self._load_model_node(model_path)
                if model_geom.isEmpty():
                    logger.warning("Configured window model is empty: %s", model_path)
                    model_geom = None
            except OSError as exc:
                logger.warning(
                    "Failed to load configured window model '%s'. If this is a GLTF/GLB file, "
                    "install 'panda3d-gltf' in your active environment.",
                    model_path,
                    exc_info=exc,
                )

        if model_geom is None:
            logger.warning("Falling back to models/box.")
            model_geom = self.loader.loadModel("models/box")
        self.window_model_root = self.camera.attachNewNode("window-model")
        model_geom.reparentTo(self.window_model_root)

        bounds = self._get_window_model_focus_bounds(model_geom)
        if bounds is not None:
            min_pt, max_pt = bounds
            model_center = (min_pt + max_pt) * 0.5
            model_geom.setPos(-model_center)

        self.window_model_root.setPos(*self._window_frame_camera_local_pos())
        self.window_model_root.setHpr(*self.model_hpr)
        scale = float(self.model_scale)
        self.window_model_root.setScale(scale, scale, scale)
        # Draw the window-model in front of the world but with normal depth
        # testing so its own meshes (wall, frame, curtain, glass, ...) occlude
        # each other correctly. Without depth test the last-drawn submesh in
        # the GLTF would always win regardless of geometric orientation.
        self.window_model_root.setDepthTest(True)
        self.window_model_root.setDepthWrite(True)

        # Safety net for flipped normals on some GLTFs (camera-facing side stays lit).
        self.window_model_root.setTwoSided(True)

        # When simplepbr is active it owns GLTF shaders — no manual tweaks needed.
        # Fallback (no simplepbr): force auto-shader so lights reach materials, and color-scale boost
        # because auto-shader does not lift very dark PBR base colors (wood ~0.05–0.15) to visible levels.
        # Without simplepbr: force auto-shader + brighten very dark PBR base colors.
        if not self._pbr_active:
            self.window_model_root.setShaderAuto(1)
            self.window_model_root.setColorScale(2.6, 2.6, 2.6, 1.0)

        self._setup_window_frame_lighting(self.window_model_root)
        self._clear_glass_panes(model_geom)

    def _clear_glass_panes(self, model_geom) -> None:
        """
        Retune named glass sub-meshes: PBR dielectric override when simplepbr is on,
        else color-scale fallback. Uses ``MAlpha`` transparency; see ``RENDER_MODEL_GLASS_*`` in config.

        The shipped ``window.glb`` can define glass with high metallic / zero roughness (milky look);
        we override to clear dielectric glass with configurable tint, opacity, and roughness. In both
        paths we use ``MAlpha`` so alpha blending is active.
        """
        if not self.model_glass_node_names:
            return

        opacity = self.model_glass_opacity
        tr, tg, tb = self.model_glass_tint
        roughness = self.model_glass_roughness

        adjusted_count = 0
        for node_name in self.model_glass_node_names:
            for glass_node in model_geom.findAllMatches(f"**/{node_name}"):
                if glass_node.isEmpty():
                    continue

                if self._pbr_active:
                    # PBR glass: Material override priority 1 so GLTF material is replaced; simplepbr
                    # reads baseColor / metallic / roughness for Fresnel + specular.
                    glass_mat = Material("glass_clear")
                    glass_mat.setBaseColor((tr, tg, tb, opacity))
                    glass_mat.setMetallic(0.0)
                    glass_mat.setRoughness(roughness)
                    glass_mat.setSpecular((0.9, 0.9, 0.95, 1.0))  # Fallback if baseColor path is skipped.
                    glass_mat.setShininess(95.0)
                    glass_node.setMaterial(glass_mat, 1)
                else:
                    # Fallback: color-scale only (auto-shader does not honor full PBR material overrides).
                    glass_node.setColorScale(tr * 2.0, tg * 2.0, tb * 2.0, opacity)

                glass_node.setTransparency(TransparencyAttrib.MAlpha)
                # Without depth write, later transparent pixels would punch through geometry behind.
                glass_node.setDepthWrite(False)  # Transparent draws must not occlude geometry behind.
                glass_node.setDepthTest(True)
                adjusted_count += 1

        if adjusted_count == 0:
            logger.info(
                "No glass nodes matched %s; glass materials unchanged.",
                self.model_glass_node_names,
            )
        else:
            mode = "PBR material" if self._pbr_active else "ColorScale fallback"
            logger.info(
                "Glass tuned (%s): %d node(s), opacity=%.2f, tint=(%.2f,%.2f,%.2f), roughness=%.2f.",
                mode,
                adjusted_count,
                opacity,
                tr, tg, tb,
                roughness,
            )

    def _get_window_model_focus_bounds(self, model_geom):
        """Return bounds for configured focus nodes, falling back to the full GLB."""
        focus_bounds = []
        for node_name in self.model_focus_node_names:
            focus_node = model_geom.find(f"**/{node_name}")
            if focus_node.isEmpty():
                continue
            bounds = focus_node.getTightBounds(self.window_model_root)
            if bounds is not None:
                focus_bounds.append(bounds)

        if not focus_bounds:
            return model_geom.getTightBounds()

        min_pt = p3d.LPoint3(
            min(float(bounds[0].x) for bounds in focus_bounds),
            min(float(bounds[0].y) for bounds in focus_bounds),
            min(float(bounds[0].z) for bounds in focus_bounds),
        )
        max_pt = p3d.LPoint3(
            max(float(bounds[1].x) for bounds in focus_bounds),
            max(float(bounds[1].y) for bounds in focus_bounds),
            max(float(bounds[1].z) for bounds in focus_bounds),
        )
        return min_pt, max_pt

    # --- Landscape: resolve GLTF paths (src-relative, optional ``.py`` folder alias) ---

    def _resolve_landscape_model_path(self) -> str:
        """Resolve relative paths against src/; keep Panda built-in names as-is."""
        raw = self.landscape_model_path.strip()
        if not raw:
            return "models/environment"
        src_dir = Path(__file__).resolve().parent
        # Alias: ``module.py/scene.gltf`` -> ``src/module/scene.gltf`` (strip ``.py`` from folder name).
        norm = raw.replace("\\", "/")
        if "/" in norm:
            first, slash, rest = norm.partition("/")
            if first.lower().endswith(".py") and slash and rest:
                alias = src_dir / Path(first).stem / rest
                if alias.is_file():
                    return str(alias.resolve())

        p = Path(raw)
        for directory in filter(
            None,
            (p if p.is_absolute() else None, src_dir / p),
        ):
            if directory.is_dir():
                for pattern in ("**/*.glb", "**/*.gltf"):
                    matches = sorted(directory.glob(pattern))
                    if matches:
                        return str(matches[0].resolve())

        if p.suffix.lower() in (".gltf", ".glb"):
            for candidate in (p if p.is_absolute() else None, src_dir / p):
                if candidate is not None and candidate.is_file():
                    return str(candidate.resolve())

        for ext in (".glb", ".gltf"):
            cand = raw + ext if not Path(raw).suffix else None
            if cand:
                cq = Path(cand)
                for candidate in (cq if cq.is_absolute() else None, src_dir / cq):
                    if candidate is not None and candidate.is_file():
                        return str(candidate.resolve())

        joined = src_dir / raw
        if joined.is_file():
            return str(joined.resolve())
        return raw

    def _build_landscape(self) -> None:
        """Load the landscape GLTF in world space."""
        self.scene_landscape_root = self.render.attachNewNode("scene-landscape")
        resolved = self._resolve_landscape_model_path()

        try:
            suffix = Path(resolved).suffix.lower()
            if suffix in (".gltf", ".glb"):
                landscape_geom = self._load_model_node(resolved)
            else:
                landscape_geom = self.loader.loadModel(resolved)
            if landscape_geom.isEmpty():
                raise OSError(f"Landscape model is empty: {resolved}")
        except OSError:
            logger.warning(
                "Failed to load landscape model '%s'. Falling back to models/environment.",
                resolved,
                exc_info=True,
            )
            landscape_geom = self.loader.loadModel("models/environment")

        landscape_geom.reparentTo(self.scene_landscape_root)

        # Remove Sketchfab editor nodes before bounds — otherwise centering/scale are wrong.
        for junk in landscape_geom.findAllMatches("**/CINEMA_4D_Editor"):
            if not junk.isEmpty():
                junk.removeNode()

        bounds = landscape_geom.getTightBounds()
        if bounds is not None:
            min_pt, max_pt = bounds
            model_center = (min_pt + max_pt) * 0.5
            landscape_geom.setPos(-model_center)

        self.scene_landscape_root.setHpr(*self.landscape_hpr)
        self.scene_landscape_root.reparentTo(self.render)
        eff_scale = float(self.landscape_scale)
        self.scene_landscape_root.setScale(eff_scale, eff_scale, eff_scale)
        self.scene_landscape_root.setPos(*self.landscape_pos)
        # Many external GLTFs are two-sided; else the visible side can look black.
        self.scene_landscape_root.setTwoSided(True)

        # Without simplepbr the default graph does not shade PBR GLTF well; same workaround as window.
        if not self._pbr_active:
            self.scene_landscape_root.setShaderAuto(1)
            self.scene_landscape_root.setColorScale(2.6, 2.6, 2.6, 1.0)

    # --- Lighting: sun + low ambient (no camera headlight / extra studio fills) ---

    def _setup_lighting(self) -> None:
        """
        Minimal outdoor-style rig: one directional sun on ``render`` plus a low ambient fill
        so shadow sides are not pure black. No camera headlight or extra fill lights.

        Deliberately removed vs. older versions: camera-attached headlight and ceiling spot
        (felt like studio lamps, not daylight); extra sky/floor bounce fill lights.
        Sun is parented to ``render`` for the landscape; the window frame has its own camera lights.
        """
        ambient = AmbientLight("ambient")
        ambient.setColor((0.32, 0.34, 0.38, 1.0))
        ambient_np = self.render.attachNewNode(ambient)
        self.render.setLight(ambient_np)

        # Strong warm sun (high PBR color) so landscape and frame stay bright without extra indoor lights.
        sun = DirectionalLight("sun")
        sun.setColor((3.40, 3.05, 2.50, 1.0))
        sun_np = self.render.attachNewNode(sun)
        sun_np.setHpr(155.0, -25.0, 0.0)
        self.render.setLight(sun_np)

        if self._pbr_active and bool(getattr(cfg, "RENDER_SIMPLEPBR_ENABLE_SHADOWS", True)):
            smap = int(getattr(cfg, "RENDER_SIMPLEPBR_SHADOW_MAP_SIZE", 2048))
            smap = max(512, min(smap, 8192))
            caster_set = False
            for setter_name in ("set_shadow_caster", "setShadowCaster"):
                setter = getattr(sun, setter_name, None)
                if callable(setter):
                    setter(True, smap, smap)
                    caster_set = True
                    logger.info("DirectionalLight shadow map %sx%s for simplepbr.", smap, smap)
                    break
            if not caster_set:
                logger.warning("DirectionalLight has no shadow-caster API here; shadows may be off.")

        # Classic auto-shader only when simplepbr is off (extra setShaderAuto would override simplepbr).
        if not self._pbr_active:
            self.render.setShaderAuto()

    # --- Viewport: off-axis frustum from virtual screen corners + eye position ---

    def _reset_display_region_full(self) -> None:
        """Use the full framebuffer (symmetric lens; no off-axis film letterbox)."""
        if self.win is None:
            return
        drs = self.win.getDisplayRegions()
        if drs:
            drs[0].setDimensions(0.0, 0.0, 1.0, 1.0)

    def _letterbox_display_region(self, bounds: dict[str, float]) -> None:
        """Match the framebuffer aspect to off-axis film size (no stretch)."""
        if self.win is None:
            return
        width, height = self.get_size()
        if width < 1 or height < 1:
            return
        film_aspect = float(bounds["film_width"]) / max(float(bounds["film_height"]), 1e-9)
        win_aspect = float(width) / float(height)
        drs = self.win.getDisplayRegions()
        if not drs:
            return
        dr = drs[0]
        if abs(win_aspect - film_aspect) < 0.01:
            dr.setDimensions(0.0, 0.0, 1.0, 1.0)
            return
        if win_aspect > film_aspect:
            w_frac = film_aspect / win_aspect
            x0 = (1.0 - w_frac) * 0.5
            dr.setDimensions(x0, 0.0, x0 + w_frac, 1.0)
        else:
            h_frac = win_aspect / film_aspect
            y0 = (1.0 - h_frac) * 0.5
            dr.setDimensions(0.0, y0, 1.0, y0 + h_frac)

    def _sync_off_axis_lens(self) -> dict[str, float]:
        """Rebuild viewport lens (off-axis or symmetric per config) for the current camera pose."""
        bounds = coords_transformation.apply_viewport_lens(
            self.cam,
            vfov_deg=self.camera_vfov_deg,
        )
        # Match framebuffer aspect to calibrated screen (off-axis film or symmetric bounds).
        self._letterbox_display_region(bounds)
        return bounds

    def _update_screen_dimensions(self) -> None:
        """Re-apply the off-axis lens when the render window size changes."""
        width, height = self.get_size()
        current_size = (width, height)
        if self._last_window_size == current_size:
            return

        self._last_window_size = current_size
        self._sync_off_axis_lens()

    # --- simplepbr: HDR tonemap chain after resize / fullscreen (buffer must match framebuffer) ---

    def _simplepbr_recreate_tonemap_chain(self, pipeline: object) -> None:
        """
        Re-run simplepbr's FilterManager scene pass + tonemap for the active window size.

        panda3d-simplepbr only auto-rebuilds post-processing when ``Pipeline.window`` /
        ``camera_node`` / ``msaa_samples`` *references* change. A resize of the same
        ``GraphicsOutput`` leaves HDR buffers at the old resolution, which shows up as
        a dark or wrongExposure tonemap pass and stretched sampling.
        """
        pipeline._filtermgr.cleanup()
        if pipeline._filtermgr.nextsort == -1000:
            pipeline._filtermgr.nextsort = -9
        pipeline._filtermgr = FilterManager(pipeline.window, pipeline.camera_node)
        if pipeline._filtermgr.nextsort == -1000:
            pipeline._filtermgr.nextsort = -9
        pipeline._setup_tonemapping()

    def _simplepbr_display_region_ready(self, max_steps: int = 120) -> bool:
        """True once a display region renders with ``self.cam`` (needed by FilterManager / simplepbr)."""
        if self.win is None:
            return False
        for _ in range(max_steps):
            try:
                for dr in self.win.getDisplayRegions():
                    try:
                        if dr.getCamera() == self.cam:
                            return True
                    except Exception:
                        continue
            except Exception:
                pass
            self.taskMgr.step()
        return False

    def _hard_reset_simplepbr_pipeline(self) -> None:
        """Reinitialize simplepbr after a failed FilterManager setup (empty buffers, crashing update task)."""
        had = self._simplepbr_pipeline is not None
        try:
            self.taskMgr.remove("simplepbr update")
        except Exception:
            pass
        pip = self._simplepbr_pipeline
        if pip is not None:
            try:
                pip._filtermgr.cleanup()
            except Exception:
                pass
            self._simplepbr_pipeline = None
        if had:
            self._pbr_active = self._init_pbr_pipeline()

    # --- simplepbr: rebind pipeline to current GraphicsOutput after window changes ---

    def rebind_simplepbr_to_current_window(self) -> None:
        """
        Sync simplepbr to ``self.win`` / ``self.cam`` after fullscreen, Win32 bounds, or ``openMainWindow``.

        Called from ``main.py`` when the Panda framebuffer geometry changes so PBR +
        tonemapping stay matched to the real backbuffer aspect and resolution.
        """
        pip = self._simplepbr_pipeline
        if pip is None:
            self._last_window_size = None
            self._update_screen_dimensions()
            return
        if self.win is None:
            return

        if not self._simplepbr_display_region_ready():
            logger.warning(
                "simplepbr: no matching DisplayRegion after wait; rebind may fail.",
            )

        prev_win = getattr(pip, "window", None)
        prev_cam = getattr(pip, "camera_node", None)
        same_win = prev_win is self.win
        same_cam = prev_cam is self.cam

        try:
            pip.window = self.win
            pip.camera_node = self.cam
        except Exception:
            logger.warning("simplepbr window/camera rebind failed; restarting pipeline.", exc_info=True)
            self._hard_reset_simplepbr_pipeline()
            self._last_window_size = None
            self._update_screen_dimensions()
            return

        if same_win and same_cam:
            try:
                self._simplepbr_recreate_tonemap_chain(pip)
            except Exception:
                logger.warning("simplepbr tonemap rebuild failed; restarting pipeline.", exc_info=True)
                self._hard_reset_simplepbr_pipeline()

        self._last_window_size = None
        self._update_screen_dimensions()

    # =============================================================================
    # Parallax / camera: eye offset (from main) -> off-axis screen frustum
    # =============================================================================

    def sync_viewport_lens(self) -> None:
        """Refresh the off-axis lens when the render window size changed."""
        self._update_screen_dimensions()

    def complete_window_layout(self) -> None:
        """
        Finalize rendering after ``display`` resized or moved the Panda window.

        Re-applies the off-axis lens and calibrated-aspect letterbox (PBR rebind is
        handled in ``display.configure_*``). Steps the task manager so the first
        frame uses the new framebuffer size.
        """
        self._last_window_size = None
        self._sync_off_axis_lens()
        for _ in range(2):
            self.taskMgr.step()

    def _apply_head_coupled_view(self, eye_position: np.ndarray) -> None:
        """Move the camera and rebuild the off-axis frustum for the new eye position."""
        ex, ey, ez = eye_position

        self.camera.setPos(ex, ey, ez)
        self.camera.setHpr(0.0, 0.0, 0.0)

        # Eye-to-screen distance (Panda view −Y): positive when eye_y > screen_plane_y.
        distance = float(ey) - float(self.SCREEN_PLANE_Y)
        if distance <= 1e-5:
            distance = 1e-5

        frustum = self._sync_off_axis_lens()

        self.last_projection_payload = {
            "eye_position": [float(ex), float(ey), float(ez)],
            "window_plane_y": float(self.SCREEN_PLANE_Y),
            "distance_to_window": float(distance),
            "lens": {
                "near": float(frustum["near"]),
                "far": float(frustum["far"]),
                "l": float(frustum["l"]),
                "r": float(frustum["r"]),
                "b": float(frustum["b"]),
                "t": float(frustum["t"]),
                "film_width": float(frustum["film_width"]),
                "film_height": float(frustum["film_height"]),
                "film_offset_x": float(frustum["film_offset_x"]),
                "film_offset_y": float(frustum["film_offset_y"]),
            },
        }

    def get_unity_projection_payload(self) -> dict[str, object]:
        """Latest camera/lens snapshot and renderer presets for external tools (e.g. Unity)."""
        return {
            "projection": self.last_projection_payload,
            "renderer_presets": {
                "camera_vfov_deg": float(self.camera_vfov_deg),
                "nominal_eye_distance": float(self.NOMINAL_EYE_DISTANCE),
                "min_eye_distance": float(self.MIN_EYE_DISTANCE),
                "max_eye_distance": float(self.MAX_EYE_DISTANCE),
                "head_x_to_screen": float(self.HEAD_X_TO_SCREEN),
                "head_y_to_screen": float(self.HEAD_Y_TO_SCREEN),
                "max_normalized_head_offset": float(self.MAX_NORMALIZED_HEAD_OFFSET),
            },
        }

    def update_view_from_eye_offset(
        self,
        eye_head_offset: tuple[float, float, float] | np.ndarray,
    ) -> None:
        """
        Apply head offset from :func:`coords_transformation.real_world_metres_to_panda_eye_scene`.

        Offset is used 1:1 (no extra ``METRES_TO_PANDA3D_SCENE_UNITS``); final pose is
        ``camera_base + offset``, then off-axis lens sync.
        """
        ox, oy, oz = (float(v) for v in eye_head_offset)
        self.last_world_pose = np.array([ox, oy, oz], dtype=float)
        self._eye_head_offset = self.last_world_pose
        self.eye_position = self._camera_base_position + self._eye_head_offset
        self._apply_head_coupled_view(self.eye_position)
