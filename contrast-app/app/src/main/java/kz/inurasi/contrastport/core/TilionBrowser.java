package kz.inurasi.contrastport.core;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Tilion бұлттық браузер клиенті. Барлық веб-әрекеттер осы жолмен орындалады:
 * кілтті тексереді (GET /v1/usage), сессия ашады (POST /v1/session),
 * /connect арқылы қосылады, бетті алады (POST /v1/fetch) және сессияны
 * әрқашан finally ішінде жояды (DELETE /v1/session/{id}).
 * Жергілікті браузерге үнсіз ауысу жоқ.
 */
public final class TilionBrowser {

    public static final String API_KEY_ENV = "TILION_API_KEY";
    public static final String DEFAULT_BASE_URL = "https://back.tilion.dev";

    /** HTTP қабаты; тесттерде мокпен ауыстырылады. */
    public interface Transport {
        Response send(String method, String url, Map<String, String> headers, String body) throws IOException;
    }

    public static final class Response {
        public final int status;
        public final String body;

        public Response(int status, String body) {
            this.status = status;
            this.body = body == null ? "" : body;
        }
    }

    private final String baseUrl;
    private final String apiKey;
    private final Transport transport;

    public TilionBrowser() throws IOException {
        this(DEFAULT_BASE_URL, apiKeyFromEnv(), new HttpTransport());
    }

    public TilionBrowser(String apiKey) throws IOException {
        this(DEFAULT_BASE_URL, apiKey, new HttpTransport());
    }

    public TilionBrowser(String baseUrl, String apiKey, Transport transport) throws IOException {
        if (baseUrl == null || baseUrl.trim().isEmpty()) {
            throw new IOException("Tilion мекенжайы бос");
        }
        if (transport == null) {
            throw new IOException("Tilion транспорты жоқ");
        }
        this.baseUrl = baseUrl.trim().endsWith("/")
                ? baseUrl.trim().substring(0, baseUrl.trim().length() - 1)
                : baseUrl.trim();
        this.apiKey = apiKey == null ? "" : apiKey.trim();
        if (this.apiKey.isEmpty()) {
            throw new IOException(API_KEY_ENV + " орнатылмаған");
        }
        this.transport = transport;
    }

    /** Қоршаған ортадан TILION_API_KEY оқиды. */
    public static String apiKeyFromEnv() {
        return System.getenv(API_KEY_ENV);
    }

    /** GET /v1/usage тек кілттің күйін тексереді. Сессия ашпайды және ақысыз. */
    public boolean isKeyValid() throws IOException {
        Response r = transport.send("GET", baseUrl + "/v1/usage", authHeaders(false), null);
        return r.status >= 200 && r.status < 300;
    }

    /**
     * Бір жария бетті бұлттық браузерде оқиды.
     * Сессия сәтсіздікте де жойылады; клиентті ажырату жеткіліксіз.
     */
    public String fetchPage(String pageUrl) throws IOException {
        if (pageUrl == null || pageUrl.trim().isEmpty()) {
            throw new IOException("URL бос");
        }
        String sessionId = createSession();
        IOException failure = null;
        String text = null;
        try {
            String connectUrl = connect(sessionId);
            if (connectUrl == null || connectUrl.isEmpty()) {
                throw new IOException("connect жауабында connect_url жоқ");
            }
            Map<String, String> headers = authHeaders(true);
            headers.put("Idempotency-Key", java.util.UUID.randomUUID().toString());
            String body = "{\"session_id\":" + jsonString(sessionId)
                    + ",\"url\":" + jsonString(pageUrl.trim()) + "}";
            Response r = transport.send("POST", baseUrl + "/v1/fetch", headers, body);
            requireOk(r, "fetch");
            if (!jsonBoolean(r.body, "content_ok")) {
                throw new IOException("бет жеткізілмеді: " + r.body);
            }
            text = jsonStringValue(r.body, "text");
            if (text == null) {
                throw new IOException("fetch жауабында text жоқ");
            }
        } catch (IOException e) {
            failure = e;
        } finally {
            try {
                deleteSession(sessionId);
            } catch (IOException cleanup) {
                if (failure != null) {
                    failure.addSuppressed(cleanup);
                } else {
                    failure = cleanup;
                }
            }
        }
        if (failure != null) {
            throw failure;
        }
        return text;
    }

    /** POST /v1/session — жаңа бұлттық браузер сессиясын ашады. */
    public String createSession() throws IOException {
        Map<String, String> headers = authHeaders(true);
        headers.put("Idempotency-Key", java.util.UUID.randomUUID().toString());
        Response r = transport.send("POST", baseUrl + "/v1/session", headers, "{}");
        requireOk(r, "session");
        String id = jsonStringValue(r.body, "session_id");
        if (id == null || id.isEmpty()) {
            throw new IOException("жауапта session_id жоқ");
        }
        return id;
    }

