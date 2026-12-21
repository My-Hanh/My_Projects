using System;
using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using UnityEngine;

// Receives head positions over UDP and exposes Unity world coordinates.
public class udp_Server : MonoBehaviour
{
    public enum CoordinateInputMode
    {
        /// <summary>OpenCV world [m]: +X left, +Y down, +Z toward viewer (Python pinhole path).</summary>
        OpenCvWorldMetres,
        /// <summary>Normalized lateral pose in [-1, 1] (legacy).</summary>
        LateralNormalized,
    }

    [Serializable]
    public class TrackingPayload
    {
        // Unity world space: X right, Y up, Z forward (converted on receive).
        public float[] pos;
        public int packet_id;
        public int timestamp_ms;
    }

    [SerializeField] int port = 1337;
    [SerializeField] CoordinateInputMode coordinateInput = CoordinateInputMode.OpenCvWorldMetres;
    [SerializeField] bool echoPayload = false;
    [SerializeField] bool logReceivedMessages = true;
    UdpClient _udp;
    Thread _thread;
    volatile bool _running;
    readonly ConcurrentQueue<TrackingPayload> _payloads = new();
    readonly ConcurrentQueue<ReceivedPacketLog> _receivedLogs = new();

    struct ReceivedPacketLog
    {
        public string RawMessage;
        public float InX, InY, InZ;
        public float MappedX, MappedY, MappedZ;
    }
    volatile bool _loggedFirstPayload;
    volatile bool _loggedFirstParseFailure;
    volatile bool _loggedLoopError;

    public TrackingPayload LatestPayload { get; private set; }
    public bool HasPayload { get; private set; }

    void OnEnable()
    {
        _loggedFirstPayload = false;
        _loggedFirstParseFailure = false;
        _loggedLoopError = false;
        HasPayload = false;
        LatestPayload = null;

        try
        {
            _running = true;
            _udp = new UdpClient(port);
            _thread = new Thread(Loop) { IsBackground = true };
            _thread.Start();
            Debug.Log(
                $"[udp_Server] Listening on UDP port {port} ({coordinateInput}, Unity scale from CameraController, logReceivedMessages={logReceivedMessages})."
            );
        }
        catch (Exception ex)
        {
            _running = false;
            _udp = null;
            Debug.LogError($"[udp_Server] Failed to bind port {port}: {ex.Message}");
        }
    }

    void OnDisable()
    {
        _running = false;
        _udp?.Close();
        _udp = null;
        _thread?.Join(300);
        _thread = null;
    }

    void Update()
    {
        DrainQueuedPayloads();
        FlushReceivedMessages();
    }

    void Loop()
    {
        while (_running && _udp != null)
        {
            try
            {
                var remote = new IPEndPoint(IPAddress.Any, 0);
                byte[] data = _udp.Receive(ref remote);
                string message = Encoding.UTF8.GetString(data).Trim();

                if (TryParseWorldPosition(message, out var payload, out float inX, out float inY, out float inZ))
                {
                    _payloads.Enqueue(payload);
                    if (!_loggedFirstPayload)
                    {
                        _loggedFirstPayload = true;
                        _receivedLogs.Enqueue(
                            new ReceivedPacketLog
                            {
                                RawMessage =
                                    $"[udp_Server] Listening on port {port} ({coordinateInput}), first packet received."
                            }
                        );
                    }
                    if (logReceivedMessages)
                    {
                        _receivedLogs.Enqueue(new ReceivedPacketLog
                        {
                            RawMessage = message,
                            InX = inX,
                            InY = inY,
                            InZ = inZ,
                            MappedX = payload.pos[0],
                            MappedY = payload.pos[1],
                            MappedZ = payload.pos[2]
                        });
                    }
                }
                else
                {
                    if (!_loggedFirstParseFailure)
                    {
                        _loggedFirstParseFailure = true;
                        _receivedLogs.Enqueue(new ReceivedPacketLog
                        {
                            RawMessage =
                                $"[udp_Server] Could not parse position on port {port} ({coordinateInput}): {message}"
                        });
                    }
                    else if (logReceivedMessages)
                    {
                        _receivedLogs.Enqueue(new ReceivedPacketLog
                        {
                            RawMessage = $"[udp_Server] Malformed packet: {message}"
                        });
                    }
                }

                if (echoPayload)
                    _udp.Send(data, data.Length, remote);
            }
            catch (ObjectDisposedException) { break; }
            catch (SocketException ex)
            {
                if (!_loggedLoopError)
                {
                    _loggedLoopError = true;
                    _receivedLogs.Enqueue(new ReceivedPacketLog
                    {
                        RawMessage = $"[udp_Server] Socket error on port {port}: {ex.Message}"
                    });
                }
                break;
            }
            catch (Exception ex)
            {
                if (logReceivedMessages || !_loggedLoopError)
                {
                    _loggedLoopError = true;
                    _receivedLogs.Enqueue(new ReceivedPacketLog
                    {
                        RawMessage = $"[udp_Server] Receive error: {ex.Message}"
                    });
                }
            }
        }
    }

