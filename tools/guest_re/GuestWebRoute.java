package re.fest.guest.setup;

import androidx.webkit.ProxyConfig;
import androidx.webkit.ProxyController;
import androidx.webkit.WebViewFeature;

import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executor;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;
import javax.net.ssl.HttpsURLConnection;

/** Routes the embedded WebView to the same local HTTPS server as the game API. */
final class GuestWebRoute {
    private static final Pattern CONNECT = Pattern.compile(
        "CONNECT (api|app|asset|image)\\.gvg\\.colopl\\.jp:443 HTTP/1\\.[01]",
        Pattern.CASE_INSENSITIVE);
    private static final int TIMEOUT_MS = 5000;
    private static final int MAX_HEADER_BYTES = 8192;
    private static GuestWebRoute active;

    private final InetSocketAddress upstream;
    private final ServerSocket listener;
    private final ThreadPoolExecutor tunnels = new ThreadPoolExecutor(
        0, 12, 30, TimeUnit.SECONDS, new SynchronousQueue<>(),
        work -> daemon(work, "Guest WebView tunnel"));

    private GuestWebRoute(String address, int port) throws IOException {
        upstream = new InetSocketAddress(address, port);
        listener = new ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"));
    }

    static void configure(String address, int port, Executor callback, Runnable ready) throws IOException {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.PROXY_OVERRIDE)) {
            throw new IOException("WebView routing is unavailable");
        }
        GuestWebRoute route = new GuestWebRoute(address, port);
        daemon(route::accept, "Guest WebView listener").start();
        ProxyConfig config = new ProxyConfig.Builder()
            .addProxyRule("http://127.0.0.1:" + route.listener.getLocalPort())
            .removeImplicitRules()
            .build();
        try {
            ProxyController.getInstance().setProxyOverride(config, callback, () -> {
                if (active != null) {
                    active.close();
                }
                active = route;
                ready.run();
            });
        } catch (RuntimeException failure) {
            route.close();
            throw new IOException("WebView routing failed", failure);
        }
    }

    static HttpsURLConnection openGameApi(String path) throws IOException {
        GuestWebRoute route = active;
        if (route == null) {
            throw new IOException("The local game route is unavailable");
        }
        URL url = new URL("https://api.gvg.colopl.jp" + path);
        Proxy proxy = new Proxy(Proxy.Type.HTTP, route.listener.getLocalSocketAddress());
        HttpsURLConnection connection = (HttpsURLConnection) url.openConnection(proxy);
        connection.setConnectTimeout(TIMEOUT_MS);
        connection.setReadTimeout(TIMEOUT_MS);
        connection.setInstanceFollowRedirects(false);
        return connection;
    }

    private void accept() {
        while (!listener.isClosed()) {
            try {
                Socket client = listener.accept();
                try {
                    tunnels.execute(() -> tunnel(client));
                } catch (RejectedExecutionException busy) {
                    client.close();
                }
            } catch (IOException disconnected) {
                close();
            }
        }
    }

    private void tunnel(Socket client) {
        try (Socket browser = client; Socket server = new Socket()) {
            browser.setSoTimeout(TIMEOUT_MS);
            InputStream browserInput = new BufferedInputStream(browser.getInputStream());
            if (!allowedRequest(browserInput)) {
                respond(browser, "403 Forbidden");
                return;
            }
            try {
                server.connect(upstream, TIMEOUT_MS);
            } catch (IOException unavailable) {
                respond(browser, "502 Bad Gateway");
                return;
            }
            respond(browser, "200 Connection Established");
            browser.setSoTimeout(60000);
            server.setSoTimeout(60000);
            daemon(() -> copy(browserInput, server), "Guest WebView upload").start();
            copy(server.getInputStream(), browser);
        } catch (IOException disconnected) {
            // The WebView handles connection errors through its regular UI.
        }
    }

    private static boolean allowedRequest(InputStream input) throws IOException {
        byte[] header = new byte[MAX_HEADER_BYTES];
        for (int i = 0; i < header.length; i++) {
            int value = input.read();
            if (value == -1) {
                return false;
            }
            header[i] = (byte) value;
            if (i >= 3 && header[i - 3] == '\r' && header[i - 2] == '\n'
                    && header[i - 1] == '\r' && value == '\n') {
                String text = new String(header, 0, i + 1, StandardCharsets.US_ASCII);
                return CONNECT.matcher(text.substring(0, text.indexOf("\r\n"))).matches();
            }
        }
        return false;
    }

    private static void respond(Socket client, String status) throws IOException {
        String response = "HTTP/1.1 " + status + "\r\n\r\n";
        client.getOutputStream().write(response.getBytes(StandardCharsets.US_ASCII));
    }

    private static void copy(InputStream input, Socket destination) {
        try {
            OutputStream output = destination.getOutputStream();
            byte[] buffer = new byte[16384];
            int count;
            while ((count = input.read(buffer)) != -1) {
                output.write(buffer, 0, count);
            }
            destination.shutdownOutput();
        } catch (IOException disconnected) {
            try {
                destination.close();
            } catch (IOException ignored) {}
        }
    }

    private void close() {
        try {
            listener.close();
        } catch (IOException ignored) {}
        tunnels.shutdown();
    }

    private static Thread daemon(Runnable work, String name) {
        Thread thread = new Thread(work, name);
        thread.setDaemon(true);
        return thread;
    }
}
