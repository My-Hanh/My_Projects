using UnityEngine;

/// <summary>
/// Maps OpenCV world coordinates [m] to Unity world space.
/// OpenCV (display-centred): +X left, +Y down, +Z out of the screen toward the viewer.
/// Unity: +X right, +Y up, +Z forward.
/// Matches the OpenCV world frame from coords_transformation.compute_screen_to_world_coords.
/// </summary>
public static class OpenCVCoordinateConverter
{
    public static Vector3 OpenCvWorldMetresToUnity(float xM, float yM, float zM)
    {
        return new Vector3(-zM, -yM, xM);
    }

    public static Vector3 OpenCvWorldMetresToUnity(Vector3 openCvMetres) =>
        OpenCvWorldMetresToUnity(openCvMetres.x, openCvMetres.y, openCvMetres.z);
}