    bool TryParseWorldPosition(
        string message,
        out TrackingPayload payload,
        out float inX,
        out float inY,
        out float inZ
    )
    {
        payload = null;
        inX = inY = inZ = 0f;
        if (string.IsNullOrWhiteSpace(message))
            return false;

        string trimmed = message.Trim();

        if (trimmed.Length > 0 && trimmed[0] == '{')
            return TryParseJsonPosition(trimmed, out payload, out inX, out inY, out inZ);

        return TryParseCsvPosition(trimmed, out payload, out inX, out inY, out inZ);
    }

    bool TryParseCsvPosition(
        string csv,
        out TrackingPayload payload,
        out float inX,
        out float inY,
        out float inZ
    )
    {
        payload = null;
        inX = inY = inZ = 0f;
        string[] parts = csv.Split(',');
        if (parts.Length < 3)
            return false;

        bool xOk = float.TryParse(parts[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out inX);
        bool yOk = float.TryParse(parts[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out inY);
        bool zOk = float.TryParse(parts[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out inZ);
        if (!xOk || !yOk || !zOk)
            return false;

        return TryCreateUnityPayload(inX, inY, inZ, out payload);
    }

    bool TryParseJsonPosition(
        string json,
        out TrackingPayload payload,
        out float inX,
        out float inY,
        out float inZ
    )
    {
        payload = null;
        inX = inY = inZ = 0f;
        try
        {
            TrackingPayload parsed = JsonUtility.FromJson<TrackingPayload>(json);
            if (parsed?.pos != null && parsed.pos.Length >= 3)
            {
                inX = parsed.pos[0];
                inY = parsed.pos[1];
                inZ = parsed.pos[2];
                return TryCreateUnityPayload(inX, inY, inZ, out payload);
            }
        }
        catch
        {
            // Fall through to manual extraction.
        }

        if (!TryExtractPosArrayFromJson(json, out inX, out inY, out inZ))
            return false;

        return TryCreateUnityPayload(inX, inY, inZ, out payload);
    }

    bool TryCreateUnityPayload(float inX, float inY, float inZ, out TrackingPayload payload)
    {
        Vector3 unity = coordinateInput switch
        {
            CoordinateInputMode.LateralNormalized => new Vector3(-inX, -inY, inZ),
            _ => OpenCVCoordinateConverter.OpenCvWorldMetresToUnity(inX, inY, inZ),
        };
        payload = new TrackingPayload
        {
            pos = new[] { unity.x, unity.y, unity.z },
            packet_id = 0,
            timestamp_ms = Environment.TickCount
        };
        return true;
    }

    static bool TryExtractPosArrayFromJson(string json, out float x, out float y, out float z)
    {
        x = y = z = 0f;
        int keyIndex = json.IndexOf("\"pos\"", StringComparison.OrdinalIgnoreCase);
        if (keyIndex < 0)
            return false;

        int bracketStart = json.IndexOf('[', keyIndex);
        int bracketEnd = json.IndexOf(']', bracketStart);
        if (bracketStart < 0 || bracketEnd <= bracketStart)
            return false;

        string[] values = json.Substring(bracketStart + 1, bracketEnd - bracketStart - 1).Split(',');
        if (values.Length < 3)
            return false;

        bool xOk = float.TryParse(values[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out x);
        bool yOk = float.TryParse(values[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out y);
        bool zOk = float.TryParse(values[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out z);
        return xOk && yOk && zOk;
    }

    public bool TryGetLatestPayload(out TrackingPayload payload)
    {
        DrainQueuedPayloads();
        payload = LatestPayload;
        return HasPayload && payload != null;
    }

    void DrainQueuedPayloads()
    {
        while (_payloads.TryDequeue(out var payload))
        {
            LatestPayload = payload;
            HasPayload = true;
        }
    }

    void FlushReceivedMessages()
    {
        while (_receivedLogs.TryDequeue(out var entry))
            Debug.Log(FormatReceivedLog(entry));
    }

    string FormatReceivedLog(ReceivedPacketLog entry)
    {
        if (entry.RawMessage.StartsWith("[udp_Server]", StringComparison.Ordinal))
            return entry.RawMessage;

        string inputLabel = coordinateInput switch
        {
            CoordinateInputMode.LateralNormalized => "Lateral",
            _ => "OpenCV [m]",
        };

        Vector3 unityWorld = TrackingWorldScale.Apply(
            new Vector3(entry.MappedX, entry.MappedY, entry.MappedZ));

        return string.Format(
            CultureInfo.InvariantCulture,
            "[udp_Server] scale={7} | UDP in: \"{0}\" | {8}: ({1:F3}, {2:F3}, {3:F3}) -> Unity: ({4:F3}, {5:F3}, {6:F3})",
            entry.RawMessage,
            entry.InX,
            entry.InY,
            entry.InZ,
            unityWorld.x,
            unityWorld.y,
            unityWorld.z,
            TrackingWorldScale.Scale,
            inputLabel
        );
    }
}