    /** GET /v1/session/{id}/connect — CDP қосылу мекенжайын алады. */
    public String connect(String sessionId) throws IOException {
        Response r = transport.send("GET", baseUrl + "/v1/session/" + sessionId + "/connect",
                authHeaders(false), null);
        requireOk(r, "connect");
        return jsonStringValue(r.body, "connect_url");
    }

    /** DELETE /v1/session/{id} — қашықтағы сессияны жояды. */
    public void deleteSession(String sessionId) throws IOException {
        if (sessionId == null || sessionId.isEmpty()) {
            return;
        }
        Response r = transport.send("DELETE", baseUrl + "/v1/session/" + sessionId,
                authHeaders(false), null);
        requireOk(r, "session delete");
    }

    private Map<String, String> authHeaders(boolean json) {
        Map<String, String> h = new LinkedHashMap<>();
        h.put("Authorization", "Bearer " + apiKey);
        if (json) {
            h.put("Content-Type", "application/json");
        }
        return h;
    }

    private static void requireOk(Response r, String what) throws IOException {
        if (r.status < 200 || r.status >= 300) {
            throw new IOException("Tilion " + what + " қатесі: " + r.status + " " + r.body);
        }
    }

    /** java.net негізіндегі әдепкі транспорт. */
    public static final class HttpTransport implements Transport {
        @Override
        public Response send(String method, String url, Map<String, String> headers, String body)
                throws IOException {
            HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
            try {
                conn.setRequestMethod(method);
                conn.setConnectTimeout(30000);
                conn.setReadTimeout(200000);
                if (headers != null) {
                    for (Map.Entry<String, String> e : headers.entrySet()) {
                        conn.setRequestProperty(e.getKey(), e.getValue());
                    }
                }
                if (body != null) {
                    byte[] out = body.getBytes(StandardCharsets.UTF_8);
                    conn.setDoOutput(true);
                    conn.setFixedLengthStreamingMode(out.length);
                    try (OutputStream os = conn.getOutputStream()) {
                        os.write(out);
                    }
                }
                int status = conn.getResponseCode();
                InputStream in = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
                String text = readAll(in);
                return new Response(status, text);
            } finally {
                conn.disconnect();
            }
        }
    }

    private static String readAll(InputStream in) throws IOException {
        if (in == null) {
            return "";
        }
        try (InputStream is = in; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buf = new byte[8192];
            int n;
            while ((n = is.read(buf)) > 0) {
                out.write(buf, 0, n);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private static String jsonString(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"' || c == '\\') {
                sb.append('\\').append(c);
            } else if (c == '\n') {
                sb.append("\\n");
            } else if (c == '\r') {
                sb.append("\\r");
            } else if (c == '\t') {
                sb.append("\\t");
            } else if (c < 0x20) {
                sb.append(String.format("\\u%04x", (int) c));
            } else {
                sb.append(c);
            }
        }
        return sb.append('"').toString();
    }

    private static String jsonStringValue(String json, String key) {
        int start = valueStart(json, key);
        if (start < 0 || start >= json.length() || json.charAt(start) != '"') {
            return null;
        }
        StringBuilder sb = new StringBuilder();
        int i = start + 1;
        while (i < json.length()) {
            char c = json.charAt(i);
            if (c == '"') {
                return sb.toString();
            }
            if (c == '\\' && i + 1 < json.length()) {
                char e = json.charAt(i + 1);
                if (e == 'n') {
                    sb.append('\n');
                } else if (e == 'r') {
                    sb.append('\r');
                } else if (e == 't') {
                    sb.append('\t');
                } else if (e == 'b') {
                    sb.append('\b');
                } else if (e == 'f') {
                    sb.append('\f');
                } else if (e == 'u' && i + 5 < json.length()) {
                    try {
                        sb.append((char) Integer.parseInt(json.substring(i + 2, i + 6), 16));
                        i += 4;
                    } catch (NumberFormatException ignored) {
                        sb.append('u');
                    }
                } else {
                    sb.append(e);
                }
                i += 2;
            } else {
                sb.append(c);
                i++;
            }
        }
        return null;
    }

    private static boolean jsonBoolean(String json, String key) {
        int start = valueStart(json, key);
        return start >= 0 && json.startsWith("true", start);
    }

    private static int valueStart(String json, String key) {
        if (json == null || key == null) {
            return -1;
        }
        String needle = "\"" + key + "\"";
        int pos = json.indexOf(needle);
        while (pos >= 0) {
            int i = pos + needle.length();
            while (i < json.length() && Character.isWhitespace(json.charAt(i))) {
                i++;
            }
            if (i < json.length() && json.charAt(i) == ':') {
                i++;
                while (i < json.length() && Character.isWhitespace(json.charAt(i))) {
                    i++;
                }
                return i;
            }
            pos = json.indexOf(needle, pos + needle.length());
        }
        return -1;
    }
}
