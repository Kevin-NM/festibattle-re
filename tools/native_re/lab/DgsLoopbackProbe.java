import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.HashMap;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.UUID;
import org.json.JSONObject;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/** Disposable HTTP fixture for the emulator's loopback interface. */
public final class DgsLoopbackProbe {
    private static final int PORT = 12289;
    private static final int AGONES_PORT = 9358;
    private static final int OPEN_MATCH_PORT = 51504;
    // Keep Ready visible across several of the native server's three-second polls.
    private static final long ALLOCATION_DELAY = TimeUnit.SECONDS.toNanos(15);
    private static final long WATCH_DURATION = TimeUnit.SECONDS.toNanos(125);
    private static final String PROVISION = "/internal/dgs/provision";
    private static final String CHECK = "/internal/dgs/check-fixed-data-version";
    private static final String LOAD = "/internal/dgs/load-fixed-data";
    private static final String CDN_LOAD = "/api/fixed-data/load";
    private static final String MATCH_PROVISION = "/internal/dgs/match-provision";
    private static final String MATCH_READY = "/internal/dgs/match-ready";
    private static final String CHECK_VERSION = "/internal/dgs/check-version";
    private static final String PING = "/internal/system/ping";
    private static final Pattern CACHE_ASSET = Pattern.compile("(.+)\\.(ab|abbm)\\.([0-9a-f]{32})");
    private static final Pattern ARCHIVE_ASSET = Pattern.compile("(.+)_([0-9a-f]{32})\\.(ab|abbm)");
    private static final Pattern OPEN_MATCH_TICKET = Pattern.compile("/v1/frontendservice/tickets/([0-9a-f-]{36})");

    private final Path root;
    private final int dataVersion;
    private final String assetHash;
    private final List<ZipFile> assetZips = new ArrayList<>();
    private final ExecutorService workers = Executors.newFixedThreadPool(12);
    private final String allocationAnnotations;
    private volatile boolean gameServerReady;
    private volatile Long readyAdvertisedAt;
    private volatile boolean matchProvisioned;
    private int expectedPlayers = 2;
    private boolean expectDummies;
    private final Set<Integer> joinedPlayers = ConcurrentHashMap.newKeySet();
    private volatile boolean dummiesJoined;
    private volatile boolean matchingFinished;

    private DgsLoopbackProbe(Path root) throws IOException {
        this.root = root.toRealPath();
        Files.deleteIfExists(this.root.resolve("match-state.json"));
        Files.deleteIfExists(this.root.resolve("match-result.msgpack"));
        dataVersion = Integer.parseInt(new String(Files.readAllBytes(root.resolve("version.txt")),
                                                  StandardCharsets.US_ASCII).trim());
        assetHash = new String(Files.readAllBytes(root.resolve("asset-hash.txt")), StandardCharsets.US_ASCII).trim();
        Path allocation = root.resolve("alloc-annotations.json");
        allocationAnnotations = Files.isRegularFile(allocation)
                ? new String(Files.readAllBytes(allocation), StandardCharsets.US_ASCII) : null;
        for (String apk : Files.readAllLines(root.resolve("asset-zips.txt"), StandardCharsets.US_ASCII)) {
            assetZips.add(new ZipFile(apk));
        }
        System.out.println("[DGS emulator] readable asset split count " + assetZips.size());
    }

    private synchronized void publishMatchState() throws Exception {
        JSONObject annotations = new JSONObject(new String(Files.readAllBytes(root.resolve("alloc-annotations.json")),
                                                           StandardCharsets.UTF_8));
        JSONObject state = new JSONObject();
        state.put("match_id", annotations.getString("roomId"));
        state.put("room_code", annotations.getString("roomCode"));
        state.put("joined", new org.json.JSONArray(new ArrayList<Integer>(joinedPlayers)));
        state.put("dummies_joined", dummiesJoined);
        state.put("finished", matchingFinished);
        Path pending = root.resolve("match-state.pending");
        Files.write(pending, state.toString().getBytes(StandardCharsets.UTF_8));
        Files.move(pending, root.resolve("match-state.json"), StandardCopyOption.ATOMIC_MOVE,
                   StandardCopyOption.REPLACE_EXISTING);
    }

