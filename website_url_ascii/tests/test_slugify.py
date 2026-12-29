# Copyright 2026 BCIM - Jacques-Etienne Baudoux <je@bcim.be>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from odoo.tests.common import TransactionCase


class TestSlugify(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ir_http = cls.env["ir.http"]

    def test_slugify(self):
        for value, expected in (
            ("Bike 2000", "bike-2000"),
            ("Vélo électrique", "velo-electrique"),
            # Decomposed accent (e + combining acute accent)
            ("Ve\u0301lo", "velo"),
            ("Cœur", "coeur"),
            ("Größe", "grosse"),
            ("你好", "ni-hao"),
            # Transliterated as "1/2": must not add a path separator
            ("½ price", "1-2-price"),
            ("☺", ""),
            ("", ""),
        ):
            with self.subTest(value=value):
                self.assertEqual(self.ir_http._slugify(value), expected)

    def test_slugify_max_length(self):
        # "œ" is transliterated to 2 characters
        self.assertEqual(self.ir_http._slugify("œœœ", max_length=4), "oeoe")

    def test_slugify_path(self):
        self.assertEqual(self.ir_http._slugify("/vélos/été", path=True), "velos/ete")

    def test_slug_record(self):
        partner = self.env["res.partner"].create({"name": "Vélo électrique"})
        slug = self.ir_http._slug(partner)
        self.assertEqual(slug, f"velo-electrique-{partner.id}")
        self.assertEqual(self.ir_http._unslug(slug), ("velo-electrique", partner.id))
        # URLs generated before the installation still identify the record
        self.assertEqual(
            self.ir_http._unslug(f"vélo-électrique-{partner.id}"),
            ("vélo-électrique", partner.id),
        )

    def test_page_url(self):
        page = self.env["website.page"].create(
            {
                "name": "Vélo",
                "type": "qweb",
                "arch": "<div>Vélo</div>",
                "url": "/velo",
            }
        )
        page.url = "/vélo-électrique"
        self.assertEqual(page.url, "/velo-electrique")
