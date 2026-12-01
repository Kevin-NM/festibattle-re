using UnityEngine;

public sealed class LanCoopView : MonoBehaviour
{
    private static readonly Color[] Colors = { new(0.22f, 0.76f, 1f), new(1f, 0.59f, 0.28f) };
    private readonly Transform[] players = new Transform[2];
    private readonly Transform[] pads = new Transform[2];
    private LanCoopClient client;
    private Transform ground;
    private Shader arenaShader;
    private string address = "http://127.0.0.1:17891";
    private string code = "";

    private void Start()
    {
        client = GetComponent<LanCoopClient>();
        arenaShader = Resources.Load<Shader>("LanCoopUnlit");
        Camera camera = Camera.main;
        if (camera == null)
            camera = new GameObject("Arena Camera").AddComponent<Camera>();
        camera.transform.SetPositionAndRotation(new Vector3(0, 13, -8), Quaternion.Euler(59, 0, 0));
        camera.orthographic = true;
        camera.orthographicSize = 7.5f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(0.038f, 0.056f, 0.09f);

        ground = Shape(PrimitiveType.Cube, "Arena", new Color(0.17f, 0.22f, 0.29f));
        ground.position = new Vector3(0, -0.2f, 0);
        for (int slot = 0; slot < players.Length; slot++)
        {
            players[slot] = Shape(PrimitiveType.Sphere, $"Player {slot + 1}", Colors[slot]);
            players[slot].localScale = Vector3.one * 0.72f;
            pads[slot] = Shape(PrimitiveType.Cylinder, $"Pad {slot + 1}", Colors[slot] * 0.62f);
        }
    }

    private Transform Shape(PrimitiveType type, string label, Color color)
    {
        var shape = GameObject.CreatePrimitive(type);
        shape.name = label;
        shape.transform.SetParent(transform, false);
        var renderer = shape.GetComponent<Renderer>();
        renderer.sharedMaterial = new Material(arenaShader) { color = color };
        shape.SetActive(false);
        return shape.transform;
    }

    private void Update()
    {
        var room = client.Room;
        bool playing = room?.phase == "playing" && Application.isFocused;
        client.Movement = playing ? new Vector2Int(
            Axis(KeyCode.A, KeyCode.LeftArrow, KeyCode.D, KeyCode.RightArrow),
            Axis(KeyCode.S, KeyCode.DownArrow, KeyCode.W, KeyCode.UpArrow)) : Vector2Int.zero;

        ground.gameObject.SetActive(room != null);
        int count = room?.players.Length ?? 0;
        for (int slot = 0; slot < players.Length; slot++)
        {
            players[slot].gameObject.SetActive(slot < count);
            pads[slot].gameObject.SetActive(slot < count);
        }
        if (room == null)
            return;
        ground.localScale = new Vector3(room.halfWidth * 2, 0.4f, room.halfWidth * 2);
        foreach (var player in room.players)
        {
            players[player.slot].position = new Vector3(player.x, 0.36f, player.z);
            pads[player.slot].position = new Vector3(player.padX, 0.04f, player.padZ);
            pads[player.slot].localScale = new Vector3(room.padRadius * 2, 0.04f, room.padRadius * 2);
        }
    }

    private static int Axis(KeyCode negative, KeyCode negativeArrow, KeyCode positive, KeyCode positiveArrow)
    {
        int left = Input.GetKey(negative) || Input.GetKey(negativeArrow) ? 1 : 0;
        int right = Input.GetKey(positive) || Input.GetKey(positiveArrow) ? 1 : 0;
        return right - left;
    }

    private void OnGUI()
    {
        var room = client?.Room;
        float panelWidth = Mathf.Min(Screen.width - 30, 350);
        float x = room == null ? (Screen.width - panelWidth) / 2 : 15;
        float y = room == null ? Mathf.Max(15, (Screen.height - 170) / 2f) : 15;
        GUILayout.BeginArea(new Rect(x, y, panelWidth, 220));
        GUILayout.BeginVertical(GUI.skin.box);
        GUILayout.Label(room == null ? "LAN Co-op" : $"Room {room.code}  •  Player {room.slot + 1}");
        GUI.enabled = client != null && !client.Busy;
        if (room == null)
        {
            GUILayout.Label("Server address");
            address = GUILayout.TextField(address, 250);
            if (GUILayout.Button("Create room"))
                client.OpenRoom(address);
            GUILayout.Label("Room code");
            code = GUILayout.TextField(code, 6);
            if (GUILayout.Button("Join"))
                client.OpenRoom(address, code);
        }
        else
        {
            string goal = room.phase switch
            {
                "waiting" => "Share the room code with the second player.",
                "complete" => "Complete! Both pads activated.",
                "time_up" => "Time ran out.",
                _ => $"{room.secondsLeft}s  •  Pads charged {room.holdProgress:P0}"
            };
            GUILayout.Label(goal);
            if (room.phase == "playing")
                GUILayout.Label("WASD or arrows. Stand on your own color together.");
            if (GUILayout.Button("Leave room"))
                client.LeaveRoom();
        }
        GUI.enabled = true;
        if (!string.IsNullOrEmpty(client?.Error))
            GUILayout.Label(client.Error);
        GUILayout.EndVertical();
        GUILayout.EndArea();
    }
}
