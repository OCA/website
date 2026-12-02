# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from lxml import html

from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user

from odoo.addons.http_routing.tests.common import MockRequest
from odoo.addons.website_page_versioning.controllers.website_page_versioning import (
    WebsitePageVersioningController,
)
from odoo.addons.website_page_versioning.tests.common import (
    AuthenticatedHttpCaseMixin,
)


@tagged("post_install", "-at_install")
class TestCompareController(AuthenticatedHttpCaseMixin, HttpCase):
    """The /wpv/compare route: permissions, targets and URL branches."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_controller_page",
                "type": "qweb",
                "key": "website_page_versioning.test_controller_page",
                "arch_db": '<t name="Test" '
                't-name="website_page_versioning.test_controller_page">'
                '<t t-call="website.layout"><main>Compare Hello</main></t>'
                "</t>",
                "website_id": cls.website.id,
            }
        )
        cls.page = cls.env["website.page"].create(
            {
                "name": "Compare Test Page",
                "url": "/website_page_versioning_compare_test",
                "website_id": cls.website.id,
                "view_id": cls.page_view.id,
            }
        )
        cls.no_designer = new_test_user(
            cls.env,
            login="wpv_nodesigner",
            groups="base.group_user",
        )
        cls.en_designer = new_test_user(
            cls.env,
            login="wpv_en_designer",
            groups="base.group_user,website.group_website_designer",
        )
        cls.en_designer.lang = "en_US"
        cls.designer_no_dev = new_test_user(
            cls.env,
            login="wpv_designer_nodev",
            groups="base.group_user,website.group_website_designer",
        )

    def _page_version_with_diff(self):
        """Capture a page version and change the live view afterwards."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.page_view.write(
            {
                "arch_db": self.page_view.arch_db.replace(
                    "Compare Hello", "Compare Modified"
                )
            }
        )
        return version

    def test_compare_page_ok(self):
        """A designer sees the comparison with the technical diff."""
        version = self._page_version_with_diff()
        version.published_override_url = "/custom-live-url"
        new_test_user(
            self.env,
            login="wpv_compare_controller_dev",
            groups="base.group_user,base.group_no_one,website.group_website_designer",
        )
        response = self.authenticated_open(
            f"/wpv/compare/{version.id}",
            login="wpv_compare_controller_dev",
            password="wpv_compare_controller_dev",
            expected="wpv_compare=1",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("wpv_compare=1", response.text)
        self.assertIn("--- published", response.text)
        self.assertIn("/custom-live-url", response.text)
        document = html.fromstring(response.content)
        edit_urls = document.xpath(
            '//div[contains(@class, "o_wpv_toolbar")]/a'
            '[contains(@href, "action-website.website_preview")]/@href'
        )
        self.assertEqual(len(edit_urls), 1)
        action_query = parse_qs(urlsplit(edit_urls[0]).query)
        edit = urlsplit(action_query["path"][0])
        self.assertEqual(edit.path, self.page.url)
        self.assertEqual(parse_qs(edit.query)["wpv_version_id"], [str(version.id)])

    def _compare_edit_path(self, version, lang=None):
        with MockRequest(self.env, website=self.website) as request:
            request.lang = Mock(code=lang or self.website.default_lang_id.code)
            request.render = Mock(return_value="<MockResponse>")
            WebsitePageVersioningController().compare(version.id)
            values = request.render.call_args.args[1]
        query = parse_qs(urlsplit(values["edit_url"]).query)
        return values, urlsplit(query["path"][0])

    def test_compare_edit_uses_version_page_with_override(self):
        version = self._page_version_with_diff()
        version.published_override_url = "/another-page?campaign=one"
        values, edit = self._compare_edit_path(version)
        self.assertEqual(values["published_url"], "/another-page?campaign=one")
        self.assertEqual(edit.path, self.page.url)
        self.assertEqual(parse_qs(edit.query)["wpv_version_id"], [str(version.id)])
        self.assertNotIn("wpv_compare", parse_qs(edit.query))

    def test_compare_edit_preserves_language(self):
        version = self._page_version_with_diff()
        lang = self._non_default_lang()
        if not lang:
            self.skipTest("Only one active language in this database.")
        values, edit = self._compare_edit_path(version, lang=lang)
        self.assertIn(f"lang={lang}", values["draft_url"])
        self.assertIn(f"lang={lang}", values["published_url"])
        self.assertEqual(edit.path, self.page.url)
        self.assertEqual(parse_qs(edit.query)["lang"], [lang])
        self.assertEqual(parse_qs(edit.query)["wpv_version_id"], [str(version.id)])

    def test_compare_archived_version_does_not_offer_editing(self):
        version = self._page_version_with_diff()
        version.action_archive()
        response = self.authenticated_open(
            f"/wpv/compare/{version.id}", expected="wpv_compare=1"
        )
        self.assertEqual(response.status_code, 200)
        document = html.fromstring(response.content)
        self.assertFalse(
            document.xpath(
                '//div[contains(@class, "o_wpv_toolbar")]/a'
                '[contains(@href, "action-website.website_preview")]'
            )
        )
        self.assertTrue(
            document.xpath(
                '//div[contains(@class, "o_wpv_toolbar")]/a'
                '[contains(@class, "btn-outline-primary")]'
            )
        )

    def test_compare_no_technical_diff_without_dev_group(self):
        """Designers without dev mode get no technical diff block."""
        version = self._page_version_with_diff()
        response = self.authenticated_open(
            f"/wpv/compare/{version.id}",
            login="wpv_designer_nodev",
            password="wpv_designer_nodev",
            expected="wpv_compare=1",
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("--- published", response.text)

    def _non_default_lang(self):
        default = self.website.default_lang_id.code
        return next(
            (
                code
                for code in self.env["res.lang"]
                .search([("active", "=", True)])
                .mapped("code")
                if code != default
            ),
            None,
        )

    def test_compare_lang_branch(self):
        """A non-default request language is carried in the links."""
        version = self._page_version_with_diff()
        lang = self._non_default_lang()
        if not lang:
            self.skipTest("Only one active language in this database.")
        with MockRequest(
            self.env, website=self.website, context={"lang": lang}
        ) as request:
            request.render = Mock(return_value="<MockResponse>")
            controller = WebsitePageVersioningController()
            controller.compare(version.id)
            values = request.render.call_args.args[1]
            self.assertIn(f"lang={lang}", values["draft_url"])
            self.assertIn(f"lang={lang}", values["published_url"])

    def test_compare_unknown_version_not_found(self):
        """An unknown version id returns 404."""
        response = self.authenticated_open("/wpv/compare/99999999", expected_status=404)
        self.assertEqual(response.status_code, 404)

    def test_compare_forbidden_for_non_designer(self):
        """Users without the website designer group get a 403."""
        version = self._page_version_with_diff()
        response = self.authenticated_open(
            f"/wpv/compare/{version.id}",
            login="wpv_nodesigner",
            password="wpv_nodesigner",
            expected_status=403,
        )
        self.assertEqual(response.status_code, 403)
