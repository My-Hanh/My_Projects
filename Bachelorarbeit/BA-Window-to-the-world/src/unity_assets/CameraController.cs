using UnityEngine;

// Drives MainCamera from UDP payloads (Unity world coordinates, converted in udp_Server).
public class CameraController : MonoBehaviour
{
    [SerializeField] udp_Server udpSource;
    [SerializeField] Transform targetCamera;
    [SerializeField] bool useMainCameraIfNull = true;

    [Header("Tracking Scale")]
    [Tooltip("Single scale for all Unity world coordinates (camera + logs). Change here or in the Inspector while playing.")]
    [SerializeField] float unityWorldScale = 1f;

    public float UnityWorldScale => unityWorldScale;

    [Header("Unity World Position")]
    [Tooltip("Move the camera relative to its current reference pose (captured on Play/Reset or at the first UDP packet).")]
    [SerializeField] bool useRelativeToReferencePoint = true;
    [Tooltip("Mirror horizontal parallax (head left ↔ camera right), as in the Panda3D renderer.")]
    [SerializeField] bool mirrorHorizontal = true;
    [Tooltip("Extra offset applied after position mapping.")]
    [SerializeField] Vector3 worldPositionOffset = Vector3.zero;
    [Tooltip("When true, UDP positions set the camera in world space.")]
    [SerializeField] bool useWorldSpacePositions = true;

    [ContextMenu("Recenter Camera Reference (current pose)")]
    void RecenterCameraReference()
    {
        _hasUdpReference = false;
        CaptureCameraReferencePoint();
        if (targetCamera != null)
        {
            _targetWorldPosition = _cameraReferencePosition;
            _hasTargetPosition = true;
        }
        Debug.Log(
            $"[CameraController] Reference reset to current camera pose: " +
            $"pos=({_cameraReferencePosition.x:F3}, {_cameraReferencePosition.y:F3}, {_cameraReferencePosition.z:F3})"
        );
    }

    [Header("Smoothing")]
    [SerializeField] float smoothing = 12f;
    [SerializeField] bool snapToLatestWhenLive = true;

    [Header("Debug")]
    [SerializeField] bool logOutputTransform = false;
    [SerializeField] bool logUnityInputPayload = false;
    [SerializeField] bool enforceSingleAudioListener = true;

    Vector3 _targetWorldPosition;
    Vector3 _cameraReferencePosition;
    Vector3 _referenceUnityPosition;
    bool _hasUdpReference;
    bool _hasCameraReference;
    bool _hasTargetPosition;
    bool _warnedMissingTargetCamera;
    bool _warnedMissingUdpSource;
    AudioListener _keptAudioListener;

    void OnValidate() => PublishWorldScale();

    void OnEnable()
    {
        _warnedMissingTargetCamera = false;
        _warnedMissingUdpSource = false;
        _hasUdpReference = false;
        _hasCameraReference = false;

        PublishWorldScale();
        ResolveUdpSource();
        ResolveTargetCamera();
        EnsureSingleAudioListener();
        CaptureCameraReferencePoint();
        InitializeTargetState();

        Application.onBeforeRender += OnBeforeRender;
    }

    void OnDisable()
    {
        Application.onBeforeRender -= OnBeforeRender;
    }

    void Update()
    {
        PublishWorldScale();
        ResolveUdpSource();
        ResolveTargetCamera();
        EnsureSingleAudioListener();

        if (targetCamera != null && !_hasTargetPosition)
            InitializeTargetState();

        if (udpSource == null)
        {
            if (!_warnedMissingUdpSource)
            {
                Debug.LogWarning(
                    "[CameraController] No udp_Server found. Camera stays at its initial pose until a source becomes available."
                );
                _warnedMissingUdpSource = true;
            }
        }
        else
        {
            _warnedMissingUdpSource = false;
        }

        if (udpSource != null)
        {
            if (udpSource.TryGetLatestPayload(out udp_Server.TrackingPayload latestPayload))
                UpdateTargetsFromPayload(latestPayload);
            else if (udpSource.HasPayload)
                UpdateTargetsFromPayload(udpSource.LatestPayload);
        }

        ApplyTargetTransform();

        if (targetCamera != null && logOutputTransform)
        {
            Vector3 position = targetCamera.position;
            Vector3 euler = targetCamera.rotation.eulerAngles;
            Debug.Log(
                $"[CameraController] Camera world position=({position.x:F3}, {position.y:F3}, {position.z:F3}) " +
                $"rotationEuler=({euler.x:F3}, {euler.y:F3}, {euler.z:F3})"
            );
        }
    }

    void OnBeforeRender()
    {
        if (!isActiveAndEnabled)
            return;

        if (udpSource != null && udpSource.TryGetLatestPayload(out udp_Server.TrackingPayload latestPayload))
            UpdateTargetsFromPayload(latestPayload);

        ApplyTargetTransform();
    }

    void ApplyTargetTransform()
    {
        if (targetCamera == null)
            return;

        if (_hasTargetPosition)
        {
            if (snapToLatestWhenLive || smoothing <= 0f)
                SetCameraWorldPosition(_targetWorldPosition);
            else
                SetCameraWorldPosition(
                    Vector3.Lerp(targetCamera.position, _targetWorldPosition, smoothing * Time.deltaTime)
                );
        }

    }