    private boolean rosterAdmitted() {
        return matchProvisioned && joinedPlayers.size() == expectedPlayers && (!expectDummies || dummiesJoined);
    }

    private static String line(InputStream input) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        for (int count = 0; count < 8192; count++) {
            int value = input.read();
            if (value < 0 || value == '\n') {
                return bytes.toString("US-ASCII").replace("\r", "");
            }
            bytes.write(value);
        }
        throw new IOException("HTTP line too long");
    }

    private static Map<String, Integer> tableFields(DataInputStream input) throws IOException {
        int map = input.readUnsignedByte();
        if (map != 0x82) {
            throw new IOException("Unexpected table request map");
        }
        Map<String, Integer> fields = new HashMap<>();
        for (int entry = 0; entry < 2; entry++) {
            int key = input.readUnsignedByte();
            if (key < 0xa0 || key > 0xbf) {
                throw new IOException("Unexpected table request key");
            }
            byte[] name = new byte[key & 31];
            input.readFully(name);
            int format = input.readUnsignedByte();
            int value;
            switch (format) {
                case 0xcc: value = input.readUnsignedByte(); break;
                case 0xcd: value = input.readUnsignedShort(); break;
                case 0xce: case 0xd2: value = input.readInt(); break;
                case 0xd1: value = input.readShort(); break;
                default:
                    if (format > 127) {
                        throw new IOException("Unexpected table request integer");
                    }
                    value = format;
            }
            fields.put(new String(name, StandardCharsets.US_ASCII), value);
        }
        return fields;
    }

    private static Map<String, Integer> queryFields(URI url) {
        Map<String, Integer> fields = new HashMap<>();
        if (url.getRawQuery() == null) {
            return fields;
        }
        for (String part : url.getRawQuery().split("&")) {
            String[] pair = part.split("=", 2);
            if (pair.length == 2 && (pair[0].equals("dataVersion") || pair[0].equals("dataType"))) {
                fields.put(pair[0], Integer.valueOf(pair[1]));
            }
        }
        return fields;
    }

    private Path table(Map<String, Integer> fields) {
        if (fields.getOrDefault("dataVersion", -1) != dataVersion) {
            return null;
        }
        return root.resolve("tables").resolve(fields.getOrDefault("dataType", -1) + ".msgpack");
    }

    private boolean hasAllocationField(byte[] body, String field) throws IOException {
        byte[] marker = Files.readAllBytes(root.resolve("alloc-" + field + ".msgpack"));
        for (int offset = 0; offset <= body.length - marker.length; offset++) {
            int index = 0;
            while (index < marker.length && body[offset + index] == marker[index]) {
                index++;
            }
            if (index == marker.length) {
                return true;
            }
        }
        return false;
    }

    private void respond(Socket socket) {
        try (Socket client = socket) {
            client.setSoTimeout(5000);
            DataInputStream input = new DataInputStream(new BufferedInputStream(client.getInputStream()));
            String[] request = line(input).split(" ");
            if (request.length != 3) {
                return;
            }
            int length = 0;
            String header = line(input);
            for (int number = 0; !header.isEmpty(); number++) {
                if (number > 48) {
                    throw new IOException("Too many HTTP headers");
                }
                if (header.regionMatches(true, 0, "Content-Length:", 0, 15)) {
                    length = Integer.parseInt(header.substring(15).trim());
                }
                header = line(input);
            }
            String method = request[0];
            URI url = URI.create(request[1]);
            String path = url.getPath();
            String label = "unrecognized route";
            String contentType = "application/msgpack";
            Path body = null;
            ZipFile bodyZip = null;
            ZipEntry bodyEntry = null;
            if (client.getLocalPort() == OPEN_MATCH_PORT) {
                if (length < 0 || length > 65536) {
                    throw new IOException("Unexpected Open Match request length");
                }
                byte[] requestBody = new byte[length];
                input.readFully(requestBody);
                contentType = "application/json";
                Path openMatch = root.resolve("open-match");
                String backfill = new String(Files.readAllBytes(openMatch.resolve("backfill.txt")), StandardCharsets.US_ASCII);
                String backfillPath = "/v1/frontendservice/backfills/" + backfill;
                Matcher ticket = OPEN_MATCH_TICKET.matcher(path);
                if (method.equals("GET") && ticket.matches()) {
                    label = "Open Match get ticket";
                    body = openMatch.resolve(ticket.group(1) + ".json");
                } else if (method.equals("POST") && path.equals(backfillPath + "/acknowledge")) {
                    label = "Open Match acknowledge backfill";
                    body = openMatch.resolve("ack.json");
                } else if (method.equals("DELETE") && path.equals(backfillPath)) {
                    label = "Open Match delete backfill";
                    body = openMatch.resolve("empty.json");
                } else if (method.equals("POST") && path.equals("/v1/frontendservice/backfills")) {
                    label = "Open Match create backfill";
                    Files.write(openMatch.resolve("last-create.json"), requestBody);
                    JSONObject requestObject = new JSONObject(new String(requestBody, StandardCharsets.UTF_8));
                    JSONObject newBackfill = requestObject.getJSONObject("backfill");
                    String newId = UUID.randomUUID().toString();
                    newBackfill.put("id", newId);
                    newBackfill.put("generation", "1");
                    Files.write(openMatch.resolve("create.json"), newBackfill.toString().getBytes(StandardCharsets.UTF_8));
                    JSONObject acknowledgement = new JSONObject();
                    acknowledgement.put("backfill", newBackfill);
                    acknowledgement.put("tickets", new org.json.JSONArray());
                    Files.write(openMatch.resolve("ack.json"), acknowledgement.toString().getBytes(StandardCharsets.UTF_8));
                    Files.write(openMatch.resolve("backfill.txt"), newId.getBytes(StandardCharsets.US_ASCII));
                    body = openMatch.resolve("create.json");
                } else if ((method.equals("PUT") || method.equals("PATCH")) && path.equals(backfillPath)) {
                    label = "Open Match update backfill";
                    body = openMatch.resolve("create.json");
                } else {
                    label = "Open Match unrecognized route";
                }
            } else if (method.equals("POST") && length >= 0
                    && length <= (path.equals("/internal/dgs/battle-finish") ? 65536 : 2048)) {
                byte[] requestBody = new byte[length];
                input.readFully(requestBody);
                switch (path) {
                    case PROVISION: label = path; body = root.resolve("provision.msgpack"); break;
                    case CHECK: label = path; body = root.resolve("check.msgpack"); break;
                    case CHECK_VERSION: case PING: label = path; body = root.resolve("empty.msgpack"); break;
                    case LOAD:
                        label = path;
                        body = table(tableFields(new DataInputStream(new java.io.ByteArrayInputStream(requestBody))));
                        break;
                    case MATCH_PROVISION:
                        label = path;
                        if (agonesState().equals("Allocated")
                                && hasAllocationField(requestBody, "match")
                                && hasAllocationField(requestBody, "room")
                                && hasAllocationField(requestBody, "rule")) {
                            body = root.resolve("match-provision.msgpack");
                            Path fixtureRoster = root.resolve("fixture-roster.json");
                            if (Files.isRegularFile(fixtureRoster)) {
                                JSONObject counts = new JSONObject(new String(Files.readAllBytes(fixtureRoster),
                                                                               StandardCharsets.UTF_8));
                                expectedPlayers = counts.getInt("humans");
                                expectDummies = counts.getInt("npcs") > 0;
                            }
                            matchProvisioned = true;
                        }
                        break;
                    case MATCH_READY:
                        label = path;
                        if (matchProvisioned && hasAllocationField(requestBody, "match")) {
                            body = root.resolve("empty.msgpack");
                            publishMatchState();
                            Files.write(root.resolve("match-ready.txt"), new byte[]{1});
                        }
                        break;
                    case "/internal/dgs/match-player-joined":
                        label = path;
                        if (matchProvisioned && hasAllocationField(requestBody, "match")) {
                            for (int player = 0; player < expectedPlayers; player++) {
                                if (hasAllocationField(requestBody, "player-" + player)) {
                                    body = root.resolve("joined-" + player + ".msgpack");
                                    joinedPlayers.add(player);
                                    publishMatchState();
                                    break;
                                }
                            }
                        }
                        break;
                    case "/internal/dgs/finish-matching":
                        label = path;
                        if (rosterAdmitted() && hasAllocationField(requestBody, "match")) {
                            body = root.resolve("finish-matching.msgpack");
                            matchingFinished = true;
                            publishMatchState();
                        }
                        break;
                    case "/internal/dgs/join-dummy-players":
                        label = path;
                        if (matchProvisioned && hasAllocationField(requestBody, "match")) {
                            Path dummies = root.resolve("dummy-players.msgpack");
                            if (Files.isRegularFile(dummies)) {
                                body = dummies;
                                dummiesJoined = true;
                                publishMatchState();
                            } else {
                                body = root.resolve("no-dummy-players.msgpack");
                            }
                        }
                        break;
                    case "/internal/dgs/match-player-ticket-timed-out":
                        label = path;
                        if (matchProvisioned && hasAllocationField(requestBody, "match")) {
                            body = root.resolve("empty.msgpack");
                        }
                        break;
                    case "/internal/dgs/battle-start":
                    case "/internal/dgs/update-battle-status":
                    case "/internal/dgs/match-player-disconnected":
                        label = path;
                        if (rosterAdmitted() && hasAllocationField(requestBody, "match")) {
                            body = root.resolve("empty.msgpack");
                        }
                        break;
                    case "/internal/dgs/battle-finish":
                        label = path;
                        if (matchingFinished && hasAllocationField(requestBody, "match")) {
                            Path pending = root.resolve("match-result.pending");
                            Files.write(pending, requestBody);
                            Files.move(pending, root.resolve("match-result.msgpack"), StandardCopyOption.ATOMIC_MOVE,
                                       StandardCopyOption.REPLACE_EXISTING);
                            body = root.resolve("empty.msgpack");
                        }
                        break;
                    default: break;
                }
            } else if (method.equals("GET") || method.equals("HEAD")) {
                if (path.equals(CHECK)) {
                    label = path;
                    body = root.resolve("check.msgpack");
                } else if (path.equals(CHECK_VERSION) || path.equals(PING)) {
                    label = path;
                    body = root.resolve("empty.msgpack");
                } else if (path.equals(CDN_LOAD) || path.equals(LOAD)) {
                    label = path;
                    body = table(queryFields(url));
                } else if (path.endsWith("/manifest.abbm." + assetHash)
                        || path.endsWith("/manifest_" + assetHash + ".abbm")) {
                    label = "asset manifest";
                    body = root.resolve("a/__manifests/manifest_" + assetHash + ".abbm");
                    contentType = "application/octet-stream";
                } else if (path.contains("/a/") || path.startsWith("/__manifests/") || path.startsWith("/__settings/")) {
                    Path assets = root.resolve("a");
                    int assetsAt = path.indexOf("/a/");
                    String relative = assetsAt < 0 ? path.substring(1) : path.substring(assetsAt + 3);
                    label = relative.startsWith("__settings/") ? "asset settings" : "asset archive";
                    if (relative.matches("[0-9a-f]{32}/(?:catalogs\\.bin|[0-9a-f]{2}/[0-9a-f]{32})")) {
                        assets = root.resolve("contents/a");
                        label = relative.endsWith("/catalogs.bin") ? "content catalog" : "content archive";
                    }
                    Matcher versioned = CACHE_ASSET.matcher(relative);
                    if (versioned.matches()) {
                        relative = versioned.group(1) + "_" + versioned.group(3) + "." + versioned.group(2);
                    }
                    Path candidate = assets.resolve(relative).normalize();
                    if (candidate.startsWith(assets)) {
                        body = candidate;
                        contentType = "application/octet-stream";
                        if (label.equals("asset archive") && !Files.isRegularFile(candidate)) {
                            Matcher archived = ARCHIVE_ASSET.matcher(relative);
                            if (archived.matches()) {
                                String entryName = "assets/guest-cache/" + archived.group(1) + "."
                                        + archived.group(3) + "." + archived.group(2);
                                for (ZipFile zip : assetZips) {
                                    ZipEntry entry = zip.getEntry(entryName);
                                    if (entry != null) {
                                        bodyZip = zip;
                                        bodyEntry = entry;
                                        break;
                                    }
                                }
                            }
                            if (bodyEntry != null) {
                                label = "installed asset archive";
                            } else if (relative.matches("[A-Za-z0-9_./-]{1,180}")
                                    && !relative.toLowerCase(java.util.Locale.ROOT).matches(
                                            ".*(token|secret|credential|password|auth|private|access.key).*")) {
                                label = "asset archive " + relative;
                            }
                        }
                    }
                }
            }
            boolean found = bodyEntry != null || (body != null && Files.isRegularFile(body));
            long size = bodyEntry != null ? bodyEntry.getSize() : found ? Files.size(body) : 0;
            OutputStream output = client.getOutputStream();
            String status = found ? "200 OK" : "404 Not Found";
            String response = "HTTP/1.0 " + status + "\r\nContent-Type: " + contentType
                    + "\r\nContent-Length: " + size + "\r\nConnection: close\r\n\r\n";
            output.write(response.getBytes(StandardCharsets.US_ASCII));
            if (found && !method.equals("HEAD")) {
                if (bodyEntry == null) {
                    Files.copy(body, output);
                } else {
                    try (InputStream archive = bodyZip.getInputStream(bodyEntry)) {
                        byte[] buffer = new byte[32768];
                        int count;
                        while ((count = archive.read(buffer)) != -1) {
                            output.write(buffer, 0, count);
                        }
                    }
                }
            }
            output.flush();
            if (label.equals("unrecognized route") && path.matches("(?:/[a-z-]{1,30}){1,6}")
                    && !path.matches(".*(?:token|secret|credential|password|auth|sign|private).*")) {
                label = path;
            }
            if (label.equals("unrecognized route") && path.contains("__manifests/")) {
                label = "unrecognized asset manifest";
            }
            String operation = method.matches("GET|HEAD|POST|DELETE") ? method : "other";
            System.out.println("[DGS emulator] " + operation + " " + label + " -> " + status);
        } catch (EOFException e) {
            System.out.println("[DGS emulator] incomplete request");
        } catch (Exception e) {
            System.out.println("[DGS emulator] " + e.getClass().getSimpleName());
        }
    }

    private String agonesState() {
        if (!gameServerReady) {
            return "Starting";
        }
        Long advertisedAt = readyAdvertisedAt;
        return allocationAnnotations != null && !Files.exists(root.resolve("allocation-hold")) && advertisedAt != null
                && System.nanoTime() - advertisedAt >= ALLOCATION_DELAY
                ? "Allocated" : "Ready";
    }

    private synchronized void recordAgonesResponse(String state) {
        if (state.equals("Ready") && readyAdvertisedAt == null) {
            readyAdvertisedAt = System.nanoTime();
        }
    }

    private String gameServer(String state) {
        String annotations = allocationAnnotations;
        if (state.equals("Allocated")) {
            try {
                annotations = new String(Files.readAllBytes(root.resolve("alloc-annotations.json")), StandardCharsets.US_ASCII);
            } catch (IOException error) {
                throw new IllegalStateException("Allocation data unavailable", error);
            }
        }
        return gameServer(state, state.equals("Allocated") ? annotations : "{}");
    }

    private void watchAgones(OutputStream output) throws IOException {
        output.write(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n")
            .getBytes(StandardCharsets.US_ASCII));
        long start = System.nanoTime();
        String lastState = "";
        while (System.nanoTime() - start < WATCH_DURATION) {
            String state = agonesState();
            if (!state.equals(lastState)) {
                byte[] update = ("{\"result\":" + gameServer(state) + "}\n").getBytes(StandardCharsets.US_ASCII);
                output.write((Integer.toHexString(update.length) + "\r\n").getBytes(StandardCharsets.US_ASCII));
                output.write(update);
                output.write("\r\n".getBytes(StandardCharsets.US_ASCII));
                output.flush();
                recordAgonesResponse(state);
                lastState = state;
                System.out.println("[DGS emulator] Agones GET /watch/gameserver " + state + " -> 200 OK");
            }
            try {
                Thread.sleep(200);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        output.write("0\r\n\r\n".getBytes(StandardCharsets.US_ASCII));
        output.flush();
    }

    private void observeAgones(Socket connection) {
        try (Socket socket = connection) {
            socket.setSoTimeout(6000);
            DataInputStream input = new DataInputStream(new BufferedInputStream(socket.getInputStream()));
            String[] request = line(input).split(" ");
            if (request.length != 3) {
                return;
            }
            int length = 0;
            String header = line(input);
            for (int number = 0; !header.isEmpty(); number++) {
                if (number > 48) {
                    throw new IOException("Too many SDK headers");
                }
                if (header.regionMatches(true, 0, "Content-Length:", 0, 15)) {
                    length = Integer.parseInt(header.substring(15).trim());
                }
                header = line(input);
            }
            if (length < 0 || length > 2048) {
                throw new IOException("Unexpected SDK request length");
            }
            input.readFully(new byte[length]);
            String operation = request[0] + " " + request[1];
            OutputStream output = socket.getOutputStream();
            boolean found = true;
            String body = "{}";
            String reportedState = "";
            switch (operation) {
                case "POST /ready":
                    gameServerReady = true;
                    break;
                case "POST /health":
                    break;
                case "GET /gameserver":
                    reportedState = agonesState();
                    body = gameServer(reportedState);
                    operation += " " + reportedState;
                    break;
                case "GET /watch/gameserver":
                    watchAgones(output);
                    return;
                default:
                    found = false;
                    operation = "unhandled SDK route";
            }
            String status = found ? "200 OK" : "404 Not Found";
            byte[] data = body.getBytes(StandardCharsets.US_ASCII);
            String responseHeader = "HTTP/1.1 " + status + "\r\nContent-Type: application/json\r\nContent-Length: "
                + data.length + "\r\nConnection: close\r\n\r\n";
            output.write(responseHeader.getBytes(StandardCharsets.US_ASCII));
            output.write(data);
            output.flush();
            recordAgonesResponse(reportedState);
            System.out.println("[DGS emulator] Agones " + operation + " -> " + status);
        } catch (IOException | IllegalArgumentException e) {
            System.out.println("[DGS emulator] Agones " + e.getClass().getSimpleName());
        }
    }

    private String gameServer(String state, String annotations) {
        int version = state.equals("Allocated") ? 3 : state.equals("Ready") ? 2 : 1;
        return "{\"object_meta\":{\"name\":\"lan-probe\",\"namespace\":\"local\",\"uid\":\"lan-probe\","
            + "\"resource_version\":\"" + version + "\",\"generation\":\"1\",\"creation_timestamp\":\"1700000000\","
            + "\"labels\":{},\"annotations\":" + annotations + "},"
            + "\"spec\":{\"health\":{\"disabled\":true,\"period_seconds\":5,\"failure_threshold\":3,\"initial_delay_seconds\":5}},"
            + "\"status\":{\"state\":\"" + state + "\",\"address\":\"127.0.0.1\","
            + "\"addresses\":[{\"type\":\"InternalIP\",\"address\":\"127.0.0.1\"}],"
            + "\"ports\":[{\"name\":\"udp\",\"port\":7979},{\"name\":\"tcp\",\"port\":17911}]}}";
    }

    private void listen(String host, int port) throws IOException {
        ServerSocket server = new ServerSocket(port, 32, InetAddress.getByName(host));
        if (port == PORT) {
            System.out.println("[DGS emulator] ready " + host);
        } else if (port == AGONES_PORT) {
            System.out.println("[DGS emulator] Agones observer ready " + host);
        } else {
            System.out.println("[DGS emulator] Open Match ready " + host);
        }
        workers.execute(() -> {
            try {
                while (!server.isClosed()) {
                    Socket connection = server.accept();
                    workers.execute(() -> {
                        if (port == AGONES_PORT) {
                            observeAgones(connection);
                        } else {
                            respond(connection);
                        }
                    });
                }
            } catch (IOException e) {
                System.out.println("[DGS emulator] listener stopped");
            }
        });
    }

    public static void main(String[] args) throws IOException {
        DgsLoopbackProbe probe = new DgsLoopbackProbe(Paths.get(args[0]));
        if (args.length == 2 && args[1].equals("agones")) {
            probe.listen("127.0.0.1", AGONES_PORT);
            probe.listen("::1", AGONES_PORT);
            if (probe.allocationAnnotations != null) {
                probe.listen("127.0.0.1", OPEN_MATCH_PORT);
                probe.listen("::1", OPEN_MATCH_PORT);
            }
        }
        probe.listen("127.0.0.1", PORT);
        probe.listen("::1", PORT);
    }
}
