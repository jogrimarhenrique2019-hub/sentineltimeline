import unittest
from urllib.parse import parse_qs

from api.auth_client import AuthClient
from api.qgis_network_transport import QgisNetworkTransport
from tests.helpers import FakeTransport


class AuthClientTests(unittest.TestCase):
    def test_reuses_token_then_refreshes_before_expiry(self):
        now = [1000.0]
        transport = FakeTransport(
            {"access_token": "first", "expires_in": 120},
            {"access_token": "second", "expires_in": 120},
        )
        client = AuthClient("client", "very-secret", transport=transport, clock=lambda: now[0])
        self.assertEqual("first", client.access_token())
        self.assertEqual("first", client.access_token())
        self.assertEqual(1, len(transport.calls))
        now[0] = 1061
        self.assertEqual("second", client.access_token())
        self.assertEqual(2, len(transport.calls))

    def test_force_refresh_and_oauth_form_are_secure(self):
        transport = FakeTransport(
            {"access_token": "one", "expires_in": 300},
            {"access_token": "two", "expires_in": 300},
        )
        client = AuthClient("my client", "s&cret", transport=transport)
        client.access_token()
        self.assertEqual("two", client.access_token(force_refresh=True))
        method, url, options = transport.calls[0]
        self.assertEqual("POST", method)
        self.assertTrue(url.startswith("https://"))
        form = parse_qs(options["body"].decode())
        self.assertEqual(["client_credentials"], form["grant_type"])
        self.assertEqual(["s&cret"], form["client_secret"])
        self.assertNotIn("s&cret", repr(client))

    def test_rejects_missing_credentials_and_plain_http(self):
        with self.assertRaises(ValueError):
            AuthClient("", "secret")
        with self.assertRaises(ValueError):
            AuthClient("id", "secret", token_url="http://unsafe.example/token")

    def test_nested_service_error_is_explained(self):
        detail = QgisNetworkTransport._service_detail(
            b'{"error":{"code":"COMMON_BAD_PAYLOAD",'
            b'"message":"Geometry is invalid"}}'
        )
        self.assertIn("COMMON_BAD_PAYLOAD", detail)
        self.assertIn("Geometry is invalid", detail)


if __name__ == "__main__":
    unittest.main()
