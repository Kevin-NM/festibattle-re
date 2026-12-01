using System;
using System.Collections;
using System.Text;
using UnityEngine;
using UnityEngine.Networking;

public sealed class LanCoopClient : MonoBehaviour
{
    [Serializable]
    public sealed class PlayerState
    {
        public int slot;
        public float x, z, padX, padZ;
    }

    [Serializable]
    public sealed class RoomState
    {
        public string code, phase;
        public int slot, secondsLeft;
        public float holdProgress, halfWidth, padRadius;
        public PlayerState[] players;
    }

    [Serializable]
    private sealed class InputState
    {
        public int sequence, dx, dz;
    }

    [Serializable]
    private sealed class ServerError
    {
        public string error = null;
    }

    private const float PollInterval = 0.1f;
    private readonly string token = Guid.NewGuid().ToString("N");
    private string server;
    private int sequence;
    private Coroutine polling;

    public RoomState Room { get; private set; }
    public string Error { get; private set; }
    public bool Busy { get; private set; }
    public Vector2Int Movement { get; set; }

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    private static void StartClient()
    {
        Application.runInBackground = true;
        var client = new GameObject("LAN Co-op Client");
        client.AddComponent<LanCoopClient>();
        if (SystemInfo.graphicsDeviceType != UnityEngine.Rendering.GraphicsDeviceType.Null)
            client.AddComponent<LanCoopView>();
    }

    public void OpenRoom(string address, string code = null)
    {
        if (Busy || Room != null)
            return;
        bool valid = Uri.TryCreate(address.Trim(), UriKind.Absolute, out var uri)
                     && (uri.Scheme == "http" || uri.Scheme == "https")
                     && uri.AbsolutePath == "/" && uri.Query.Length == 0
                     && uri.Fragment.Length == 0 && uri.UserInfo.Length == 0;
        if (!valid)
        {
            Error = "Enter a server address such as http://127.0.0.1:17891.";
            return;
        }
        if (code != null && !System.Text.RegularExpressions.Regex.IsMatch(code, "^[0-9]{6}$"))
        {
            Error = "Enter the six-digit room code.";
            return;
        }
        server = uri.GetLeftPart(UriPartial.Authority);
        string path = code == null ? "/v1/rooms" : $"/v1/rooms/{code}/join";
        StartCoroutine(Join(path));
    }

    public void LeaveRoom()
    {
        if (!Busy && Room != null)
            StartCoroutine(Leave());
    }

    private IEnumerator Join(string path)
    {
        Busy = true;
        Error = null;
        using var request = Post(path, "{}");
        yield return request.SendWebRequest();
        if (ReadRoom(request))
        {
            sequence = 0;
            polling = StartCoroutine(Poll());
        }
        Busy = false;
    }

    private IEnumerator Leave()
    {
        Busy = true;
        if (polling != null)
            StopCoroutine(polling);
        polling = null;
        using var request = Post($"/v1/rooms/{Room.code}/leave", "{}");
        yield return request.SendWebRequest();
        if (request.result == UnityWebRequest.Result.Success)
        {
            Room = null;
            Error = null;
        }
        else
        {
            Error = GetError(request);
            polling = StartCoroutine(Poll());
        }
        Busy = false;
    }

    private IEnumerator Poll()
    {
        var interval = new WaitForSecondsRealtime(PollInterval);
        while (Room != null)
        {
            float started = Time.realtimeSinceStartup;
            var input = new InputState { sequence = ++sequence, dx = Movement.x, dz = Movement.y };
            using var request = Post($"/v1/rooms/{Room.code}/state", JsonUtility.ToJson(input));
            yield return request.SendWebRequest();
            ReadRoom(request);
            if (request.responseCode == 404 || request.responseCode == 403)
            {
                Room = null;
                polling = null;
                yield break;
            }
            interval.waitTime = Mathf.Max(0, PollInterval - (Time.realtimeSinceStartup - started));
            yield return interval;
        }
        polling = null;
    }

    private UnityWebRequest Post(string path, string json)
    {
        var request = new UnityWebRequest(server + path, "POST")
        {
            uploadHandler = new UploadHandlerRaw(Encoding.UTF8.GetBytes(json)),
            downloadHandler = new DownloadHandlerBuffer(),
            timeout = 4,
            redirectLimit = 0
        };
        request.SetRequestHeader("Authorization", $"Bearer {token}");
        request.SetRequestHeader("Content-Type", "application/json");
        return request;
    }

    private bool ReadRoom(UnityWebRequest request)
    {
        if (request.result != UnityWebRequest.Result.Success)
        {
            Error = GetError(request);
            return false;
        }
        try
        {
            var snapshot = JsonUtility.FromJson<RoomState>(request.downloadHandler.text);
            if (snapshot == null || string.IsNullOrEmpty(snapshot.code) || snapshot.players == null)
                throw new ArgumentException();
            Room = snapshot;
            Error = null;
            return true;
        }
        catch (ArgumentException)
        {
            Error = "The server returned an invalid room state.";
            return false;
        }
    }

    private static string GetError(UnityWebRequest request)
    {
        if (request.result == UnityWebRequest.Result.ProtocolError)
        {
            try
            {
                string message = JsonUtility.FromJson<ServerError>(request.downloadHandler.text)?.error;
                if (!string.IsNullOrEmpty(message))
                    return message;
            }
            catch (ArgumentException) { }
        }
        return $"Server request failed ({request.error}).";
    }
}
