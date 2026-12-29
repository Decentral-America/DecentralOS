"""Phone pairing, access control, the Host check and the CSRF header (ECO-338, ECO-332, ECO-330)."""

import http.client
import socket
import threading
import unittest
from http.server import ThreadingHTTPServer

from support import PIN, Web

PHONE = "192.168.1.50"
HOT = "10.42.0.23"


class Pairing(Web):
    def test_unpaired_lan_device_is_refused(self):
        for path in ("/", "/api/status", "/api/setup/phrase", "/api/qr?kind=pair", "/api/seed"):
            self.assertEqual(self.request(path, peer=PHONE)[0], 403, path)

    def test_public_address_is_refused_even_with_the_token(self):
        self.assertEqual(self.request("/?t=" + self.s.token(), peer="8.8.8.8")[0], 403)

    def test_qr_link_sets_cookie_and_drops_token_from_url(self):
        code, headers, _ = self.request("/?t=" + self.s.token(), peer=PHONE)
        self.assertEqual((code, headers["Location"]), (302, "/"))
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        code, _, page = self.request("/", peer=PHONE, cookie=cookie.split(";")[0])
        self.assertEqual(code, 200)
        self.assertIn("<title>", page)

    def test_wrong_token_is_refused(self):
        self.assertEqual(self.request("/?t=nope", peer=PHONE)[0], 403)
        self.assertEqual(self.request("/api/status", peer=PHONE, cookie="dos=nope")[0], 403)

    def test_post_needs_the_custom_header(self):
        self.assertEqual(self.post("/api/setup", {}, csrf=False)[0], 403)

    def test_post_from_unpaired_phone_is_refused(self):
        self.assertEqual(self.post("/api/setup", {}, peer=PHONE)[0], 403)

    def test_bad_json_is_rejected(self):
        self.assertEqual(self.request("/api/setup", raw=b"{")[0], 400)
        self.assertEqual(self.request("/api/setup", raw=b"[1]")[0], 400)

    def test_recovery_phrase_only_on_the_box_screen(self):
        self.assertEqual(self.post("/api/seed", {"pin": PIN}, peer=PHONE, cookie="dos=" + self.s.token())[0], 403)

    def test_seed_is_decoded_for_the_box_screen(self):
        self.s.node = lambda path, **kw: {"seed": self.s.base58(b"alpha beta")}
        self.s.set_owner_secret(PIN)
        self.assertEqual(self.post("/api/seed", {"pin": PIN}), (200, {"phrase": "alpha beta"}))

    def test_paired_phone_cannot_change_wifi(self):
        cookie = "dos=" + self.s.token()
        self.assertEqual(self.get("/api/wifi", peer=PHONE, cookie=cookie)[0], 403)
        self.assertEqual(self.post("/api/wifi", {"ssid": "x"}, peer=PHONE, cookie=cookie)[0], 403)

    def test_pairing_and_hotspot_qr_only_on_the_box_screen(self):
        cookie = "dos=" + self.s.token()
        for kind in ("pair", "hotspot"):
            self.assertEqual(self.request(f"/api/qr?kind={kind}", peer=PHONE, cookie=cookie)[0], 403)
            self.assertEqual(self.request(f"/api/qr?kind={kind}")[0], 200)

    def test_cross_origin_preflight_is_never_granted(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("OPTIONS", "/api/setup", headers={"Origin": "http://evil.example",
                                                       "Access-Control-Request-Method": "POST",
                                                       "Access-Control-Request-Headers": "x-decentralos"})
        r = conn.getresponse()
        self.assertEqual(r.status, 501)
        self.assertEqual([h for h, _ in r.getheaders() if h.lower().startswith("access-control-")], [])

    def test_pages_cannot_be_framed_by_another_site(self):
        _, headers, _ = self.request("/")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Content-Security-Policy"], "frame-ancestors 'none'")

    def test_silent_connection_is_dropped(self):
        self.assertEqual((self.s.Handler.timeout, self.s.Portal.timeout), (30, 30))
        self.handler.timeout = 0.2
        with socket.create_connection(("127.0.0.1", self.httpd.server_port), timeout=10) as conn:
            self.assertEqual(conn.recv(1), b"")


class HostHeader(Web):
    """DNS rebinding: a web page points its own name at the box, so the request
    arrives from loopback (the box's browser) but carries the page's name."""

    def test_foreign_host_gets_neither_the_token_nor_the_phrase(self):
        port = self.httpd.server_port
        for host in (f"evil.example:{port}", "evil.example", f"127.0.0.1.evil.example:{port}",
                     f"decentralos.local.evil.example:{port}", f"0.0.0.0:{port}", "127.0.0.1:1"):
            for path in ("/", "/api/status", "/api/setup/phrase", "/api/qr?kind=pair", "/api/wifi"):
                code, headers, body = self.request(path, host=host)
                self.assertEqual(code, 403, (host, path))
                self.assertNotIn("home_link", body)
                self.assertNotIn(self.s.token(), body + str(headers))
        self.assertIsNone(self.s.Handler.pending_phrase)

    def test_foreign_host_cannot_post(self):
        joined = []
        self.s.join_wifi = lambda *a: joined.append(a)
        for path in ("/api/setup", "/api/seed", "/api/wifi"):
            self.assertEqual(self.post(path, {"ssid": "x"}, host="evil.example")[0], 403, path)
        self.assertEqual(joined, [])

    def test_foreign_host_cannot_set_the_pairing_cookie(self):
        code, headers, _ = self.request("/?t=" + self.s.token(), peer=PHONE, host="evil.example")
        self.assertEqual(code, 403)
        self.assertIsNone(headers["Set-Cookie"])

    def test_the_boxes_own_names_are_answered(self):
        port = self.httpd.server_port
        for name in ("127.0.0.1", "localhost", "decentralos.local", "DecentralOS.local", "192.168.1.20"):
            for host in (name, f"{name}:{port}"):
                code = self.request("/api/status", host=host, local="192.168.1.20")[0]
                self.assertEqual(code, 200, host)

    def test_the_hotspot_address_is_answered_on_the_hotspot(self):
        self.nmcli["--active"] = "decentralos-setup"
        host = f"10.42.0.1:{self.httpd.server_port}"
        self.assertEqual(self.request("/api/status", peer=HOT, host=host)[0], 200)

    def test_another_address_is_refused(self):
        self.assertEqual(self.request("/api/status", host="192.168.1.99")[0], 403)

    def test_missing_or_repeated_host_is_refused(self):
        for hosts in ((), ("127.0.0.1", "evil.example"), ("evil.example", "127.0.0.1")):
            conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
            self.addCleanup(conn.close)
            conn.putrequest("GET", "/api/status", skip_host=True)
            for host in hosts:
                conn.putheader("Host", host)
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 403, hosts)


