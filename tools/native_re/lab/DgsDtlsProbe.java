import java.io.ByteArrayInputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import java.util.BitSet;

/** Observes the certificate presented by the native DGS over emulator loopback. */
public final class DgsDtlsProbe {
    private static int size(byte[] data, int offset) {
        return (data[offset] & 255) << 16 | (data[offset + 1] & 255) << 8 | data[offset + 2] & 255;
    }

    private static void setSize(byte[] data, int offset, int length) {
        data[offset] = (byte) (length >>> 16);
        data[offset + 1] = (byte) (length >>> 8);
        data[offset + 2] = (byte) length;
    }

    private static byte[] withCookie(byte[] hello, byte[] cookie) {
        int cookieOffset = 60 + (hello[59] & 255);
        if (hello[cookieOffset] != 0 || size(hello, 14) != hello.length - 25) {
            throw new IllegalArgumentException("Unexpected initial DTLS ClientHello");
        }
        byte[] reply = Arrays.copyOf(hello, hello.length + cookie.length);
        System.arraycopy(hello, cookieOffset + 1, reply, cookieOffset + 1 + cookie.length,
                         hello.length - cookieOffset - 1);
        System.arraycopy(cookie, 0, reply, cookieOffset + 1, cookie.length);
        reply[cookieOffset] = (byte) cookie.length;
        reply[10] = 1;
        reply[18] = 1;
        reply[11] = (byte) ((reply.length - 13) >>> 8);
        reply[12] = (byte) (reply.length - 13);
        setSize(reply, 14, reply.length - 25);
        setSize(reply, 22, reply.length - 25);
        return reply;
    }

    private static X509Certificate certificate(CertificateFactory factory, byte[] data, int offset, int length)
            throws Exception {
        return (X509Certificate) factory.generateCertificate(new ByteArrayInputStream(data, offset, length));
    }

    public static void main(String[] args) throws Exception {
        byte[] hello = Files.readAllBytes(Paths.get(args[0]));
        byte[] ca = Files.readAllBytes(Paths.get(args[1]));
        byte[] expected = Files.readAllBytes(Paths.get(args[2]));
        CertificateFactory factory = CertificateFactory.getInstance("X.509");
        X509Certificate root = certificate(factory, ca, 0, ca.length);
        X509Certificate leaf = certificate(factory, expected, 0, expected.length);
        byte[] outgoing = hello;
        byte[] incoming = new byte[16384];
        byte[] certMessage = null;
        BitSet fragments = new BitSet();
        int packets = 0;
        try (DatagramSocket socket = new DatagramSocket()) {
            socket.connect(InetAddress.getByName("127.0.0.1"), 7979);
            socket.setSoTimeout(500);
            for (int attempt = 0; attempt < 20; attempt++) {
                socket.send(new DatagramPacket(outgoing, outgoing.length));
                while (true) {
                    DatagramPacket packet = new DatagramPacket(incoming, incoming.length);
                    try {
                        socket.receive(packet);
                    } catch (SocketTimeoutException timeout) {
                        break;
                    }
                    packets++;
                    byte[] cookie = null;
                    for (int record = 0; record + 13 <= packet.getLength();) {
                        int end = record + 13 + ((incoming[record + 11] & 255) << 8 | incoming[record + 12] & 255);
                        if (end > packet.getLength()) {
                            break;
                        }
                        if (incoming[record] == 22) {
                            for (int message = record + 13; message + 12 <= end;) {
                                int total = size(incoming, message + 1);
                                int offset = size(incoming, message + 6);
                                int length = size(incoming, message + 9);
                                int body = message + 12;
                                if (body + length > end || offset + length > total) {
                                    break;
                                }
                                if (incoming[message] == 3 && offset == 0 && length >= 3) {
                                    int cookieLength = incoming[body + 2] & 255;
                                    if (3 + cookieLength <= length) {
                                        cookie = Arrays.copyOfRange(incoming, body + 3, body + 3 + cookieLength);
                                    }
                                }
                                if (incoming[message] == 11 && total >= 6 && total <= 65536) {
                                    if (certMessage == null) {
                                        certMessage = new byte[total];
                                    }
                                    if (certMessage.length != total) {
                                        throw new IllegalStateException("Inconsistent DTLS certificate fragments");
                                    }
                                    System.arraycopy(incoming, body, certMessage, offset, length);
                                    fragments.set(offset, offset + length);
                                    if (fragments.nextClearBit(0) >= total) {
                                        int leafLength = size(certMessage, 3);
                                        X509Certificate presented = certificate(factory, certMessage, 6, leafLength);
                                        presented.checkValidity();
                                        presented.verify(root.getPublicKey());
                                        if (!leaf.equals(presented)) {
                                            throw new IllegalStateException("DGS presented a different certificate");
                                        }
                                        System.out.println("Native DGS presented the new certificate over DTLS");
                                        return;
                                    }
                                }
                                message = body + length;
                            }
                        }
                        record = end;
                    }
                    if (cookie != null) {
                        outgoing = withCookie(hello, cookie);
                        break;
                    }
                }
            }
        }
        throw new IllegalStateException("New DTLS certificate not observed; UDP reply count=" + packets);
    }
}
