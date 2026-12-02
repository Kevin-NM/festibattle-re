import android.content.Context;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.HashMap;
import java.util.Map;

/** Temporary display and loopback UDP tunnel for the native battle playtest. */
public final class DgsLiveBridge {
    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        Class<?> activityThread = Class.forName("android.app.ActivityThread");
        Object thread = activityThread.getMethod("systemMain").invoke(null);
        Context system = (Context) activityThread.getMethod("getSystemContext").invoke(thread);
        Context context = system.createPackageContext("com.android.shell", 0);
        HandlerThread frames = new HandlerThread("DgsProbeFrames");
        frames.start();
        ImageReader reader = ImageReader.newInstance(640, 360, PixelFormat.RGBA_8888, 3);
        reader.setOnImageAvailableListener(source -> {
            try (Image frame = source.acquireLatestImage()) { }
        }, new Handler(frames.getLooper()));
        DisplayManager manager = (DisplayManager) context.getSystemService(Context.DISPLAY_SERVICE);
        VirtualDisplay display = manager.createVirtualDisplay("FestiDgsPlaytest", 640, 360, 160,
                reader.getSurface(), 1 | 8);
        System.out.println("DISPLAY=" + display.getDisplay().getDisplayId());
        try (ServerSocket server = new ServerSocket(17912, 1, InetAddress.getLoopbackAddress())) {
            System.out.println("BRIDGE_READY");
            while (true) {
                try (Socket connection = server.accept()) {
                    bridge(connection);
                } catch (IOException error) {
                    System.out.println("TUNNEL_CLOSED=" + error.getClass().getSimpleName());
                }
            }
        } finally {
            display.release();
            reader.close();
            frames.quitSafely();
        }
    }

    private static void bridge(Socket connection) throws IOException {
                InetAddress loopback = InetAddress.getByName("127.0.0.1");
                DataInputStream input = new DataInputStream(connection.getInputStream());
                DataOutputStream output = new DataOutputStream(connection.getOutputStream());
                Map<Integer, DatagramSocket> peers = new HashMap<>();
                try {
                    while (true) {
                        int id = input.readInt();
                        int length = input.readInt();
                        if (id < 1 || id > 8 || length < 1 || length > 65507) {
                            throw new IllegalArgumentException("Invalid bridge frame");
                        }
                        byte[] data = new byte[length];
                        input.readFully(data);
                        DatagramSocket peer = peers.get(id);
                        if (peer == null) {
                            peer = new DatagramSocket(0, loopback);
                            peers.put(id, peer);
                            DatagramSocket socket = peer;
                            new Thread(() -> {
                                try {
                                    while (!socket.isClosed()) {
                                        DatagramPacket packet = new DatagramPacket(new byte[65507], 65507);
                                        socket.receive(packet);
                                        if (packet.getPort() != 7979 || !packet.getAddress().equals(loopback)) {
                                            continue;
                                        }
                                        synchronized (output) {
                                            output.writeInt(id);
                                            output.writeInt(packet.getLength());
                                            output.write(packet.getData(), 0, packet.getLength());
                                            output.flush();
                                        }
                                    }
                                } catch (Exception error) {
                                    System.out.println("UDP_READER=" + error.getClass().getSimpleName());
                                }
                            }).start();
                        }
                        peer.send(new DatagramPacket(data, data.length, loopback, 7979));
                    }
                } finally {
                    for (DatagramSocket peer : peers.values()) peer.close();
                }
    }
}
