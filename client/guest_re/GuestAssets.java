package re.fest.guest.setup;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.IntConsumer;
import java.util.zip.CRC32;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

final class GuestAssets {
    private static final String INDEX = "guest-cache-index.tsv";
    private static final String PREFIX = "assets/guest-cache/";

    private GuestAssets() {}

    static void prepare(Context context, IntConsumer progress) throws IOException {
        File files = context.getExternalFilesDir(null);
        if (files == null) {
            throw new IOException("Guest storage is unavailable");
        }
        refreshUnityData(context, files);
        Path cache = files.toPath().resolve("cache/caches");
        Path markers = cache.resolve(".guest-assets");
        Files.createDirectories(markers);
        Path temporary = markers.resolve("copy.part");
        List<String[]> packs = readIndex(context);
        Map<String, String> installed = installedPacks(context.getApplicationInfo());
        for (String[] pack : packs) {
            if (!installed.containsKey(pack[0])) {
                throw new IOException("Missing Android split " + pack[0]);
            }
        }
        int completed = 0;
        try {
            for (String[] pack : packs) {
                Path marker = markers.resolve(pack[0]);
                byte[] version = pack[1].getBytes(StandardCharsets.US_ASCII);
                if (!Files.exists(marker) || !Arrays.equals(Files.readAllBytes(marker), version)) {
                    unpack(installed.get(pack[0]), cache, temporary, Integer.parseInt(pack[2]), pack[1]);
                    Files.write(temporary, version);
                    Files.move(temporary, marker, StandardCopyOption.ATOMIC_MOVE,
                               StandardCopyOption.REPLACE_EXISTING);
                }
                progress.accept(++completed * 100 / packs.size());
            }
        } finally {
            Files.deleteIfExists(temporary);
        }
    }

    /**
     * Unity copies global-metadata.dat out of the APK once and reuses the copy
     * while unity.ver keeps the same build GUID.  Guest updates patch that file
     * without changing the GUID, so drop the stamp after an update and let
     * Unity copy the installed version again.
     */
    private static void refreshUnityData(Context context, File files) throws IOException {
        File stamp = new File(files, "il2cpp/unity.ver");
        if (!stamp.isFile()) {
            return;
        }
        long updated;
        try {
            updated = context.getPackageManager().getPackageInfo(context.getPackageName(), 0).lastUpdateTime;
        } catch (PackageManager.NameNotFoundException e) {
            throw new IOException("Guest package is unavailable", e);
        }
        if (stamp.lastModified() < updated && !stamp.delete()) {
            throw new IOException("Cannot refresh Unity data after the update");
        }
    }

    private static List<String[]> readIndex(Context context) throws IOException {
        List<String[]> packs = new ArrayList<>();
        Set<String> names = new HashSet<>();
        try (BufferedReader text = new BufferedReader(new InputStreamReader(
                context.getAssets().open(INDEX), StandardCharsets.US_ASCII))) {
            String line;
            while ((line = text.readLine()) != null) {
                String[] pack = line.split("\t", -1);
                if (pack.length != 3 || !pack[0].matches("GuestCacheAssets[0-9]{2}")
                        || !pack[1].matches("[0-9a-f]{64}") || !pack[2].matches("[1-9][0-9]{0,4}")
                        || !names.add(pack[0])) {
                    throw new IOException("Invalid Guest asset index");
                }
                packs.add(pack);
            }
        }
        if (packs.isEmpty()) {
            throw new IOException("Empty Guest asset index");
        }
        return packs;
    }

    private static Map<String, String> installedPacks(ApplicationInfo application) throws IOException {
        String[] names = application.splitNames;
        String[] files = application.splitSourceDirs;
        if (names == null || files == null || names.length != files.length) {
            throw new IOException("Guest APK splits are missing");
        }
        Map<String, String> installed = new HashMap<>();
        for (int index = 0; index < names.length; index++) {
            installed.put(names[index], files[index]);
        }
        return installed;
    }

    private static void unpack(String apk, Path cache, Path temporary, int expected,
                               String expectedDigest) throws IOException {
        int copied = 0;
        byte[] buffer = new byte[128 * 1024];
        MessageDigest digest;
        try {
            digest = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException unsupported) {
            throw new IOException("Asset integrity checking is unavailable", unsupported);
        }
        try (ZipFile source = new ZipFile(apk)) {
            Enumeration<? extends ZipEntry> entries = source.entries();
            while (entries.hasMoreElements()) {
                ZipEntry entry = entries.nextElement();
                if (!entry.getName().startsWith(PREFIX) || entry.isDirectory()) {
                    continue;
                }
                Path destination = cache.resolve(entry.getName().substring(PREFIX.length())).normalize();
                if (!destination.startsWith(cache) || destination.equals(cache)) {
                    throw new IOException("Invalid bundled asset path");
                }
                Files.createDirectories(destination.getParent());
                CRC32 crc = new CRC32();
                long size = 0;
                try (InputStream input = source.getInputStream(entry);
                     OutputStream output = Files.newOutputStream(temporary)) {
                    int length;
                    while ((length = input.read(buffer)) != -1) {
                        output.write(buffer, 0, length);
                        crc.update(buffer, 0, length);
                        size += length;
                    }
                }
                if (size != entry.getSize() || crc.getValue() != entry.getCrc()) {
                    throw new IOException("Corrupt bundled asset " + entry.getName());
                }
                Files.move(temporary, destination, StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
                String metadata = String.format(Locale.ROOT, "%s\t%d\t%08x\n",
                    entry.getName(), size, crc.getValue());
                digest.update(metadata.getBytes(StandardCharsets.UTF_8));
                copied++;
            }
        }
        StringBuilder actualDigest = new StringBuilder(64);
        for (byte value : digest.digest()) {
            actualDigest.append(String.format(Locale.ROOT, "%02x", value & 0xff));
        }
        if (copied != expected || !expectedDigest.contentEquals(actualDigest)) {
            throw new IOException("Mismatched Guest asset split");
        }
    }
}
