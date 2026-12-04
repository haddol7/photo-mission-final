package com.haddol7.mission;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.IOException;

final class LoginStore {
    private static final String ALIAS = "photo_mission_session";
    private final SharedPreferences preferences;
    private final File usbProfile;
    static final String USB_ENDPOINT = "http://127.0.0.1:8183";

    LoginStore(Context context) {
        preferences = context.getSharedPreferences("mission_connection", Context.MODE_PRIVATE);
        usbProfile = new File(context.getNoBackupFilesDir(), "usb-relay");
    }

    String endpoint() {
        String fallback = BuildConfig.SERVICE_URL;
        if (BuildConfig.DEBUG && usbProfile.isFile()) fallback = USB_ENDPOINT;
        else if (fallback.isEmpty() && BuildConfig.DEBUG) fallback = "http://10.0.2.2:8183";
        return preferences.getString("endpoint", fallback);
    }

    String usbRelayKey(String endpoint) {
        if (!BuildConfig.DEBUG || !(USB_ENDPOINT.equals(endpoint) || (USB_ENDPOINT + "/").equals(endpoint))
                || !usbProfile.isFile()) return "";
        try (BufferedReader reader = new BufferedReader(new FileReader(usbProfile))) {
            String value = reader.readLine();
            return value != null && value.matches("[A-Za-z0-9_-]{40,64}") ? value : "";
        } catch (IOException ignored) {
            return "";
        }
    }

    String username() {
        return preferences.getString("username", "");
    }

    String token() {
        return readSecret("encrypted_session");
    }

    String readSecret(String name) {
        try {
            String[] parts = preferences.getString(name, "").split("\\.", -1);
            if (parts.length != 2) return "";
            Cipher cipher = createCipher();
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, decode(parts[0])));
            return new String(cipher.doFinal(decode(parts[1])), StandardCharsets.UTF_8);
        } catch (Exception e) {
            preferences.edit().remove(name).apply();
            return "";
        }
    }

    void save(String endpoint, String username, String token) throws Exception {
        preferences.edit().putString("endpoint", endpoint).putString("username", username)
                .putString("encrypted_session", encrypt(token)).apply();
    }

    void saveConnection(String endpoint, String relay) throws Exception {
        preferences.edit().putString("endpoint", endpoint).putString("relay", encrypt(relay)).apply();
    }

    private String encrypt(String text) throws Exception {
        Cipher cipher = createCipher();
        cipher.init(Cipher.ENCRYPT_MODE, key());
        byte[] encrypted = cipher.doFinal(text.getBytes(StandardCharsets.UTF_8));
        return encode(cipher.getIV()) + "." + encode(encrypted);
    }

    void forget() {
        preferences.edit().remove("username").remove("encrypted_session").apply();
    }

    private static Cipher createCipher() throws Exception {
        return Cipher.getInstance("AES/GCM/NoPadding");
    }

    private static SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey existing = (SecretKey) store.getKey(ALIAS, null);
        if (existing != null) return existing;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build());
        return generator.generateKey();
    }

    private static String encode(byte[] value) {
        return Base64.encodeToString(value, Base64.NO_WRAP);
    }

    private static byte[] decode(String value) {
        return Base64.decode(value, Base64.NO_WRAP);
    }
}
