package kz.inurasi.contrastport.core;

import java.io.IOException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * TilionBrowser мок транспортымен тексеріледі: желі немесе кілт қажет емес.
 *   javac -encoding UTF-8 -d build/classes $(find app/src/main/java/kz/inurasi/contrastport/core tests -name '*.java')
 *   java -cp build/classes kz.inurasi.contrastport.core.TilionBrowserTests
 */
public final class TilionBrowserTests {

    private static int passed = 0;
    private static int failed = 0;

    public static void main(String[] args) throws IOException {
        testUsageCheckOnlyStatus();
        testUsageCheckRejectsBadKey();
        testFetchPageFlowAndCleanup();
        testCleanupOnFetchFailure();
        testCleanupOnConnectFailure();
        testMissingKeyRejected();
        testFetchErrorStillDeletesSession();

        System.out.println("passed=" + passed + " failed=" + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }

    private static final class Call {
        final String method;
        final String url;
        final Map<String, String> headers;
        final String body;

        Call(String method, String url, Map<String, String> headers, String body) {
            this.method = method;
            this.url = url;
            this.headers = headers;
            this.body = body;
        }
    }

    private static final class FakeTransport implements TilionBrowser.Transport {
        final List<Call> calls = new ArrayList<>();
        final Map<String, TilionBrowser.Response> routes = new LinkedHashMap<>();
        final Map<String, IOException> failures = new LinkedHashMap<>();

        void on(String key, int status, String body) {
            routes.put(key, new TilionBrowser.Response(status, body));
        }

        void fail(String key, IOException e) {
            failures.put(key, e);
        }

        @Override
        public TilionBrowser.Response send(String method, String url, Map<String, String> headers, String body)
                throws IOException {
            calls.add(new Call(method, url, headers, body));
            String key = method + " " + url;
            if (failures.containsKey(key)) {
                throw failures.get(key);
            }
            TilionBrowser.Response r = routes.get(key);
            if (r == null) {
                throw new IOException("күтілмеген сұраныс: " + key);
            }
            return r;
        }

        boolean saw(String method, String url) {
            for (Call c : calls) {
                if (c.method.equals(method) && c.url.equals(url)) {
                    return true;
                }
            }
            return false;
        }
    }

    private static final String BASE = "https://back.tilion.dev";

    private static void testUsageCheckOnlyStatus() throws IOException {
        FakeTransport t = new FakeTransport();
        t.on("GET " + BASE + "/v1/usage", 200, "{\"usage\":{}}");
        TilionBrowser b = new TilionBrowser(BASE, "test-key", t);
        check("valid key status", b.isKeyValid());
        check("one request", t.calls.size() == 1);
        check("only usage request", t.saw("GET", BASE + "/v1/usage"));
        check("no session created", !t.saw("POST", BASE + "/v1/session"));
        check("auth header", "Bearer test-key".equals(t.calls.get(0).headers.get("Authorization")));
    }

    private static void testUsageCheckRejectsBadKey() throws IOException {
        FakeTransport t = new FakeTransport();
        t.on("GET " + BASE + "/v1/usage", 401, "{\"detail\":\"bad key\"}");
        TilionBrowser b = new TilionBrowser(BASE, "test-key", t);
        check("invalid key status", !b.isKeyValid());
        check("no session created", !t.saw("POST", BASE + "/v1/session"));
    }

    private static void testFetchPageFlowAndCleanup() throws IOException {
        FakeTransport t = new FakeTransport();
        t.on("POST " + BASE + "/v1/session", 201, "{\"session_id\":\"s-1\"}");
        t.on("GET " + BASE + "/v1/session/s-1/connect", 200,
                "{\"connect_url\":\"wss://connect.tilion.dev/cdp/s-1\"}");
        t.on("POST " + BASE + "/v1/fetch", 200,
                "{\"content_ok\":true,\"text\":\"Example Domain\"}");
        t.on("DELETE " + BASE + "/v1/session/s-1", 204, "");
        TilionBrowser b = new TilionBrowser(BASE, "test-key", t);
        String text = b.fetchPage("https://example.com/");
        check("page text", "Example Domain".equals(text));
        check("four calls", t.calls.size() == 4);
        check("order create", t.calls.get(0).method.equals("POST")
                && t.calls.get(0).url.equals(BASE + "/v1/session"));
        check("idempotency key", t.calls.get(0).headers.get("Idempotency-Key") != null);
        check("order connect", t.calls.get(1).url.endsWith("/v1/session/s-1/connect"));
        check("order fetch", t.calls.get(2).url.equals(BASE + "/v1/fetch"));
        check("fetch body", t.calls.get(2).body.contains("https://example.com/")
                && t.calls.get(2).body.contains("s-1"));
        check("order delete", t.calls.get(3).method.equals("DELETE")
                && t.calls.get(3).url.equals(BASE + "/v1/session/s-1"));
    }

    private static void testCleanupOnFetchFailure() throws IOException {
        FakeTransport t = new FakeTransport();
        t.on("POST " + BASE + "/v1/session", 201, "{\"session_id\":\"s-2\"}");
        t.on("GET " + BASE + "/v1/session/s-2/connect", 200,
                "{\"connect_url\":\"wss://connect.tilion.dev/cdp/s-2\"}");
        t.on("POST " + BASE + "/v1/fetch", 200, "{\"content_ok\":false,\"detail\":\"blocked\"}");
        t.on("DELETE " + BASE + "/v1/session/s-2", 204, "");
        TilionBrowser b = new TilionBrowser(BASE, "test-key", t);
        boolean threw = false;
        try {
            b.fetchPage("https://example.com/");
        } catch (IOException e) {
            threw = true;
        }
        check("fetch failure throws", threw);
        check("session deleted after fetch failure", t.saw("DELETE", BASE + "/v1/session/s-2"));
    }

    private static void testCleanupOnConnectFailure() throws IOException {
        FakeTransport t = new FakeTransport();
        t.on("POST " + BASE + "/v1/session", 201, "{\"session_id\":\"s-3\"}");
        t.on("GET " + BASE + "/v1/session/s-3/connect", 500, "{\"detail\":\"boom\"}");
        t.on("DELETE " + BASE + "/v1/session/s-3", 204, "");
        TilionBrowser b = new TilionBrowser(BASE, "test-key", t);
        boolean threw = false;
        try {
            b.fetchPage("https://example.com/");
        } catch (IOException e) {
            threw = true;
        }
        check("connect failure throws", threw);
        check("session deleted after connect failure", t.saw("DELETE", BASE + "/v1/session/s-3"));
        check("no fetch after connect failure", !t.saw("POST", BASE + "/v1/fetch"));
    }

    private static void testMissingKeyRejected() {
        boolean threw = false;
        try {
            new TilionBrowser(BASE, "", new FakeTransport());
        } catch (IOException e) {
            threw = true;
        }
        check("empty key rejected", threw);
    }

    private static void testFetchErrorStillDeletesSession() throws IOException {
        FakeTransport t = new FakeTransport();
        t.on("POST " + BASE + "/v1/session", 201, "{\"session_id\":\"s-4\"}");
        t.on("GET " + BASE + "/v1/session/s-4/connect", 200,
                "{\"connect_url\":\"wss://connect.tilion.dev/cdp/s-4\"}");
        t.fail("POST " + BASE + "/v1/fetch", new IOException("желі үзілді"));
        t.on("DELETE " + BASE + "/v1/session/s-4", 204, "");
        TilionBrowser b = new TilionBrowser(BASE, "test-key", t);
        boolean threw = false;
        try {
            b.fetchPage("https://example.com/");
        } catch (IOException e) {
            threw = true;
        }
        check("network failure throws", threw);
        check("session deleted after network failure", t.saw("DELETE", BASE + "/v1/session/s-4"));
    }

    private static void check(String name, boolean ok) {
        if (ok) {
            passed++;
        } else {
            failed++;
            System.out.println("FAIL: " + name);
        }
    }
}
