# Copyright 2026 Camptocamp SA (https://www.camptocamp.com).
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.http import Request
from odoo.tests import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestPortalDisableAccountDeletion(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portal_user = new_test_user(
            cls.env,
            login="portal_no_delete",
            password="portal_no_delete",
            groups="base.group_portal",
        )

    def test_deactivate_account(self):
        """A portal user cannot delete their account, even with a direct request.

        Scenario:
            1. Log in as a portal user.
            2. Send the account deletion form with the right password and login.
        Expected:
            - The page is not found.
            - The user is still active.
        """
        self.authenticate("portal_no_delete", "portal_no_delete")
        response = self.url_open(
            "/my/deactivate_account",
            data={
                "validation": "portal_no_delete",
                "password": "portal_no_delete",
                "csrf_token": Request.csrf_token(self),
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(self.portal_user.active)
