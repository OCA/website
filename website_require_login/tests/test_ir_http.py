import json
from unittest.mock import patch

from odoo.tests import HttpCase

from odoo.addons.bus.controllers.main import BusController


class TestIrHttp(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env["website"].sudo().get_current_website()
        cls.auth_url = cls.env["website.auth.url"].create(
            {"website_id": cls.website.id, "path": "/contactus"}
        )
        cls.user = cls.env["res.users"].create(
            {"name": "Test User", "login": "test_user", "password": "12345"}
        )
        cls.path = "/contactus"
        cls.expected_path = "/web/login?redirect=%s" % cls.path

    def test_dispatch_unauthorized(self):
        # Test that a public user cannot access "/auth_path
        self.authenticate(None, None)
        response = self.url_open(self.path, allow_redirects=False)
        self.assertEqual(
            response.status_code,
            303,
            "Expected the response status code to be 303 indicating a redirect",
        )

        self.assertIn(self.expected_path, response.headers["Location"])

    def test_dispatch_authorized(self):
        # Test that an authorized user can access "/auth_path
        self.authenticate(user="test_user", password="12345")
        response = self.url_open(self.path)
        self.assertEqual(
            response.status_code,
            200,
            "Expected the response status code to be 200 which means no redirection",
        )

    def test_dispatch_closed_cursor_skips_redirect(self):
        path = "/longpolling/poll"
        routing = BusController().poll.routing
        self.env["website.auth.url"].create(
            {"website_id": self.website.id, "path": path}
        )
        self.assertFalse(routing.get("website"))

        with patch(
            "odoo.sql_db.Cursor.closed",
            new_callable=lambda: property(lambda self: True),
        ):
            response = self.url_open(
                path,
                headers={"Content-Type": "application/json"},
                data=json.dumps({"params": {"channels": [], "last": 0}}),
            )
        self.assertNotEqual(response.status_code, 500)
