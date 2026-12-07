import importlib.util
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location(
    "public_gateway", Path(__file__).resolve().parents[1] / "install_public_gateway.py"
)
gateway = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gateway)


class PublicGatewayTests(unittest.TestCase):
    def test_only_https_is_public_and_every_proxy_requires_authentication(self):
        config = gateway.gateway_config("192.0.2.1", 10123)
        self.assertIn("listen 443 ssl", config)
        self.assertNotIn("listen 80", config)
        self.assertIn('auth_basic "Xingguang Server";', config)
        self.assertNotIn("auth_basic off", config)
        self.assertNotIn("3100", config)
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3", config)

    def test_gateway_checks_original_host_and_origin_before_rewriting(self):
        config = gateway.gateway_config("192.0.2.1", 10123)
        self.assertIn('"192.0.2.1:10123" 1;', config)
        self.assertIn('"https://192.0.2.1:10123" 1;', config)
        self.assertIn("if ($xingguang_origin_ok = 0) { return 403; }", config)
        self.assertIn("if ($xingguang_host_ok = 0) { return 421; }", config)
        self.assertIn("if ($xingguang_cross_site = 1) { return 403; }", config)
        self.assertIn("proxy_set_header Origin $xingguang_upstream_origin", gateway.PROXY_CONFIG)
        self.assertIn('proxy_set_header Authorization "";', gateway.PROXY_CONFIG)

    def test_public_browser_cannot_shutdown_or_reconfigure_internal_connection(self):
        config = gateway.gateway_config("192.0.2.1", 10123)
        self.assertIn("location = /api/shutdown { return 403; }", config)
        self.assertIn("if ($request_method !~ ^(GET|HEAD)$) { return 403; }", config)

    def test_default_https_port_uses_origin_without_explicit_port(self):
        config = gateway.gateway_config("192.0.2.1", 443)
        self.assertIn('"https://192.0.2.1" 1;', config)
        self.assertNotIn("192.0.2.1:443", config)

    def test_invalid_addresses_and_ports_cannot_inject_configuration(self):
        for address, port in (
            ("192.0.2.1;\ninclude /tmp/evil", 443), ("example.com", 443),
            ("192.0.2.1", 0), ("192.0.2.1", 65536),
        ):
            with self.subTest(address=address, port=port):
                with self.assertRaises(ValueError):
                    gateway.gateway_config(address, port)


if __name__ == "__main__":
    unittest.main()
