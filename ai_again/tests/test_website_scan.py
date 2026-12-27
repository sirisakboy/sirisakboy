from __future__ import annotations

import io
import os
import socket
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlsplit

import website_scan
import user_settings


PUBLIC_IP = "93.184.216.34"


class FakeProcess:
    def __init__(self, argv, *, output: bytes = b"fixture output\n", returncode: int | None = 0, **kwargs):
        self.argv = list(argv)
        self.kwargs = kwargs
        self.stdout = io.BytesIO(output)
        self.returncode = returncode
        self.pid = 2_000_000_000
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            raise TimeoutError("fake process did not exit")
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class WebsiteScanConfigTests(unittest.TestCase):
    def test_opt_in_defaults_off_and_config_status_never_returns_allowlist_values(self):
        with mock.patch.dict(os.environ, {
            website_scan.ENABLE_ENV: "0",
            website_scan.ALLOWLIST_ENV: "example.com,api.example.com",
        }, clear=True):
            self.assertFalse(website_scan.is_enabled())
            status = website_scan.config_status()
        self.assertEqual(status["status"], "opt_in_required")
        self.assertEqual(status["allowlist_count"], 2)
        self.assertNotIn("hosts", status)
        self.assertNotIn("example.com", repr(status))

        with mock.patch.dict(os.environ, {
            website_scan.ENABLE_ENV: "yes",
            website_scan.ALLOWLIST_ENV: "example.com,api.example.com",
        }, clear=True):
            self.assertTrue(website_scan.is_enabled())
            self.assertEqual(website_scan.config_status()["status"], "ready")

    def test_config_status_uses_explicit_effective_allowlist_instead_of_environment_fallback(self):
        with mock.patch.dict(os.environ, {
            website_scan.ENABLE_ENV: "1",
            website_scan.ALLOWLIST_ENV: "other.example",
        }, clear=True):
            status = website_scan.config_status(allowlist="example.com", enabled=True)
        self.assertEqual(status["status"], "ready")
        self.assertEqual(status["allowlist_count"], 1)
        self.assertNotIn("example.com", repr(status))
        self.assertNotIn("other.example", repr(status))

    def test_exact_allowlist_normalization_and_rejections(self):
        self.assertEqual(
            website_scan.parse_allowlist(" Example.COM.,api.example.com,example.com "),
            ["api.example.com", "example.com"],
        )
        for value in (
            "*.example.com", "127.0.0.1", "https://example.com", "localhost",
            "example.com/path", "example.com..", "example.com,", ",example.com", "a..example.com",
        ):
            with self.subTest(value=value):
                with self.assertRaises(website_scan.WebsiteScanError):
                    website_scan.parse_allowlist(value)

    def test_settings_validation_canonicalizes_only_valid_exact_hosts(self):
        self.assertEqual(
            user_settings.validate_value("AI_AGAIN_WEBSCAN_ALLOWLIST", "EXAMPLE.com,api.example.com."),
            "api.example.com,example.com",
        )
        for value in ("*.example.com", "127.0.0.1", "https://example.com", "localhost"):
            with self.subTest(value=value):
                with self.assertRaises(user_settings.SettingsError) as caught:
                    user_settings.validate_value("AI_AGAIN_WEBSCAN_ALLOWLIST", value)
                self.assertEqual(caught.exception.code, "invalid_value")

    def test_target_accepts_only_https_root_and_rejects_ip_credentials_paths_and_flags(self):
        self.assertEqual(
            website_scan._parse_target("HTTPS://Example.COM:443/"),
            ("example.com", "https://example.com/"),
        )
        self.assertEqual(
            website_scan._parse_target("example.com"),
            ("example.com", "https://example.com/"),
        )
        for value in (
            "http://example.com", "ftp://example.com", "https://example.com/path",
            "https://example.com/?x=1", "https://example.com?", "https://example.com#",
            "https://example.com:8443", "https://user:pass@example.com",
            "https://@example.com", "https://127.0.0.1", "example.com --top-ports 100",
        ):
            with self.subTest(value=value):
                with self.assertRaises(website_scan.WebsiteScanError):
                    website_scan._parse_target(value)

    def test_offline_disabled_allowlist_and_host_checks_happen_before_dns(self):
        resolver = mock.Mock(side_effect=AssertionError("DNS must not run"))
        tools = mock.Mock(side_effect=AssertionError("tools must not run"))
        self.assertEqual(
            website_scan.scan("example.com", allow_network=False, resolver=resolver, tool_resolver=tools)["status"],
            "offline",
        )
        self.assertEqual(
            website_scan.scan("example.com", enabled=False, resolver=resolver, tool_resolver=tools)["status"],
            "disabled",
        )
        self.assertEqual(
            website_scan.scan("example.com", enabled=True, allowlist="", resolver=resolver, tool_resolver=tools)["status"],
            "allowlist_required",
        )
        self.assertEqual(
            website_scan.scan("other.example", enabled=True, allowlist="example.com", resolver=resolver, tool_resolver=tools)["status"],
            "not_allowlisted",
        )
        resolver.assert_not_called()
        tools.assert_not_called()

    def test_private_or_mixed_dns_results_fail_closed_before_tool_resolution(self):
        tools = mock.Mock(side_effect=AssertionError("tools must not run"))
        result = website_scan.scan(
            "example.com", enabled=True, allowlist="example.com",
            resolver=lambda _host: [PUBLIC_IP, "127.0.0.1"], tool_resolver=tools,
        )
        self.assertEqual(result["status"], "target_not_public")
        tools.assert_not_called()

    def test_scan_uses_fixed_safe_argv_and_keeps_tool_environment_minimal(self):
        calls = []

        def process_factory(argv, **kwargs):
            process = FakeProcess(argv, **kwargs)
            calls.append((process.argv, process.kwargs))
            return process

        with mock.patch.dict(os.environ, {
            "AWS_SECRET_ACCESS_KEY": "must-not-leak",
            "HTTPS_PROXY": "http://attacker.invalid:3128",
            "AI_AGAIN_WEBSITE_SCAN": "0",
        }, clear=False):
            result = website_scan.scan(
                "https://example.com/", enabled=True, allowlist="example.com",
                resolver=lambda _host: [PUBLIC_IP],
                tool_resolver=lambda name: f"/trusted/{name}",
                process_factory=process_factory,
            )

        self.assertEqual(result["status"], "scanned")
        self.assertEqual(result["ip"], PUBLIC_IP)
        self.assertEqual([call[0][0] for call in calls], ["/trusted/nmap", "/trusted/curl", "/trusted/wget"])
        nmap = calls[0][0][1:]
        self.assertIn("-sT", nmap)
        self.assertIn("-T2", nmap)
        self.assertIn("--max-rate", nmap)
        self.assertIn("25", nmap)
        self.assertIn("--top-ports", nmap)
        self.assertIn("100", nmap)
        self.assertNotIn("-sU", nmap)
        self.assertNotIn("-O", nmap)
        self.assertNotIn("-sV", nmap)
        self.assertNotIn("-A", nmap)

        curl = calls[1][0][1:]
        self.assertIn("--head", curl)
        self.assertIn("--resolve", curl)
        self.assertIn(f"example.com:443:{PUBLIC_IP}", curl)
        self.assertEqual(curl[-1], "https://example.com/")
        self.assertIn("--max-redirs", curl)
        self.assertIn("=https", curl)

        wget = calls[2][0][1:]
        self.assertIn("--spider", wget)
        self.assertIn("--execute=check_certificate=on", wget)
        self.assertIn("--execute=use_proxy=on", wget)
        self.assertNotIn("--no-proxy", wget)
        self.assertEqual(wget[-1], "https://example.com/")
        for _, kwargs in calls:
            self.assertIs(kwargs["shell"], False)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", kwargs["env"])
        self.assertTrue(urlsplit(calls[2][1]["env"]["https_proxy"]).hostname == "127.0.0.1")
        self.assertEqual(calls[2][1]["env"]["NO_PROXY"], "")

    def test_missing_nmap_is_reported_without_invoking_any_tool(self):
        process_factory = mock.Mock(side_effect=AssertionError("tool process started"))
        result = website_scan.scan(
            "example.com", enabled=True, allowlist="example.com",
            resolver=lambda _host: [PUBLIC_IP],
            tool_resolver=lambda name: "" if name == "nmap" else f"/trusted/{name}",
            process_factory=process_factory,
        )
        self.assertEqual(result["status"], "tools_missing")
        self.assertEqual(result["missing_tools"], ["nmap"])
        process_factory.assert_not_called()

    def test_process_output_is_bounded_before_it_can_accumulate_in_memory(self):
        created = []

        def process_factory(argv, **kwargs):
            process = FakeProcess(
                argv, output=b"X" * (website_scan.MAX_TOOL_OUTPUT_BYTES * 20), **kwargs,
            )
            created.append(process)
            return process

        with tempfile.TemporaryDirectory() as workdir:
            result = website_scan._run_tool(
                "nmap", "/trusted/nmap", ["--top-ports", "100"],
                timeout=3, process_factory=process_factory, env={}, cwd=workdir,
            )
        self.assertEqual(result["status"], "output_limit")
        self.assertIn("output clipped", result["output"])
        self.assertLessEqual(len(result["output"]), website_scan.MAX_OUTPUT_CHARS)
        self.assertEqual(len(created), 1)


