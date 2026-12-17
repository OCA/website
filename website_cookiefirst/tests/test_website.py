# Copyright 2023 NICO SOLUTIONS - ENGINEERNG & IT, Nils Coenen
# License APL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo.tests.common import TransactionCase


class TestWebsite(TransactionCase):
    def setUp(self):
        super().setUp()
        self.website = self.env["website"].create(
            {
                "name": "Test Website",
                "cookiefirst_identifier": "1234567890",
                "domain": "https://www.example.com",
                "cookies_bar": False,
            }
        )

    def test_cookiefirst_identifier(self):
        self.assertEqual(self.website.cookiefirst_identifier, "1234567890")

    def test_consents_not_granted_with_cookiefirst(self):
        """Odoo must not grant consent on page load when Cookiefirst is used."""
        self.assertFalse(self.website._allConsentsGranted())

    def test_consents_granted_without_cookiefirst(self):
        """Without Cookiefirst, the core behaviour is kept."""
        self.website.cookiefirst_identifier = False
        self.assertTrue(self.website._allConsentsGranted())