class HotspotClients(Web):
    def setUp(self):
        super().setUp()
        self.nmcli["--active"] = "decentralos-setup"

    def test_hotspot_range_on_a_home_network_is_not_trusted(self):
        # A home LAN that happens to use 10.42.0.x must still pair.
        self.assertEqual(self.request("/api/status", peer=HOT, local="10.42.0.7")[0], 403)

    def test_hotspot_range_is_not_trusted_while_the_hotspot_is_off(self):
        self.nmcli["--active"] = ""
        self.assertEqual(self.request("/api/status", peer=HOT)[0], 403)

    def test_new_box_can_be_set_up_from_the_hotspot_and_stays_paired(self):
        code, j = self.get("/api/status", peer=HOT)
        self.assertEqual(code, 200)
        self.assertIn(self.s.token(), j["home_link"])
        self.assertNotIn("hotspot_key", j)
        _, p = self.get("/api/setup/phrase", peer=HOT)
        words = {str(i): p["phrase"].split()[i - 1] for i in p["confirm"]}
        code, headers, _ = self.request("/api/setup", {"words": words, "pin": PIN}, peer=HOT)
        self.assertEqual(code, 200)
        self.assertIn("dos=" + self.s.token(), headers["Set-Cookie"])

    def test_configured_box_gives_unpaired_hotspot_client_only_wifi(self):
        self.put("etc/dcc.conf", "x")
        code, j = self.get("/api/status", peer=HOT)
        self.assertEqual(code, 200)
        self.assertTrue(j["guest"])
        for secret in (self.s.token(), self.s.hotspot_key()):
            self.assertNotIn(secret, str(j))
        self.assertNotIn("address", j)
        self.assertEqual(self.get("/api/wifi", peer=HOT)[0], 200)
        for path in ("/api/qr", "/api/qr?kind=pair", "/api/qr?kind=hotspot", "/api/setup/phrase", "/api/seed"):
            self.assertEqual(self.request(path, peer=HOT)[0], 403, path)
        self.assertEqual(self.post("/api/setup", {}, peer=HOT)[0], 403)

    def test_wifi_join(self):
        joined = []
        self.s.join_wifi = lambda ssid, password: joined.append((ssid, password))
        self.assertEqual(self.post("/api/wifi", {"ssid": " "}, peer=HOT)[0], 400)
        self.assertEqual(self.post("/api/wifi", {"ssid": "Home", "password": "pw"}, peer=HOT)[0], 200)
        self.assertEqual(joined, [("Home", "pw")])


class Portal(Web):
    def test_portal_redirects_any_page_to_the_dashboard(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.s.Portal)
        threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/generate_204")
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Location")), (302, "http://10.42.0.1:6870/"))


if __name__ == "__main__":
    unittest.main()
