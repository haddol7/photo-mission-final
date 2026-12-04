package com.haddol7.mission;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;

import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

final class MissionApi {
    static final class RequestException extends IOException {
        final int status;

        RequestException(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private final URI base;
    private final String token;

    MissionApi(String endpoint, String token) {
        base = URI.create(endpoint.trim()).normalize();
        if (base.getHost() == null || base.getUserInfo() != null || base.getQuery() != null
                || base.getFragment() != null || !isRoot(base.getPath())
                || !("https".equals(base.getScheme()) || (BuildConfig.DEBUG && "http".equals(base.getScheme())))) {
            throw new IllegalArgumentException("서버 주소를 확인해 주세요.");
        }
        this.token = token;
    }

    private static boolean isRoot(String path) {
        return path == null || path.isEmpty() || "/".equals(path);
    }

    String endpoint() {
        return base.toString();
    }

    JSONObject get(String route) throws Exception {
        return (JSONObject) json("GET", route, null);
    }

    JSONArray list(String route) throws Exception {
        return (JSONArray) json("GET", route, null);
    }

    JSONObject post(String route, JSONObject body) throws Exception {
        Object result = json("POST", route, body);
        return result instanceof JSONObject ? (JSONObject) result : new JSONObject();
    }

    private Object json(String method, String route, JSONObject body) throws Exception {
        HttpURLConnection connection = connect(base.resolve("/api/v1/" + route), method);
        try {
            if (body != null) {
                byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                connection.setFixedLengthStreamingMode(bytes.length);
                try (var output = connection.getOutputStream()) {
                    output.write(bytes);
                }
            }
            int status = connection.getResponseCode();
            if (status < 200 || status >= 300) {
                throw error(connection, status);
            }
            String data = read(connection.getInputStream(), 2_000_000);
            return data.trim().isEmpty() ? new JSONObject() : new JSONTokener(data).nextValue();
        } finally {
            connection.disconnect();
        }
    }

    Bitmap image(String imageUrl) throws Exception {
        URI uri = base.resolve(imageUrl);
        if (uri.getHost() == null || !base.getHost().equalsIgnoreCase(uri.getHost())
                || !base.getScheme().equals(uri.getScheme()) || port(base) != port(uri)
                || uri.getUserInfo() != null) {
            throw new IOException("이미지 주소가 서버 주소와 다릅니다.");
        }
        HttpURLConnection connection = connect(uri, "GET");
        connection.setRequestProperty("Accept", "image/*");
        try {
            int status = connection.getResponseCode();
            if (status != 200) {
                throw error(connection, status);
            }
            String type = connection.getContentType();
            if (type == null || !type.toLowerCase(Locale.ROOT).startsWith("image/")) {
                throw new IOException("이미지 응답을 읽을 수 없습니다.");
            }
            try (InputStream input = connection.getInputStream()) {
                Bitmap bitmap = BitmapFactory.decodeStream(input);
                if (bitmap == null) throw new IOException("이미지를 열 수 없습니다.");
                return bitmap;
            }
        } finally {
            connection.disconnect();
        }
    }

    private HttpURLConnection connect(URI url, String method) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) url.toURL().openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setRequestMethod(method);
        connection.setRequestProperty("Accept", "application/json");
        connection.setConnectTimeout(8_000);
        connection.setReadTimeout(10_000);
        if (!token.isEmpty()) connection.setRequestProperty("Authorization", "Token " + token);
        return connection;
    }

    private static int port(URI uri) {
        return uri.getPort() != -1 ? uri.getPort() : ("https".equals(uri.getScheme()) ? 443 : 80);
    }

    private static RequestException error(HttpURLConnection connection, int status) {
        String message = "서버 요청을 처리할 수 없습니다 (" + status + ")";
        try {
            JSONObject data = new JSONObject(read(connection.getErrorStream(), 12_000));
            String key = data.has("detail") ? "detail" : data.keys().next();
            Object value = data.opt(key);
            if (value instanceof JSONArray) value = ((JSONArray) value).opt(0);
            if (value instanceof String && !((String) value).trim().isEmpty()) message = (String) value;
        } catch (Exception ignored) {
            // The HTTP status remains available when an upstream proxy returns HTML.
        }
        return new RequestException(status, message);
    }

    private static String read(InputStream input, int maxBytes) throws IOException {
        if (input == null) return "";
        try (InputStream source = input; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4_096];
            int count;
            while ((count = source.read(buffer)) != -1) {
                if (output.size() + count > maxBytes) throw new IOException("서버 응답이 너무 큽니다.");
                output.write(buffer, 0, count);
            }
            return output.toString(StandardCharsets.UTF_8.name());
        }
    }
}
