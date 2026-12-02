# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).


from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestVersionCreateWizard(TransactionCase):
    """The create-version wizard for website pages."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_wizard_page",
                "type": "qweb",
                "key": "website_page_versioning.test_wizard_page",
                "arch_db": '<t name="Test" '
                't-name="website_page_versioning.test_wizard_page">'
                '<t t-call="website.layout"><main>Wizard Hello</main></t>'
                "</t>",
                "website_id": cls.website.id,
            }
        )
        cls.page = cls.env["website.page"].create(
            {
                "name": "Wizard Test Page",
                "url": "/website_page_versioning_wizard_test",
                "website_id": cls.website.id,
                "view_id": cls.page_view.id,
            }
        )

    def test_name_starts_empty(self):
        """The wizard never proposes a version name."""
        record = (
            self.env["website.page.version.create.wizard"]
            .with_context(default_page_id=self.page.id)
            .new({})
        )
        self.assertFalse(record.name)

    def test_action_create_page_blank_captures_snapshot(self):
        """A blank page wizard captures the current page content."""
        wizard = self.env["website.page.version.create.wizard"].create(
            {"page_id": self.page.id, "name": "Wizard page version"}
        )
        action = wizard.action_create()
        version = self.env["website.page.version"].browse(action["res_id"])
        self.assertEqual(version.page_id, self.page)
        self.assertEqual(version.name, "Wizard page version")
        self.assertIn("Wizard Hello", version.arch_db_snapshot)

    def test_action_create_page_from_source_version(self):
        """Copying from a source version reuses its snapshot."""
        source = self.env["website.page.version"].capture_snapshot(
            self.page, name="source"
        )
        self.page_view.write(
            {"arch_db": self.page_view.arch_db.replace("Wizard Hello", "Changed")}
        )
        wizard = self.env["website.page.version.create.wizard"].create(
            {
                "page_id": self.page.id,
                "name": "Wizard copy",
                "source_version_id": source.id,
            }
        )
        action = wizard.action_create()
        version = self.env["website.page.version"].browse(action["res_id"])
        self.assertNotEqual(version, source)
        self.assertIn("Wizard Hello", version.arch_db_snapshot)

    def test_action_create_page_without_page_raises(self):
        """A page-targeted wizard without page raises UserError."""
        wizard = self.env["website.page.version.create.wizard"].create(
            {"page_id": False, "name": "No page"}
        )
        with self.assertRaises(UserError):
            wizard.action_create()
