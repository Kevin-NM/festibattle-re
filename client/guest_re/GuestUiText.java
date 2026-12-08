package re.fest.guest.setup;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.function.IntConsumer;
import java.util.regex.Pattern;
import javax.net.ssl.HttpsURLConnection;

/**
 * Puts the asset manifest and UI text bundles of the chosen language into the
 * game cache. The game never downloads assets itself: it reads them from
 * cache/caches/<path>.<version>, and it deletes manifests it stops using.
 */
final class GuestUiText {
    private static final Pattern CACHE_PATH = Pattern.compile(
        "(?:__manifests/manifest\\.abbm|(?:lang_ja|scenario/data|tutorial/dialogdata"
            + "|tutorial/commentatordialogdata|result|ui/battleevent)"
            + "/[a-z0-9_/]+(?: [a-z0-9_/]+)*\\.ab)\\.[0-9a-f]{32}");
    // The server percent-encodes URLs: one tutorial bundle name has a space.
    private static final Pattern URL_PATH = Pattern.compile("/assets/a/[A-Za-z0-9_/.%-]+");
    private static final Pattern MD5 = Pattern.compile("[0-9a-f]{32}");
    private static final long MAX_FILE_BYTES = 64L << 20;

    private GuestUiText() {}

    /** Installs the files listed in the server's game-language answer. */
    static void install(Path cache, JSONObject answer, IntConsumer progress) throws IOException {
        JSONArray files = answer.optJSONArray("files");
        if (files == null) {
            return;  // A server without UI text support keeps the installed manifest.
        }
        try {
            for (int i = 0; i < files.length(); i++) {
                JSONObject file = files.getJSONObject(i);
                String name = file.getString("cache");
                String url = file.getString("url");
                long size = file.getLong("size");
                String md5 = file.getString("md5");
                if (!CACHE_PATH.matcher(name).matches() || !URL_PATH.matcher(url).matches()
                        || url.contains("..") || !MD5.matcher(md5).matches()
                        || size < 0 || size > MAX_FILE_BYTES) {
                    throw new IOException("Invalid UI text file entry");
                }
                Path target = cache.resolve(name);
                if (!matches(target, size, md5)) {
                    download(url, target, size, md5);
                }
                progress.accept((i + 1) * 100 / files.length());
            }
        } catch (JSONException invalid) {
            throw new IOException("Invalid UI text file list", invalid);
        }
    }

    private static boolean matches(Path file, long size, String md5) throws IOException {
        if (!Files.isRegularFile(file) || Files.size(file) != size) {
            return false;
        }
        MessageDigest digest = md5();
        try (InputStream input = Files.newInputStream(file)) {
            byte[] buffer = new byte[1 << 16];
            int count;
            while ((count = input.read(buffer)) != -1) {
                digest.update(buffer, 0, count);
            }
        }
        return hex(digest.digest()).equals(md5);
    }

    private static void download(String url, Path target, long size, String md5) throws IOException {
        Files.createDirectories(target.getParent());
        Path part = target.resolveSibling(target.getFileName() + ".part");
        HttpsURLConnection request = GuestWebRoute.openGameApi(url);
        try {
            request.setReadTimeout(30000);
            if (request.getResponseCode() != 200) {
                throw new IOException("UI text download returned HTTP " + request.getResponseCode());
            }
            MessageDigest digest = md5();
            long total = 0;
            try (InputStream input = request.getInputStream(); OutputStream output = Files.newOutputStream(part)) {
                byte[] buffer = new byte[1 << 16];
                int count;
                while ((count = input.read(buffer)) != -1) {
                    total += count;
                    if (total > size) {
                        throw new IOException("UI text download is larger than expected");
                    }
                    digest.update(buffer, 0, count);
                    output.write(buffer, 0, count);
                }
            }
            if (total != size || !hex(digest.digest()).equals(md5)) {
                throw new IOException("UI text download does not match the server's list");
            }
            Files.move(part, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            request.disconnect();
            Files.deleteIfExists(part);
        }
    }

    private static MessageDigest md5() {
        try {
            return MessageDigest.getInstance("MD5");
        } catch (NoSuchAlgorithmException missing) {
            throw new IllegalStateException(missing);
        }
    }

    private static String hex(byte[] bytes) {
        StringBuilder text = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) {
            text.append(Character.forDigit((value >> 4) & 15, 16)).append(Character.forDigit(value & 15, 16));
        }
        return text.toString();
    }
}
