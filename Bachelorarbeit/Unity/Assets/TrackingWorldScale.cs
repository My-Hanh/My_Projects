using UnityEngine;

/// <summary>
/// Single scale factor for axis-mapped tracking → Unity world units.
/// Set by CameraController; read by udp_Server (logs) and camera mapping.
/// </summary>
public static class TrackingWorldScale
{
    public static float Scale { get; set; } = 1f;

    public static Vector3 Apply(Vector3 axisMapped) => axisMapped * Scale;
}