    void SetCameraWorldPosition(Vector3 worldPosition)
    {
        if (!useWorldSpacePositions && targetCamera.parent != null)
            targetCamera.localPosition = targetCamera.parent.InverseTransformPoint(worldPosition);
        else
            targetCamera.position = worldPosition;
    }

    void ResolveTargetCamera()
    {
        if (targetCamera != null)
            return;

        var selfCamera = GetComponent<Camera>();
        if (selfCamera != null)
        {
            targetCamera = selfCamera.transform;
            return;
        }

        if (useMainCameraIfNull)
        {
            Camera main = Camera.main;
            if (main != null)
                targetCamera = main.transform;
        }
    }

    void PublishWorldScale() => TrackingWorldScale.Scale = unityWorldScale;

    void ResolveUdpSource()
    {
        if (udpSource != null)
            return;

        udpSource = GetComponent<udp_Server>();
        if (udpSource == null)
            udpSource = FindAnyObjectByType<udp_Server>();
    }

    void EnsureSingleAudioListener()
    {
        if (!enforceSingleAudioListener)
            return;

        AudioListener[] listeners = FindObjectsByType<AudioListener>(FindObjectsSortMode.None);
        if (listeners == null || listeners.Length <= 1)
            return;

        AudioListener preferred = null;

        if (targetCamera != null)
            preferred = targetCamera.GetComponent<AudioListener>() ??
                        targetCamera.GetComponentInChildren<AudioListener>(true);

        if (preferred == null)
        {
            Camera main = Camera.main;
            if (main != null)
                preferred = main.GetComponent<AudioListener>() ??
                            main.GetComponentInChildren<AudioListener>(true);
        }

        if (preferred == null)
            preferred = listeners[0];

        for (int i = 0; i < listeners.Length; i++)
            listeners[i].enabled = listeners[i] == preferred;

        if (_keptAudioListener != preferred)
        {
            _keptAudioListener = preferred;
            Debug.Log(
                $"[CameraController] Enabled AudioListener on '{preferred.gameObject.name}' and disabled {listeners.Length - 1} extra listener(s)."
            );
        }
    }

    void CaptureCameraReferencePoint()
    {
        if (targetCamera == null)
            return;

        _cameraReferencePosition = targetCamera.position;
        _hasCameraReference = true;
    }

    void InitializeTargetState()
    {
        if (targetCamera == null)
            return;

        if (!_hasCameraReference)
            CaptureCameraReferencePoint();

        _targetWorldPosition = _cameraReferencePosition;
        _hasTargetPosition = true;
    }

    void UpdateTargetsFromPayload(udp_Server.TrackingPayload payload)
    {
        if (payload?.pos == null || payload.pos.Length < 3)
            return;

        if (targetCamera == null)
        {
            if (!_warnedMissingTargetCamera)
            {
                Debug.LogWarning("[CameraController] Received position, but no target camera is assigned/resolved.");
                _warnedMissingTargetCamera = true;
            }
            return;
        }
        _warnedMissingTargetCamera = false;

        Vector3 mappedUnity = new Vector3(payload.pos[0], payload.pos[1], payload.pos[2]);
        Vector3 unityWorld = TrackingWorldScale.Apply(mappedUnity);

        if (!_hasUdpReference)
        {
            CaptureCameraReferencePoint();
            _referenceUnityPosition = mappedUnity;
            _hasUdpReference = true;
            Debug.Log(
                $"[CameraController] unityWorldScale={unityWorldScale} | Tracking reference set — camera: " +
                $"({_cameraReferencePosition.x:F3}, {_cameraReferencePosition.y:F3}, {_cameraReferencePosition.z:F3}), " +
                $"Unity=({unityWorld.x:F3}, {unityWorld.y:F3}, {unityWorld.z:F3})"
            );
        }

        Vector3 delta = TrackingWorldScale.Apply(mappedUnity - _referenceUnityPosition);
        Vector3 mappedPosition;
        if (useRelativeToReferencePoint && _hasCameraReference)
        {
            if (mirrorHorizontal)
                delta.x = -delta.x;
            mappedPosition = _cameraReferencePosition + delta;
        }
        else
        {
            mappedPosition = unityWorld;
            if (mirrorHorizontal)
                mappedPosition.x = -mappedPosition.x;
            delta = mappedPosition - _cameraReferencePosition;
        }

        _targetWorldPosition = mappedPosition + worldPositionOffset;

        if (logUnityInputPayload)
        {
            Debug.Log(
                $"[CameraController] unityWorldScale={unityWorldScale} | Unity=({unityWorld.x:F3}, {unityWorld.y:F3}, {unityWorld.z:F3}) " +
                $"delta=({delta.x:F3}, {delta.y:F3}, {delta.z:F3}) target=({_targetWorldPosition.x:F3}, {_targetWorldPosition.y:F3}, {_targetWorldPosition.z:F3})"
            );
        }

        _hasTargetPosition = true;
    }
}
