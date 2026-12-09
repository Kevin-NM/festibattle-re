package re.fest.guest.setup;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Local relay to a standalone server (a seedbox behind Tailscale).
 *
 * Tailscale in userspace mode hands the server every phone's connection from
 * 127.0.0.1, so the server cannot tell devices apart.  The game, its WebViews
 * and the launcher's own requests (NPC button) connect here instead; each
 * connection is forwarded with a one-line "FESTI-DEVICE <key>" preface before
 * TLS, naming this install.  TLS itself stays end to end between the game and
 * the server.
 */
final class GuestRelay {
    private static final int TIMEOUT_MS = 10000;
    private static final ExecutorService PIPES = Executors.newCachedThreadPool(work -> {
        Thread thread = new Thread(work, "Guest relay");
        thread.setDaemon(true);
        return thread;
    });
    private static GuestRelay active;

    private final InetSocketAddress upstream;
    private final byte[] preface;
    private final ServerSocket listener;

    private GuestRelay(String address, int port, String deviceKey) throws IOException {
        if (!deviceKey.matches("[0-9a-f]{64}")) {
            throw new IOException("Invalid device key");
        }
        upstream = new InetSocketAddress(address, port);
        preface = ("FESTI-DEVICE " + deviceKey + "\r\n").getBytes(StandardCharsets.US_ASCII);
        listener = new ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"));
    }

    /** Starts (or replaces) the relay to address:port; returns its local port. */
    static synchronized int start(String address, int port, String deviceKey) throws IOException {
        if (active != null) {
            active.close();
        }
        active = new GuestRelay(address, port, deviceKey);
        GuestRelay relay = active;
        PIPES.execute(relay::accept);
        return relay.listener.getLocalPort();
    }

    private void accept() {
        while (!listener.isClosed()) {
            try {
                Socket client = listener.accept();
                PIPES.execute(() -> forward(client));
            } catch (IOException closed) {
                return;
            }
        }
    }

    private void forward(Socket client) {
        Socket server = new Socket();
        try {
            server.connect(upstream, TIMEOUT_MS);
            server.setTcpNoDelay(true);
            client.setTcpNoDelay(true);
            OutputStream toServer = server.getOutputStream();
            toServer.write(preface);
            toServer.flush();
        } catch (IOException unreachable) {
            closeQuietly(client);
            closeQuietly(server);
            return;
        }
        AtomicInteger finished = new AtomicInteger();
        PIPES.execute(() -> pipe(client, server, finished));
        pipe(server, client, finished);
    }

    /**
     * Copies one direction; at its end passes the end on (half close).  The
     * sockets close once both directions are done, or at once on an error.
     */
    private static void pipe(Socket from, Socket to, AtomicInteger finished) {
        byte[] buffer = new byte[64 * 1024];
        try {
            InputStream input = from.getInputStream();
            OutputStream output = to.getOutputStream();
            int count;
            while ((count = input.read(buffer)) != -1) {
                output.write(buffer, 0, count);
            }
            to.shutdownOutput();
            if (finished.incrementAndGet() < 2) {
                return;
            }
        } catch (IOException ended) {
            // Fall through: an error ends both directions.
        }
        closeQuietly(from);
        closeQuietly(to);
    }

    private static void closeQuietly(Socket socket) {
        try {
            socket.close();
        } catch (IOException ignored) {
            // Already gone.
        }
    }

    private void close() {
        try {
            listener.close();
        } catch (IOException ignored) {
            // The listener is gone already.
        }
    }
}