class PinnedProxyTests(unittest.TestCase):
    @staticmethod
    def _receive_headers(client: socket.socket) -> bytes:
        response = bytearray()
        while b"\r\n\r\n" not in response:
            response.extend(client.recv(4096))
        return bytes(response)

    def test_proxy_connects_only_to_the_selected_numeric_ip_and_relays_tls_bytes(self):
        upstream_socket, upstream_peer = socket.socketpair()
        client = socket.socket()
        try:
            with website_scan._PinnedHttpsProxy("example.com", PUBLIC_IP) as proxy_url:
                port = urlsplit(proxy_url).port
                client.settimeout(2.0)
                client.connect(("127.0.0.1", port))
                with mock.patch.object(website_scan.socket, "create_connection", return_value=upstream_socket) as connect:
                    client.sendall(
                        b"CONNECT example.com:443 HTTP/1.1\r\n"
                        b"Host: example.com:443\r\n\r\n"
                    )
                    response = self._receive_headers(client)
                    self.assertIn(b"200 Connection established", response)
                    connect.assert_called_once()
                    self.assertEqual(connect.call_args.args[0], (PUBLIC_IP, 443))
                    client.sendall(b"client TLS bytes")
                    self.assertEqual(upstream_peer.recv(32), b"client TLS bytes")
                    upstream_peer.sendall(b"server TLS bytes")
                    self.assertEqual(client.recv(32), b"server TLS bytes")
        finally:
            client.close()
            upstream_socket.close()
            upstream_peer.close()

    def test_proxy_rejects_other_hosts_and_never_resolves_them(self):
        client = socket.socket()
        try:
            with website_scan._PinnedHttpsProxy("example.com", PUBLIC_IP) as proxy_url:
                port = urlsplit(proxy_url).port
                client.settimeout(2.0)
                client.connect(("127.0.0.1", port))
                with mock.patch.object(website_scan.socket, "create_connection") as connect:
                    client.sendall(
                        b"CONNECT attacker.invalid:443 HTTP/1.1\r\n"
                        b"Host: attacker.invalid:443\r\n\r\n"
                    )
                    response = self._receive_headers(client)
                    self.assertIn(b"403 Forbidden", response)
                    connect.assert_not_called()
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
