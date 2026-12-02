# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from types import SimpleNamespace
from unittest.mock import patch

from freezegun import freeze_time
from lxml import etree

from odoo.exceptions import UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user

from odoo.addons.http_routing.tests.common import MockRequest
from odoo.addons.website_page_versioning.models import website_page_schedule
from odoo.addons.website_page_versioning.tests.common import (
    AuthenticatedHttpCaseMixin,
)


def _make_page(env, website, key, name, url, arch=None):
    view = env["ir.ui.view"].create(
        {
            "name": key,
            "type": "qweb",
            "key": key,
            "arch_db": arch
            or (
                f'<t name="Test" t-name="{key}">'
                f'<t t-call="website.layout"><main>Hello {name}</main></t>'
                "</t>"
            ),
            "website_id": website.id,
        }
    )
    page = env["website.page"].create(
        {
            "name": name,
            "url": url,
            "website_id": website.id,
            "view_id": view.id,
            "website_published": True,
        }
    )
    return page, view


@tagged("post_install", "-at_install")
class TestVersionActions(TransactionCase):
    """Version actions: capture from views, copy, edit, compare, constraints."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page, cls.page_view = _make_page(
            cls.env,
            cls.website,
            "website_page_versioning.test_actions_page",
            "Actions Page",
            "/website_page_versioning_actions",
            arch=(
                '<t name="Test" t-name="website_page_versioning.test_actions_page">'
                '<t t-call="website.layout"><main>Hello Actions Page</main>'
                '<div class="oe_structure" id="actions-structure">'
                "Base Structure</div></t></t>"
            ),
        )
        cls.structure_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_actions_structure",
                "type": "qweb",
                "mode": "extension",
                "key": f"{cls.page_view.key}_wrap",
                "arch_db": (
                    "<data><xpath expr=\"//div[@id='actions-structure']\" "
                    'position="inside"><span>Structure</span></xpath></data>'
                ),
                "website_id": cls.website.id,
                "inherit_id": cls.page_view.id,
            }
        )
        cls.nested_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_actions_nested",
                "type": "qweb",
                "mode": "extension",
                "key": f"{cls.page_view.key}_wrap_nested",
                "arch_db": (
                    "<data><xpath expr=\"//div[@id='actions-structure']\" "
                    'position="inside"><span id="actions-nested">Nested</span>'
                    "</xpath></data>"
                ),
                "website_id": cls.website.id,
                "inherit_id": cls.structure_view.id,
            }
        )

    def test_capture_from_views_ok(self):
        """Capturing from a view list resolves the page and snapshots it."""
        version = self.env["website.page.version"].capture_from_views(
            [self.page_view.id, self.structure_view.id], name="from views"
        )
        self.assertEqual(version.page_id, self.page)
        snapshot = json.loads(version.arch_db_snapshot)
        self.assertIn("Hello Actions Page", snapshot.get("en_US", ""))

    def test_capture_from_views_no_ids(self):
        """An empty view list raises."""
        with self.assertRaises(UserError):
            self.env["website.page.version"].capture_from_views([])

    def test_capture_from_views_unknown_ids(self):
        """Unknown view ids raise."""
        with self.assertRaises(UserError):
            self.env["website.page.version"].capture_from_views([9999999])

    def test_capture_from_views_no_page(self):
        """Views without a served page raise."""
        orphan = self.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_actions_orphan",
                "type": "qweb",
                "key": "website_page_versioning.test_actions_orphan",
                "arch_db": '<t name="Orphan"><div/></t>',
                "website_id": self.website.id,
            }
        )
        with self.assertRaises(UserError):
            self.env["website.page.version"].capture_from_views([orphan.id])

    def test_capture_includes_nested_structures(self):
        """Nested oe_structure children are captured by key pattern."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        keys = version.structure_snapshot_ids.mapped("view_key")
        self.assertIn(self.structure_view.key, keys)
        self.assertIn(self.nested_view.key, keys)

    def test_copy_version(self):
        """Copy creates an independent draft with its own snapshots."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        duplicate = version.copy()
        self.assertNotEqual(duplicate, version)
        self.assertEqual(duplicate.state, "draft")
        self.assertTrue(duplicate.name.startswith(f"{version.name} (copy)"))
        self.assertEqual(
            set(duplicate.structure_snapshot_ids.mapped("view_key")),
            set(version.structure_snapshot_ids.mapped("view_key")),
        )
        duplicate.structure_snapshot_ids[0].arch_db_snapshot = "{}"
        self.assertNotEqual(
            duplicate.structure_snapshot_ids[0].arch_db_snapshot,
            version.structure_snapshot_ids[0].arch_db_snapshot,
        )

    def test_kanban_declares_target_fields(self):
        """The kanban card loads the page field used by the template."""
        arch = self.env["website.page.version"].get_view(view_type="kanban")["arch"]
        self.assertIn('name="page_id"', arch)

    def test_technical_snapshot_fields_match_the_target(self):
        arch = self.env["website.page.version"].get_view(view_type="form")["arch"]
        root = etree.fromstring(arch.encode())
        technical = root.xpath("//page[@name='technical']")[0]
        page_snapshots = technical.xpath("./div[@name='page_snapshots']")[0]
        self.assertTrue(page_snapshots.xpath(".//field[@name='arch_db_snapshot']"))
        self.assertTrue(
            page_snapshots.xpath(".//field[@name='structure_snapshot_ids']")
        )

    def test_technical_snapshot_upgrade_anchors(self):
        arch = self.env.ref(
            "website_page_versioning.website_page_version_view_form"
        ).arch_db
        root = etree.fromstring(arch.encode())
        for name in ("oe_structure_snapshots", "snapshot_raw"):
            self.assertTrue(root.xpath(f"//separator[@name='{name}']"))

    def test_spanish_view_and_preview_state_translations(self):
        from werkzeug.datastructures import MultiDict

        lang = self.env["res.lang"]._activate_lang("es_ES")
        self.assertTrue(lang)
        self.env["ir.module.module"]._load_module_terms(
            ["website_page_versioning"], ["es_ES"], overwrite=True
        )
        model = self.env["website.page.version"]
        arch = model.with_context(lang="es_ES").get_view(view_type="form")["arch"]
        root = etree.fromstring(arch.encode())
        self.assertGreaterEqual(
            len(root.xpath("//separator[@string='Instantánea']")), 1
        )
        self.assertIn("Esto reemplaza el contenido del borrador", arch)

        version = model.capture_snapshot(self.page)
        for code, expected in (("en_US", "Draft"), ("es_ES", "Borrador")):
            with MockRequest(
                self.env, website=self.website, context={"lang": code}
            ) as req:
                req.httprequest.args = MultiDict()
                req.render = lambda *args, **kwargs: SimpleNamespace()
                self.page.with_env(req.env)._render_version_snapshot(
                    req, version.with_env(req.env), "snapshot", show_ribbon=True
                )
                self.assertEqual(
                    req.env.context["wpv_preview_version"]["state_label"], expected
                )

    def test_unlink_removes_dedicated_snapshot_views(self):
        """Deleting a version removes its temporary rendering views."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        prefix = f"website_page_versioning.snapshot_{version.id}"
        self.assertTrue(
            self.env["ir.ui.view"].sudo().search([("key", "=", prefix)], limit=1)
        )
        version.unlink()
        self.assertFalse(
            self.env["ir.ui.view"].sudo().search([("key", "=", prefix)], limit=1)
        )

    def test_action_edit_draft(self):
        """The edit action opens the builder with the draft parameter."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        action = version.action_edit_draft()
        self.assertIn(f"wpv_version_id%3D{version.id}", action["url"])

    def test_action_edit_archived_page_rejected(self):
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.action_archive()
        with self.assertRaises(UserError):
            version.action_edit_draft()
        version.action_set_draft()
        self.assertIn("enable_editor=1", version.action_edit_draft()["url"])

    def test_action_compare(self):
        """The compare action opens the frontend comparison URL."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        dev = new_test_user(
            self.env,
            login="wpv_compare_dev",
            groups="base.group_no_one,website.group_website_designer",
        )
        with MockRequest(self.env, website=self.website) as request:
            request.session.debug = True
            action = version.with_user(dev).action_compare()
            self.assertEqual(action["url"], f"/wpv/compare/{version.id}?dev=1")
        designer = new_test_user(
            self.env,
            login="wpv_compare_designer",
            groups="website.group_website_designer",
        )
        action = version.with_user(designer).action_compare()
        self.assertEqual(action["url"], f"/wpv/compare/{version.id}")

    def test_action_view_versions(self):
        """The page smart-button filters versions by page."""
        action = self.page.action_view_versions()
        self.assertEqual(action["domain"], [("page_id", "=", self.page.id)])
        self.assertEqual(action["context"]["default_page_id"], self.page.id)

    def test_invalid_snapshot_json_rejected_at_create(self):
        """A malformed snapshot payload is rejected by the constraint."""
        with self.assertRaises(ValidationError):
            self.env["website.page.version"].create(
                {
                    "name": "Broken JSON",
                    "page_id": self.page.id,
                    "arch_db_snapshot": "{not-json",
                }
            )

    def test_invalid_snapshot_shape_rejected(self):
        """A valid JSON that is not ``{lang: xml}`` is rejected at create."""
        with self.assertRaises(ValidationError):
            self.env["website.page.version"].create(
                {
                    "name": "List snapshot",
                    "page_id": self.page.id,
                    "arch_db_snapshot": "[]",
                }
            )
        with self.assertRaises(ValidationError):
            self.env["website.page.version"].create(
                {
                    "name": "Non XML value",
                    "page_id": self.page.id,
                    "arch_db_snapshot": json.dumps({"en_US": "<t>unclosed"}),
                }
            )

    def test_snapshot_hash_stability(self):
        """The hash is stable for equal content and changes with content."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        first = version.snapshot_hash
        version.invalidate_recordset(["snapshot_hash"])
        self.assertEqual(version.snapshot_hash, first)
        version.arch_db_snapshot = version.arch_db_snapshot.replace("Hello", "Bye")
        version.invalidate_recordset(["snapshot_hash"])
        self.assertNotEqual(version.snapshot_hash, first)

    def test_activate_rejects_invalid_json_snapshot(self):
        """Activation of a corrupted snapshot raises a UserError."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.env.cr.execute(
            "UPDATE website_page_version SET arch_db_snapshot = '{bad' WHERE id = %s",
            (version.id,),
        )
        version.invalidate_recordset(["arch_db_snapshot"])
        with self.assertRaises(UserError):
            version.action_activate()

    def test_create_auto_captures_snapshot(self):
        """Creating a version without snapshot captures the page content."""
        version = self.env["website.page.version"].create(
            {"name": "Auto captured", "page_id": self.page.id}
        )
        self.assertIn(
            "Hello Actions Page",
            json.loads(version.arch_db_snapshot).get("en_US", ""),
        )

    def test_create_copies_source_snapshot(self):
        """Creating with source_version_id copies its snapshot."""
        source = self.env["website.page.version"].capture_snapshot(
            self.page, name="create source"
        )
        self.page_view.write(
            {
                "arch_db": self.page_view.arch_db.replace(
                    "Hello Actions Page", "Changed After Source"
                )
            }
        )
        version = self.env["website.page.version"].create(
            {
                "name": "From source",
                "page_id": self.page.id,
                "arch_db_snapshot": "{}",
                "source_version_id": source.id,
            }
        )
        self.assertIn(
            "Hello Actions Page",
            json.loads(version.arch_db_snapshot).get("en_US", ""),
        )
        self.assertFalse(version.source_version_id)

    def test_capture_view_arch_missing_row(self):
        """Capturing the arch of a deleted view returns an empty dict."""
        ghost = self.env["ir.ui.view"].create(
            {
                "name": "ghost",
                "type": "qweb",
                "key": "website_page_versioning.test_actions_ghost",
                "arch_db": '<t name="Ghost"><div/></t>',
                "website_id": False,
            }
        )
        ghost.unlink()
        self.assertEqual(self.env["website.page.version"]._capture_view_arch(ghost), {})

    def test_oe_structure_views_without_website(self):
        """Generic views (no website) skip the website filter."""
        generic = self.env["ir.ui.view"].create(
            {
                "name": "generic",
                "type": "qweb",
                "key": "website_page_versioning.test_actions_generic",
                "arch_db": '<t name="Generic"><div/></t>',
                "website_id": False,
            }
        )
        views = self.env["website.page.version"]._get_oe_structure_views(generic)
        self.assertFalse(views)

    def test_capture_from_views_resolves_page_via_parent(self):
        """A child view alone resolves the page through its parent."""
        version = self.env["website.page.version"].capture_from_views(
            [self.structure_view.id], name="via parent"
        )
        self.assertEqual(version.page_id, self.page)

    def test_update_from_dedicated_views_guards(self):
        """Non-draft versions and foreign views are ignored."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.action_activate()
        self.assertFalse(version._update_from_dedicated_views(self.page_view))
        draft = self.env["website.page.version"].capture_snapshot(
            self.page, name="guard draft"
        )
        self.assertFalse(draft._update_from_dedicated_views(self.page_view))

    def test_page_compare_archs_and_diff(self):
        """Page versions compare against the live published arch."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.page_view.write(
            {
                "arch_db": self.page_view.arch_db.replace(
                    "Hello Actions Page", "Live Changed"
                )
            }
        )
        archs = version.get_compare_archs("en_US")
        self.assertIn("Hello Actions Page", archs["draft"])
        self.assertIn("Live Changed", archs["published"])
        diff = version._get_diff_with_published("en_US")
        self.assertIn("--- published", diff)
        self.assertIn("Hello Actions Page", diff)

    def test_lock_page_without_pages_is_noop(self):
        """Locking an empty recordset does nothing."""
        self.env["website.page.version"]._lock_page()

    def test_activate_archived_version_raises(self):
        """Archived versions cannot be activated."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.write({"state": "archived"})
        with self.assertRaises(UserError):
            version.action_activate()

    def test_activate_empty_snapshot_raises(self):
        """A version with an empty snapshot cannot be activated."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.env.cr.execute(
            "UPDATE website_page_version SET arch_db_snapshot = '' WHERE id = %s",
            (version.id,),
        )
        version.invalidate_recordset(["arch_db_snapshot"])
        with self.assertRaises(UserError):
            version.action_activate()

    def test_materialize_skips_empty_structures(self):
        """Structure snapshots without content are skipped."""
        version = self.env["website.page.version"].create(
            {
                "name": "Empty structures",
                "page_id": self.page.id,
                "arch_db_snapshot": "{}",
                "structure_snapshot_ids": [
                    (0, 0, {"view_key": "empty_key", "arch_db_snapshot": "{}"})
                ],
            }
        )
        version._materialize_snapshot_structures(self.page_view)
        self.assertFalse(
            self.env["ir.ui.view"]
            .sudo()
            .search([("key", "like", "website_page_versioning.snapshot_child_%%")])
        )

    def test_create_demo_data(self):
        """The demo data helper creates versions and a campaign."""
        model = self.env["website.page.version"]
        page = self.env.ref("website.contactus_page", raise_if_not_found=False)
        if not page:
            self.skipTest("Contact us page not available.")
        before = model.search_count([("page_id", "=", page.id)])
        model.action_create_demo_data()
        after = model.search_count([("page_id", "=", page.id)])
        self.assertGreaterEqual(after, before + 2)
        model.action_create_demo_data()
        self.assertEqual(model.search_count([("page_id", "=", page.id)]), after)

    def test_page_action_capture_snapshot(self):
        """Recapturing a page version refreshes its snapshot."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.page_view.write(
            {
                "arch_db": self.page_view.arch_db.replace(
                    "Hello Actions Page", "Recaptured Now"
                )
            }
        )
        self.assertTrue(version.action_capture_snapshot())
        self.assertIn(
            "Recaptured Now",
            json.loads(version.arch_db_snapshot).get("en_US", ""),
        )

    def test_page_capture_snapshot_respects_state(self):
        version = self.env["website.page.version"].capture_snapshot(self.page)
        for state in ("draft", "scheduled", "published", "archived"):
            with self.subTest(state=state):
                version.state = state
                if state in ("draft", "scheduled"):
                    self.assertTrue(version.action_capture_snapshot())
                else:
                    with self.assertRaises(UserError):
                        version.action_capture_snapshot()

    def test_snapshot_hash_tracks_structure_key(self):
        version = self.env["website.page.version"].capture_snapshot(self.page)
        old_hash = version.snapshot_hash
        structure = version.structure_snapshot_ids[:1]
        self.assertTrue(structure)
        structure.view_key = structure.view_key + "_changed"
        self.assertNotEqual(version.snapshot_hash, old_hash)

    def test_cache_key_includes_draft_version(self):
        """The page cache key carries the previewed version id."""
        from werkzeug.datastructures import MultiDict

        version = self.env["website.page.version"].capture_snapshot(self.page)
        with MockRequest(self.env, website=self.website) as request:
            request.httprequest.args = MultiDict({"wpv_version_id": str(version.id)})
            key = self.page._get_cache_key(request)
            self.assertIn(f"wpv_version_{version.id}", key)
            self.assertFalse(self.page._allow_to_use_cache(request))

    def test_restore_creates_missing_structure_views(self):
        """Activation recreates oe_structure views deleted since capture."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        keys = version.structure_snapshot_ids.mapped("view_key")
        self.assertTrue(keys)
        self.env["ir.ui.view"].search([("key", "in", keys)]).unlink()
        version.action_activate()
        for key in keys:
            self.assertTrue(
                self.env["ir.ui.view"].search(
                    [("key", "=", key), ("website_id", "=", self.website.id)]
                )
            )

    def test_restore_removes_structure_views_missing_from_snapshot(self):
        """Activation removes website-specific structures absent from snapshot."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        keys = version.structure_snapshot_ids.mapped("view_key")
        self.assertTrue(keys)
        version.write({"structure_snapshot_ids": [(5, 0, 0)]})
        version.action_activate()
        self.assertFalse(
            self.env["ir.ui.view"].search(
                [("key", "in", keys), ("website_id", "=", self.website.id)]
            )
        )

    def test_version_count_compute(self):
        """The page version counter follows the captured versions."""
        self.page.invalidate_recordset(["version_count"])
        before = self.page.version_count
        self.env["website.page.version"].capture_snapshot(self.page, name="count me")
        self.page.invalidate_recordset(["version_count"])
        self.assertEqual(self.page.version_count, before + 1)


@tagged("post_install", "-at_install")
class TestIrUiViewSaveBranches(TransactionCase):
    """The save override: no-op on regular views, recapture on snapshots."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page, cls.view = _make_page(
            cls.env,
            cls.website,
            "website_page_versioning.test_save_branch",
            "Save Branch Page",
            "/website_page_versioning_save_branch",
        )

    def test_save_regular_view_is_noop(self):
        """Saving a view without the snapshot prefix skips recapture."""
        self.view.with_context(lang="en_US").save(
            "<p>Changed</p>", "/t[1]/t[1]/main[1]"
        )
        self.assertIn("Changed", self.view.with_context(lang="en_US").arch_db)
        self.assertFalse(
            self.env["website.page.version"].search([("page_id", "=", self.page.id)])
        )

    def test_save_archived_snapshot_rejected(self):
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.action_archive()
        snapshot = version._get_snapshot_view("snapshot").with_context(lang="en_US")
        snapshot_before = snapshot.arch_db
        version_before = version.arch_db_snapshot
        published_before = self.view.with_context(lang="en_US").arch_db
        with MockRequest(self.env, website=self.website), self.assertRaises(UserError):
            snapshot.save("<main>NOT SAVED</main>", "/t[1]/t[1]/main[1]")
        self.assertEqual(snapshot.arch_db, snapshot_before)
        self.assertEqual(version.arch_db_snapshot, version_before)
        self.assertEqual(self.view.with_context(lang="en_US").arch_db, published_before)

    def test_save_recaptures_from_website_copy(self):
        """The COW copy is recaptured and the rendered view is refreshed."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        dedicated = version._get_snapshot_view("snapshot")
        cow = self.env["ir.ui.view"].create(
            {
                "name": "cow copy",
                "type": "qweb",
                "key": f"website_page_versioning.snapshot_{version.id}",
                "arch_db": '<t name="C" '
                't-name="website_page_versioning.test_save_branch">'
                '<t t-call="website.layout"><main>COW CONTENT</main></t></t>',
                "website_id": self.website.id,
            }
        )
        with MockRequest(self.env, website=self.website):
            dedicated.with_context(lang="en_US").save(
                "<p>Changed</p>", "/t[1]/t[1]/main[1]"
            )
        snapshot = json.loads(version.arch_db_snapshot)
        self.assertIn("Changed", snapshot.get("en_US", ""))
        dedicated.invalidate_recordset(["arch_db", "arch"])
        self.assertIn("Changed", dedicated.with_context(lang="en_US").arch_db)
        self.assertIn("Changed", cow.with_context(lang="en_US").arch_db)

    def test_save_snapshot_child_persists(self):
        """Editing an oe_structure child recaptures its structure snapshot."""
        structure_key = f"{self.view.key}_oe_structure_test"
        self.env["ir.ui.view"].create(
            {
                "name": structure_key,
                "type": "qweb",
                "mode": "extension",
                "key": structure_key,
                "arch_db": (
                    '<data><xpath expr="//main" position="inside">'
                    '<div class="oe_structure" id="oe_structure_test">'
                    "<p>ORIGINAL CHILD</p></div></xpath></data>"
                ),
                "website_id": self.website.id,
                "inherit_id": self.view.id,
            }
        )
        version = self.env["website.page.version"].capture_snapshot(self.page)
        snapshot = version.structure_snapshot_ids.filtered(
            lambda item: item.view_key == structure_key
        )
        self.assertTrue(snapshot)
        child_key = f"website_page_versioning.snapshot_child_{version.id}_{snapshot.id}"
        child = (
            self.env["ir.ui.view"]
            .sudo()
            .search([("key", "=", child_key), ("website_id", "=", False)], limit=1)
        )
        self.assertTrue(child)
        child.with_context(
            lang="en_US", delay_translations=True, website_id=False
        ).save(
            '<div class="oe_structure" id="oe_structure_test">'
            "<p>EDITED CHILD</p></div>",
            "/data/xpath[1]/div[1]",
        )
        snapshot.invalidate_recordset(["arch_db_snapshot"])
        self.assertIn("EDITED CHILD", snapshot.arch_db_snapshot)
        # Rematerializing keeps the edit: the child is rewritten from the
        # version snapshot, which now holds the saved content.
        version._prepare_snapshot_view()
        rematerialized = (
            self.env["ir.ui.view"]
            .sudo()
            .search([("key", "=", child_key), ("website_id", "=", False)], limit=1)
        )
        self.assertIn(
            "EDITED CHILD", version._capture_view_arch(rematerialized)["en_US"]
        )

    def test_save_main_view_keeps_structure_snapshots(self):
        """Saving the main snapshot view does not wipe the oe_structure ones."""
        structure_key = f"{self.view.key}_oe_structure_keep"
        self.env["ir.ui.view"].create(
            {
                "name": structure_key,
                "type": "qweb",
                "mode": "extension",
                "key": structure_key,
                "arch_db": (
                    '<data><xpath expr="//main" position="inside">'
                    '<div class="oe_structure" id="oe_structure_keep">'
                    "<p>KEEP ME</p></div></xpath></data>"
                ),
                "website_id": self.website.id,
                "inherit_id": self.view.id,
            }
        )
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.assertTrue(version.structure_snapshot_ids)
        main = (
            self.env["ir.ui.view"]
            .sudo()
            .search(
                [
                    ("key", "=", f"website_page_versioning.snapshot_{version.id}"),
                    ("website_id", "=", False),
                ],
                limit=1,
            )
        )
        main.with_context(lang="en_US", delay_translations=True, website_id=False).save(
            "<main>Changed main</main>", "/t[1]/t[1]/main[1]"
        )
        version.invalidate_recordset(["arch_db_snapshot", "structure_snapshot_ids"])
        self.assertIn("Changed main", version.arch_db_snapshot)
        self.assertTrue(version.structure_snapshot_ids)
        self.assertTrue(
            any(
                "KEEP ME"
                in (json.loads(item.arch_db_snapshot or "{}").get("en_US") or "")
                for item in version.structure_snapshot_ids
            )
        )

    def test_save_non_digit_token_is_noop(self):
        """A snapshot key without a numeric version id is ignored."""
        view = self.env["ir.ui.view"].create(
            {
                "name": "nondigit",
                "type": "qweb",
                "key": "website_page_versioning.snapshot_notanumber",
                "arch_db": '<t name="N" '
                't-name="website_page_versioning.test_save_branch">'
                '<t t-call="website.layout"><main>N</main></t></t>',
                "website_id": self.website.id,
            }
        )
        view.with_context(lang="en_US").save("<p>Changed</p>", "/t[1]/t[1]/main[1]")
        self.assertIn("Changed", view.with_context(lang="en_US").arch_db)

    def test_save_unknown_snapshot_token_is_noop(self):
        """A snapshot key with an unknown version id does not crash."""
        view = self.env["ir.ui.view"].create(
            {
                "name": "ghost",
                "type": "qweb",
                "key": "website_page_versioning.snapshot_99999999",
                "arch_db": '<t name="Ghost" '
                't-name="website_page_versioning.ghost">'
                '<t t-call="website.layout">'
                "<main>Ghost</main></t></t>",
                "website_id": self.website.id,
            }
        )
        view.with_context(lang="en_US").save("<p>Changed</p>", "/t[1]/t[1]/main[1]")
        self.assertIn("Changed", view.with_context(lang="en_US").arch_db)


@tagged("post_install", "-at_install")
class TestScheduleActions(TransactionCase):
    """Schedule actions: overlap, cancel, finish and cron processing."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page, cls.view = _make_page(
            cls.env,
            cls.website,
            "website_page_versioning.test_schedule_actions",
            "Schedule Actions Page",
            "/website_page_versioning_schedule_actions",
        )
        cls.enterClassContext(patch.object(website_page_schedule._logger, "exception"))

    def _schedule(self, name, date_start, date_end=False, priority=10, version=None):
        version = version or self.env["website.page.version"].capture_snapshot(
            self.page, name=name
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": name,
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": date_start,
                "date_end": date_end,
                "priority": priority,
            }
        )
        return schedule

    def _process_only_page(self):
        model = self.env["website.page.schedule"]
        search = type(model).search

        def search_own_page(records, domain, *args, **kwargs):
            domain = [("page_id", "=", self.page.id)] + list(domain)
            return search(records, domain, *args, **kwargs)

        with patch.object(type(model), "search", search_own_page):
            model._cron_process_schedules()

    def test_campaign_log_uses_current_language(self):
        self.assertTrue(self.env["res.lang"]._activate_lang("es_ES"))
        schedule = self._schedule("translated", "2099-01-01 10:00:00")
        schedule.end_behavior = "keep"
        for code, expected in (
            ("en_US", "Kept the activated version."),
            ("es_ES", "Se mantiene la versión activada."),
        ):
            schedule.with_context(lang=code)._apply_end_behavior()
            self.assertEqual(schedule.log_ids.sorted("id")[-1].message, expected)

    def test_onchange_overlap_with_end_date(self):
        """An overlapping scheduled campaign raises a non-blocking warning."""
        self._schedule(
            "first",
            "2026-08-18 10:00:00",
            "2026-08-20 10:00:00",
        ).action_schedule()
        record = self.env["website.page.schedule"].new(
            {
                "page_id": self.page.id,
                "state": "scheduled",
                "date_start": "2026-08-19 10:00:00",
                "date_end": "2026-08-21 10:00:00",
            }
        )
        result = record._onchange_overlap()
        self.assertTrue(result and result.get("warning"))
        self.assertEqual(result["warning"]["title"], "Overlapping campaign")

    def test_onchange_overlap_without_end_date(self):
        """An open-ended active campaign warns about later starts."""
        self._schedule("open ended", "2026-08-18 10:00:00").action_schedule()
        record = self.env["website.page.schedule"].new(
            {
                "page_id": self.page.id,
                "state": "scheduled",
                "date_start": "2026-08-19 10:00:00",
                "date_end": False,
            }
        )
        result = record._onchange_overlap()
        self.assertTrue(result and result.get("warning"))

    def test_onchange_no_overlap(self):
        """Disjoint campaigns do not warn."""
        self._schedule(
            "past",
            "2026-08-01 10:00:00",
            "2026-08-02 10:00:00",
        ).action_schedule()
        record = self.env["website.page.schedule"].new(
            {
                "page_id": self.page.id,
                "state": "scheduled",
                "date_start": "2026-08-19 10:00:00",
                "date_end": "2026-08-21 10:00:00",
            }
        )
        self.assertIsNone(record._onchange_overlap())

    def test_action_cancel_restores_draft_version(self):
        """Cancelling puts the linked scheduled version back to draft."""
        schedule = self._schedule("cancel me", "2026-08-18 10:00:00")
        schedule.action_schedule()
        self.assertEqual(schedule.version_id.state, "scheduled")
        schedule.action_cancel()
        self.assertEqual(schedule.state, "cancelled")
        self.assertEqual(schedule.version_id.state, "draft")

    def test_archive_version_with_scheduled_campaign(self):
        schedule = self._schedule(
            "scheduled campaign", "2099-01-01 10:00:00", "2099-01-01 11:00:00"
        )
        schedule.action_schedule()
        unrelated = self.env["website.page.version"].capture_snapshot(self.page)
        with self.assertRaises(UserError):
            (schedule.version_id | unrelated).action_archive()
        self.assertEqual(schedule.version_id.state, "scheduled")
        self.assertEqual(unrelated.state, "draft")
        self.assertEqual(schedule.state, "scheduled")

    def test_archive_draft_version_with_pending_campaign(self):
        schedule = self._schedule(
            "pending campaign", "2099-01-01 10:00:00", "2099-01-01 11:00:00"
        )
        schedule.action_schedule()
        schedule.version_id.state = "draft"
        with self.assertRaises(UserError):
            schedule.version_id.action_archive()
        self.assertEqual(schedule.version_id.state, "draft")

    def test_archive_draft_version_with_active_campaign(self):
        schedule = self._schedule(
            "active campaign", "2099-01-01 10:00:00", "2099-01-01 11:00:00"
        )
        schedule.action_schedule()
        schedule.state = "active"
        schedule.version_id.state = "draft"
        with self.assertRaises(UserError):
            schedule.version_id.action_archive()
        self.assertEqual(schedule.version_id.state, "draft")

    def test_archive_version_without_pending_campaign(self):
        draft = self._schedule("draft campaign", "2099-01-01 10:00:00")
        draft.version_id.action_archive()
        self.assertEqual(draft.version_id.state, "archived")
        cancelled = self._schedule("cancelled campaign", "2099-01-02 10:00:00")
        cancelled.action_schedule()
        cancelled.action_cancel()
        cancelled.version_id.action_archive()
        self.assertEqual(cancelled.version_id.state, "archived")

    def test_cancel_one_of_two_campaigns_sharing_a_version(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        version = first.version_id
        second = self._schedule(
            "second", "2099-01-02 10:00:00", "2099-01-02 11:00:00", version=version
        )
        first.action_schedule()
        second.action_schedule()
        first.action_cancel()
        self.assertEqual(second.state, "scheduled")
        self.assertEqual(version.state, "scheduled")
        second.action_cancel()
        self.assertEqual(version.state, "draft")

    def test_cancel_draft_campaign_with_shared_scheduled_version(self):
        scheduled = self._schedule(
            "scheduled", "2099-01-01 10:00:00", "2099-01-01 11:00:00"
        )
        draft = self._schedule(
            "draft", "2099-01-02 10:00:00", version=scheduled.version_id
        )
        scheduled.action_schedule()
        draft.action_cancel()
        self.assertEqual(scheduled.state, "scheduled")
        self.assertEqual(scheduled.version_id.state, "scheduled")

    def test_cancel_all_campaigns_sharing_a_version(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        second = self._schedule(
            "second", "2099-01-02 10:00:00", version=first.version_id
        )
        first.action_schedule()
        second.action_schedule()
        (first | second).action_cancel()
        self.assertEqual(first.state, "cancelled")
        self.assertEqual(second.state, "cancelled")
        self.assertEqual(first.version_id.state, "draft")

    def test_shared_version_after_campaign_restores_previous(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        version = first.version_id
        second = self._schedule(
            "second", "2099-01-02 10:00:00", "2099-01-02 11:00:00", version=version
        )
        first.action_schedule()
        second.action_schedule()
        first._do_activate()
        self.assertEqual(version.state, "published")
        first._do_finish()
        self.assertEqual(first.state, "done")
        self.assertEqual(second.state, "scheduled")
        self.assertEqual(version.state, "scheduled")
        second._do_activate()
        self.assertEqual(second.state, "active")
        self.assertEqual(version.state, "published")
        second._do_finish()
        self.assertEqual(second.state, "done")
        self.assertEqual(version.state, "archived")

    def test_cancel_active_campaign_with_shared_scheduled_version(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        version = first.version_id
        second = self._schedule(
            "second", "2099-01-02 10:00:00", "2099-01-02 11:00:00", version=version
        )
        first.action_schedule()
        second.action_schedule()
        first._do_activate()
        first.action_cancel()
        self.assertEqual(first.state, "cancelled")
        self.assertEqual(second.state, "scheduled")
        self.assertEqual(version.state, "scheduled")
        second._do_activate()
        self.assertEqual(second.state, "active")
        self.assertEqual(version.state, "published")

    def test_cancel_active_and_scheduled_campaigns_together(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        second = self._schedule(
            "second", "2099-01-02 10:00:00", version=first.version_id
        )
        first.action_schedule()
        second.action_schedule()
        first._do_activate()
        (first | second).action_cancel()
        self.assertEqual(first.state, "cancelled")
        self.assertEqual(second.state, "cancelled")
        self.assertEqual(first.version_id.state, "archived")

    def test_manual_activation_keeps_shared_version_scheduled(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        version = first.version_id
        second = self._schedule(
            "second", "2099-01-02 10:00:00", "2099-01-02 11:00:00", version=version
        )
        first.action_schedule()
        second.action_schedule()
        first._do_activate()
        other = self.env["website.page.version"].capture_snapshot(self.page)
        other.action_activate(backup=False)
        self.assertEqual(version.state, "scheduled")
        self.assertEqual(second.state, "scheduled")
        self.assertEqual(other.state, "published")

    def test_keep_campaign_preserves_shared_published_version(self):
        first = self._schedule("first", "2099-01-01 10:00:00", "2099-01-01 11:00:00")
        version = first.version_id
        second = self._schedule(
            "second", "2099-01-02 10:00:00", "2099-01-02 11:00:00", version=version
        )
        first.end_behavior = "keep"
        first.action_schedule()
        second.action_schedule()
        first._do_activate()
        first._do_finish()
        self.assertEqual(version.state, "published")
        self.assertEqual(second.state, "scheduled")
        second._do_activate()
        self.assertEqual(second.state, "active")
        self.assertEqual(version.state, "published")

    def test_action_cancel_active_applies_end_behavior(self):
        """Cancelling an active campaign applies its end behavior."""
        active = self._schedule("active one", "2026-08-18 10:00:00")
        active.action_schedule()
        active.version_id.state = "published"
        active.state = "active"
        done = self._schedule("done one", "2026-08-01 10:00:00")
        done.state = "done"
        active.action_cancel()
        done.action_cancel()
        self.assertEqual(active.state, "cancelled")
        self.assertEqual(active.version_id.state, "published")
        self.assertEqual(done.state, "done")
        self.assertTrue(active.log_ids.filtered(lambda log: log.action == "rollback"))

    @freeze_time("2026-08-18 10:05:00")
    def test_cancel_open_ended_campaign_restores_previous(self):
        """An open-ended active campaign can be cancelled (no date_end)."""
        schedule = self._schedule("open ended", "2026-08-18 10:00:00")
        schedule.action_schedule()
        self._process_only_page()
        self.assertEqual(schedule.state, "active")
        self.assertTrue(schedule.previous_version_id)
        schedule.action_cancel()
        self.assertEqual(schedule.state, "cancelled")
        self.assertEqual(schedule.previous_version_id.state, "published")
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "rollback"))

    @freeze_time("2026-08-18 10:05:00")
    def test_cancel_open_ended_campaign_keeps_version(self):
        """Cancelling with end_behavior=keep leaves the version published."""
        schedule = self._schedule("open keep", "2026-08-18 10:00:00")
        schedule.end_behavior = "keep"
        schedule.action_schedule()
        self._process_only_page()
        self.assertEqual(schedule.state, "active")
        schedule.action_cancel()
        self.assertEqual(schedule.state, "cancelled")
        self.assertEqual(schedule.version_id.state, "published")
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "keep"))

    def test_cancel_open_ended_unblocks_future_campaign(self):
        """After cancelling an open-ended campaign a new one can be scheduled."""
        open_ended = self._schedule("open block", "2026-08-18 10:00:00")
        open_ended.action_schedule()
        later = self._schedule("later", "2026-09-01 10:00:00", "2026-09-02 10:00:00")
        with self.assertRaises(ValidationError):
            later.action_schedule()
        open_ended.action_cancel()
        later.action_schedule()
        self.assertEqual(later.state, "scheduled")

    def test_onchange_early_returns(self):
        """Draft campaigns and missing dates skip the overlap check."""
        record = self.env["website.page.schedule"].new(
            {"page_id": self.page.id, "state": "draft"}
        )
        self.assertIsNone(record._onchange_overlap())
        record = self.env["website.page.schedule"].new(
            {"page_id": self.page.id, "state": "scheduled"}
        )
        self.assertIsNone(record._onchange_overlap())

    def test_onchange_overlap_excludes_self(self):
        """A stored record excludes itself from the overlap search."""
        first = self._schedule("stored", "2026-08-18 10:00:00")
        first.action_schedule()
        result = first._onchange_overlap()
        self.assertIsNone(result)

    @freeze_time("2026-08-18 10:05:00")
    def test_cron_survives_log_failures(self):
        """Logging errors are caught and reported instead of crashing."""
        winner = self._schedule("flaky winner", "2026-08-18 10:00:00")
        winner.action_schedule()
        real_log = type(winner)._log
        state = {"calls": 0}

        def flaky_log(self, action, message):
            state["calls"] += 1
            if state["calls"] == 1:
                raise RuntimeError("log boom")
            return real_log(self, action, message)

        with patch.object(type(winner), "_log", flaky_log):
            self._process_only_page()
        self.assertEqual(winner.state, "active")
        error = winner.log_ids.filtered(lambda log: log.action == "error")
        self.assertEqual(
            error.message,
            self.env._("Could not record the campaign event. See server log."),
        )

    @freeze_time("2026-08-18 10:05:00")
    def test_cron_limits_identical_failures_without_hiding_other_errors(self):
        schedule = self._schedule("repeated failure", "2026-08-18 10:00:00")
        schedule.action_schedule()
        model = self.env["website.page.schedule.log"]
        with (
            patch.object(type(schedule), "_do_activate") as activate,
            patch.object(website_page_schedule._logger, "exception") as server_log,
        ):
            activate.side_effect = UserError(self.env._("First failure"))
            self._process_only_page()
            self._process_only_page()
            self.assertEqual(activate.call_count, 2)
            self.assertEqual(server_log.call_count, 1)
            self.assertEqual(model.search_count([("schedule_id", "=", schedule.id)]), 1)

            activate.side_effect = UserError(self.env._("Another failure"))
            self._process_only_page()
            self.assertEqual(server_log.call_count, 2)
            self.assertEqual(model.search_count([("schedule_id", "=", schedule.id)]), 2)

            with freeze_time("2026-08-18 11:06:00"):
                self._process_only_page()
            self.assertEqual(server_log.call_count, 3)
            self.assertEqual(model.search_count([("schedule_id", "=", schedule.id)]), 3)
        self.assertEqual(schedule.state, "scheduled")

    @freeze_time("2026-08-18 10:05:00")
    def test_skipped_campaign_does_not_repeat_identical_log(self):
        schedule = self._schedule("repeated skip", "2026-08-18 10:00:00")
        model = self.env["website.page.schedule.log"]
        schedule._log_safely("skip", "Skipped first")
        schedule._log_safely("skip", "Skipped first")
        self.assertEqual(model.search_count([("schedule_id", "=", schedule.id)]), 1)
        schedule._log_safely("skip", "Skipped another")
        self.assertEqual(model.search_count([("schedule_id", "=", schedule.id)]), 2)
        with freeze_time("2026-08-18 11:06:00"):
            schedule._log_safely("skip", "Skipped another")
        self.assertEqual(model.search_count([("schedule_id", "=", schedule.id)]), 3)

    @freeze_time("2026-08-18 10:05:00")
    def test_identical_errors_from_different_origins_are_logged(self):
        schedule = self._schedule("different origins", "2026-08-18 10:00:00")

        def first_failure():
            raise UserError(self.env._("Same message"))

        def second_failure():
            raise UserError(self.env._("Same message"))

        with patch.object(website_page_schedule._logger, "exception") as server_log:
            for failure in (first_failure, first_failure, second_failure):
                try:
                    failure()
                except UserError as error:
                    schedule._log_processing_error(error)
            self.assertEqual(server_log.call_count, 2)
        self.assertEqual(
            len(schedule.log_ids.filtered(lambda log: log.action == "error")), 2
        )

    def test_failed_log_lookup_does_not_break_the_transaction(self):
        schedule = self._schedule("log lookup failure", "2099-01-01 10:00:00")
        log_model = self.env["website.page.schedule.log"]

        def fail_search(records, *args, **kwargs):
            raise RuntimeError("simulated log lookup failure")

        with patch.object(type(log_model), "search", fail_search):
            self.assertFalse(schedule._has_recent_log("skip", "Skipped"))
        schedule._log_safely("skip", "Skipped")
        self.assertEqual(schedule.log_ids.message, "Skipped")

    def test_log_failure_message_in_spanish(self):
        self.assertTrue(self.env["res.lang"]._activate_lang("es_ES"))
        schedule = self._schedule("translated log error", "2099-01-01 10:00:00")
        real_log = type(schedule)._log

        def fail_activation_log(record, action, message):
            if action == "activate":
                raise ValueError("Log failed")
            return real_log(record, action, message)

        with (
            patch.object(type(schedule), "_log", fail_activation_log),
            patch.object(website_page_schedule._logger, "exception"),
        ):
            schedule.with_context(lang="es_ES")._log_safely("activate", "")
            self.assertEqual(
                schedule.log_ids.message,
                "No se ha podido registrar el evento de la campaña. "
                "Consulta el registro del servidor.",
            )
            try:
                raise UserError(self.env._("Test failure"))
            except UserError as error:
                schedule.with_context(lang="es_ES")._log_processing_error(error)
        message = schedule.log_ids.sorted("id")[-1].message
        self.assertRegex(
            message,
            r"^El procesamiento ha fallado\. Consulta el registro del servidor\. "
            r"Referencia: [0-9a-f]{12}$",
        )

    @freeze_time("2026-08-18 10:05:00")
    def test_cron_rolls_back_partial_activation(self):
        schedule = self._schedule("partial", "2026-08-18 10:00:00")
        schedule.action_schedule()
        original_arch = self.view.arch_db

        def fail_after_changes(record):
            record.page_id.view_id.write({"arch_db": "<t>PARTIAL</t>"})
            record.state = "active"
            raise UserError(self.env._("Simulated activation failure"))

        with patch.object(type(schedule), "_do_activate", fail_after_changes):
            self._process_only_page()
        schedule.invalidate_recordset(["state"])
        self.view.invalidate_recordset(["arch_db"])
        self.assertEqual(schedule.state, "scheduled")
        self.assertEqual(self.view.arch_db, original_arch)
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "error"))

    @freeze_time("2026-08-18 10:05:00")
    def test_cron_rolls_back_partial_finish(self):
        schedule = self._schedule(
            "finish failure", "2026-08-18 10:00:00", "2026-08-18 10:04:00"
        )
        schedule.action_schedule()
        schedule.state = "active"
        original_arch = self.view.arch_db

        def fail_after_changes(record):
            record.page_id.view_id.write({"arch_db": "<t>PARTIAL FINISH</t>"})
            record.state = "done"
            raise UserError(self.env._("Simulated finish failure"))

        with patch.object(type(schedule), "_do_finish", fail_after_changes):
            self._process_only_page()
        schedule.invalidate_recordset(["state"])
        self.view.invalidate_recordset(["arch_db"])
        self.assertEqual(schedule.state, "active")
        self.assertEqual(self.view.arch_db, original_arch)
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "error"))

    @freeze_time("2026-08-18 10:05:00")
    def test_cron_rolls_back_database_failure(self):
        schedule = self._schedule("database failure", "2026-08-18 10:00:00")
        schedule.action_schedule()
        original_arch = self.view.arch_db

        def fail_after_changes(record):
            record.page_id.view_id.write({"arch_db": "<t>PARTIAL DATABASE</t>"})
            record.state = "active"
            raise RuntimeError("simulated database failure")

        with patch.object(type(schedule), "_do_activate", fail_after_changes):
            self._process_only_page()
        schedule.invalidate_recordset(["state"])
        self.view.invalidate_recordset(["arch_db"])
        self.assertEqual(schedule.state, "scheduled")
        self.assertEqual(self.view.arch_db, original_arch)
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "error"))

    @freeze_time("2026-08-18 10:05:00")
    def test_cron_keeps_activation_when_log_has_database_error(self):
        schedule = self._schedule("log database failure", "2026-08-18 10:00:00")
        schedule.action_schedule()
        real_log = type(schedule)._log

        def fail_activation_log(record, action, message):
            if action == "activate":
                raise RuntimeError("simulated database failure")
            return real_log(record, action, message)

        with patch.object(type(schedule), "_log", fail_activation_log):
            self._process_only_page()
        self.assertEqual(schedule.state, "active")
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "error"))

    @freeze_time("2026-08-18 10:05:00")
    def test_do_finish_without_previous_version(self):
        """Finishing without a rollback snapshot logs it and completes."""
        schedule = self._schedule("no previous", "2026-08-18 10:00:00")
        schedule.action_schedule()
        schedule._do_activate()
        schedule.previous_version_id = False
        schedule._do_finish()
        self.assertEqual(schedule.state, "done")
        messages = schedule.log_ids.filtered(
            lambda log: log.action == "rollback"
        ).mapped("message")
        self.assertTrue(any("No previous version" in msg for msg in messages))

    def test_action_schedule_rejects_overlap(self):
        """Scheduling an overlapping campaign raises a validation error."""
        winner = self._schedule("winner", "2026-08-18 10:00:00", priority=5)
        loser = self._schedule("loser", "2026-08-18 10:00:00", priority=20)
        winner.action_schedule()
        with self.assertRaises(ValidationError):
            loser.action_schedule()

    @freeze_time("2026-08-18 10:00:00")
    def test_schedule_published_version_rejected(self):
        """A published version cannot be scheduled and keeps its state."""
        schedule = self._schedule("published one", "2026-08-18 09:00:00")
        schedule.version_id.action_activate()
        schedule.version_id.invalidate_recordset(["state"])
        self.assertEqual(schedule.version_id.state, "published")
        with self.assertRaises(UserError):
            schedule.action_schedule()
        schedule.version_id.invalidate_recordset(["state"])
        self.assertEqual(schedule.version_id.state, "published")

    def test_single_published_version_per_page(self):
        """Publishing a second version of the same page is rejected."""
        first = self.env["website.page.version"].capture_snapshot(self.page)
        second = self.env["website.page.version"].capture_snapshot(self.page)
        first.state = "published"
        with self.assertRaises(ValidationError):
            second.state = "published"


@tagged("post_install", "-at_install")
class TestDraftRenderRoute(AuthenticatedHttpCaseMixin, HttpCase):
    """The page URL serves draft snapshots for designers only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page, cls.view = _make_page(
            cls.env,
            cls.website,
            "website_page_versioning.test_render_page",
            "Render Page",
            "/website_page_versioning_render",
        )
        cls.designer = new_test_user(
            cls.env,
            login="wpv_render_designer",
            groups="base.group_user,website.group_website_designer",
        )

    def _draft_version(self):
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.view.write(
            {
                "arch_db": self.view.arch_db.replace(
                    "Hello Render Page", "PUBLISHED-LIVE"
                )
            }
        )
        return version

    def test_draft_preview_for_designer(self):
        """Designers see the draft snapshot with the preview ribbon."""
        version = self._draft_version()
        response = self.authenticated_open(
            f"{self.page.url}?wpv_version_id={version.id}",
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="Hello Render Page",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hello Render Page", response.text)
        self.assertNotIn("PUBLISHED-LIVE", response.text)
        self.assertIn("o_website_page_versioning_preview_ribbon", response.text)

    def test_draft_hidden_from_anonymous(self):
        """Anonymous visitors always get the published content."""
        version = self._draft_version()
        response = self.url_open(f"{self.page.url}?wpv_version_id={version.id}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("PUBLISHED-LIVE", response.text)
        self.assertNotIn("Hello Render Page", response.text)

    def test_published_render_without_version_param(self):
        """Without the version parameter the published page is served."""
        self._draft_version()
        response = self.url_open(self.page.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("PUBLISHED-LIVE", response.text)

    def test_broken_snapshot_falls_back_to_published(self):
        """A corrupted snapshot falls back to the published rendering."""
        version = self._draft_version()
        self.env.cr.execute(
            "UPDATE website_page_version SET arch_db_snapshot = '{bad' WHERE id = %s",
            (version.id,),
        )
        version.invalidate_recordset(["arch_db_snapshot"])
        response = self.authenticated_open(
            f"{self.page.url}?wpv_version_id={version.id}",
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="PUBLISHED-LIVE",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("PUBLISHED-LIVE", response.text)

    def test_compare_param_skips_ribbon(self):
        """The compare query parameter hides the preview ribbon."""
        version = self._draft_version()
        response = self.authenticated_open(
            f"{self.page.url}?wpv_version_id={version.id}&wpv_compare=1",
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="Hello Render Page",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hello Render Page", response.text)
        self.assertNotIn("o_website_page_versioning_preview_ribbon", response.text)

    def test_second_render_reuses_snapshot_view(self):
        """Rendering the same draft twice reuses the dedicated views."""
        version = self._draft_version()
        url = f"{self.page.url}?wpv_version_id={version.id}"
        snapshot_view = (
            self.env["ir.ui.view"]
            .sudo()
            .search(
                [
                    ("key", "=", f"website_page_versioning.snapshot_{version.id}"),
                    ("website_id", "=", False),
                ]
            )
        )
        self.assertTrue(snapshot_view)
        first = self.authenticated_open(
            url,
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="Hello Render Page",
        )
        self.assertEqual(first.status_code, 200)
        second = self.authenticated_open(
            url,
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="Hello Render Page",
        )
        self.assertEqual(second.status_code, 200)
        self.assertIn("Hello Render Page", second.text)

    def test_version_of_another_page_falls_back(self):
        """A version id belonging to another page serves the published page."""
        other_page, _ = _make_page(
            self.env,
            self.website,
            "website_page_versioning.test_render_other",
            "Render Other Page",
            "/website_page_versioning_render_other",
        )
        other_version = self.env["website.page.version"].capture_snapshot(other_page)
        response = self.authenticated_open(
            f"{self.page.url}?wpv_version_id={other_version.id}",
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="Hello Render Page",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hello Render Page", response.text)

    def test_empty_snapshot_falls_back_to_published(self):
        """An empty snapshot falls back to the published rendering."""
        version = self.env["website.page.version"].create(
            {
                "name": "Empty snapshot",
                "page_id": self.page.id,
                "view_id": self.view.id,
                "arch_db_snapshot": "{}",
            }
        )
        response = self.authenticated_open(
            f"{self.page.url}?wpv_version_id={version.id}",
            login="wpv_render_designer",
            password="wpv_render_designer",
            expected="Hello Render Page",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hello Render Page", response.text)


@tagged("post_install", "-at_install")
class TestSnapshotBranding(TransactionCase):
    """The draft snapshot must expose an editable #wrap to the builder."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page, cls.page_view = _make_page(
            cls.env,
            cls.website,
            "website_page_versioning.test_branding_page",
            "Branding Page",
            "/website_page_versioning_branding",
            arch=(
                '<t name="Test" t-name="website_page_versioning.test_branding_page">'
                '<t t-call="website.layout"><div id="wrap" class="oe_structure">'
                "Hello Branding</div></t></t>"
            ),
        )

    def test_snapshot_wrap_is_branded_for_builder(self):
        """The snapshot #wrap carries the branding attributes and o_editable."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        snapshot_view = version._prepare_snapshot_view()
        arch = snapshot_view.with_context(lang="en_US").arch
        root = etree.fromstring(arch.encode())
        wrap = root.xpath("//div[@id='wrap']")[0]
        self.assertIn("o_editable", wrap.get("class").split())
        self.assertEqual(wrap.get("data-oe-model"), "ir.ui.view")
        self.assertEqual(wrap.get("data-oe-id"), str(snapshot_view.id))
        self.assertEqual(wrap.get("data-oe-field"), "arch")
        self.assertEqual(root.xpath(wrap.get("data-oe-xpath")), [wrap])

    def test_brand_snapshot_arch_is_idempotent(self):
        """Branding an already branded arch does not duplicate attributes."""
        arch = '<div id="wrap" class="oe_structure">x</div>'
        version_model = self.env["website.page.version"]
        branded = version_model._brand_snapshot_arch(arch, self.page_view)
        self.assertEqual(
            version_model._brand_snapshot_arch(branded, self.page_view), branded
        )

    def test_brand_empty_wrap_with_single_quoted_attributes(self):
        """Empty wraps and single-quoted attributes remain valid XML."""
        arch = (
            '<t t-name="website_page_versioning.empty">'
            "<t t-call='website.layout'><div id='wrap' class='oe_structure'/>"
            "</t></t>"
        )
        branded = self.env["website.page.version"]._brand_snapshot_arch(
            arch, self.page_view
        )
        root = etree.fromstring(branded.encode())
        wrap = root.xpath("//div[@id='wrap']")[0]
        self.assertEqual(wrap.get("data-oe-id"), str(self.page_view.id))
        self.assertIn("o_editable", wrap.get("class").split())
        self.assertEqual(root.xpath(wrap.get("data-oe-xpath")), [wrap])

    def test_combined_snapshot_keeps_editable_root_with_dynamic_content(self):
        """QWeb distribution must keep the snapshot wrap editable."""
        arch = (
            '<t name="Test" t-name="website_page_versioning.test_branding_page">'
            '<t t-call="website.layout"><div id="wrap" class="oe_structure">'
            '<t t-if="True"><section><p>Dynamic content</p></section></t>'
            "</div></t></t>"
        )
        self.page_view.with_context(lang="en_US").write({"arch_db": arch})
        version = self.env["website.page.version"].capture_snapshot(self.page)
        snapshot_view = version._get_snapshot_view("snapshot")
        combined = snapshot_view.with_context(inherit_branding=True)._get_view_etrees()[
            0
        ]
        wrap = combined.xpath("//div[@id='wrap']")[0]
        self.assertEqual(wrap.get("data-oe-model"), "ir.ui.view")
        self.assertEqual(wrap.get("data-oe-id"), str(snapshot_view.id))
        self.assertTrue(wrap.get("data-oe-xpath"))

    def test_inherited_snapshot_wrap_keeps_child_view_branding(self):
        """A replaced wrap keeps the dedicated child view as its save target."""
        key = f"{self.page_view.key}_wrap"
        self.env["ir.ui.view"].create(
            {
                "name": key,
                "type": "qweb",
                "mode": "extension",
                "key": key,
                "arch_db": (
                    '<data><xpath expr="//div[@id=\'wrap\']" position="replace">'
                    '<div id="wrap" class="oe_structure">'
                    '<t t-if="True"><section><p>Child content</p></section></t>'
                    "</div></xpath></data>"
                ),
                "website_id": self.website.id,
                "inherit_id": self.page_view.id,
            }
        )
        version = self.env["website.page.version"].capture_snapshot(self.page)
        structure = version.structure_snapshot_ids.filtered(
            lambda item: item.view_key == key
        )
        child_key = (
            f"website_page_versioning.snapshot_child_{version.id}_{structure.id}"
        )
        child = version._get_dedicated_view(child_key)
        self.assertTrue(child)
        snapshot_view = version._get_snapshot_view("snapshot")
        combined = snapshot_view.with_context(inherit_branding=True)._get_view_etrees()[
            0
        ]
        wrap = combined.xpath("//div[@id='wrap']")[0]
        self.assertEqual(wrap.get("data-oe-id"), str(child.id))
        self.assertTrue(wrap.get("data-oe-xpath"))
        child.with_context(
            lang="en_US", website_id=self.website.id, delay_translations=False
        ).save(
            '<div id="wrap" class="oe_structure"><p>Edited child</p></div>',
            wrap.get("data-oe-xpath"),
        )
        structure.invalidate_recordset(["arch_db_snapshot"])
        self.assertIn("Edited child", structure.arch_db_snapshot)
        self.assertNotIn("data-oe-id", structure.arch_db_snapshot)
        self.assertNotIn("Edited child", self.page_view.arch_db)

    def test_branding_distribution_for_regular_views_is_unchanged(self):
        """Regular page views keep the core branding behavior."""
        wrap = etree.fromstring(
            (
                f'<div id="wrap" data-oe-model="ir.ui.view" '
                f'data-oe-id="{self.page_view.id}" data-oe-field="arch" '
                'data-oe-xpath="/t/div"><t t-if="True"><p>Content</p></t></div>'
            ).encode()
        )
        self.page_view.with_context(inherit_branding=True).distribute_branding(wrap)
        self.assertIsNone(wrap.get("data-oe-model"))
        self.assertIsNone(wrap.get("data-oe-id"))

    def test_brand_uses_wrap_xpath_and_replaces_old_view_id(self):
        """The builder saves to the actual wrap of the current view."""
        arch = (
            '<t t-name="website_page_versioning.nested">'
            '<t t-set="foo" t-value="True"/>'
            '<t t-call="website.layout"><div data-id="wrap">Before</div>'
            '<div id="wrap" class="oe_structure">Content</div></t></t>'
        )
        model = self.env["website.page.version"]
        first = model._brand_snapshot_arch(arch, self.page_view)
        version = model.capture_snapshot(self.page)
        snapshot_view = version._get_snapshot_view("snapshot")
        branded = model._brand_snapshot_arch(first, snapshot_view)
        root = etree.fromstring(branded.encode())
        wrap = root.xpath("//div[@id='wrap']")[0]
        self.assertEqual(wrap.get("data-oe-id"), str(snapshot_view.id))
        self.assertEqual(root.xpath(wrap.get("data-oe-xpath")), [wrap])
        self.assertIsNone(root.xpath("//div[@data-id='wrap']")[0].get("data-oe-id"))

    def test_strip_branding_preserves_nested_field_metadata(self):
        """Cleaning the snapshot leaves embedded field metadata alone."""
        arch = (
            '<t><div id="wrap" class="oe_structure">'
            '<span data-oe-model="res.partner" data-oe-id="12">Name</span>'
            "</div></t>"
        )
        model = self.env["website.page.version"]
        cleaned = model._strip_snapshot_branding(
            model._brand_snapshot_arch(arch, self.page_view)
        )
        root = etree.fromstring(cleaned.encode())
        wrap = root.xpath("//div[@id='wrap']")[0]
        self.assertIsNone(wrap.get("data-oe-model"))
        self.assertEqual(wrap.xpath("./span")[0].get("data-oe-model"), "res.partner")
        self.assertEqual(wrap.xpath("./span")[0].get("data-oe-id"), "12")

    def test_save_snapshot_does_not_store_branding(self):
        """Saving the draft keeps editor metadata out of version data."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        snapshot_view = version._get_snapshot_view("snapshot")
        arch = snapshot_view.with_context(lang="en_US").arch
        root = etree.fromstring(arch.encode())
        xpath = root.xpath("//div[@id='wrap']")[0].get("data-oe-xpath")
        published_before = self.page_view.with_context(lang="en_US").arch_db
        snapshot_view.with_context(
            lang="en_US", website_id=self.website.id, delay_translations=False
        ).save(
            '<div id="wrap" class="oe_structure"><p>Edited draft</p></div>',
            xpath,
        )
        version.invalidate_recordset(["arch_db_snapshot"])
        stored_arch = json.loads(version.arch_db_snapshot)["en_US"]
        self.assertIn("Edited draft", stored_arch)
        self.assertNotIn("data-oe-model", stored_arch)
        self.assertNotIn("data-oe-id", stored_arch)
        self.assertEqual(
            self.page_view.with_context(lang="en_US").arch_db, published_before
        )

    def test_save_snapshot_with_nonstandard_wrap_xpath(self):
        """Saving a nonstandard arch does not replace a sibling of the wrap."""
        arch = (
            '<t name="Test" t-name="website_page_versioning.test_branding_page">'
            '<t t-set="foo" t-value="True"/><t t-call="website.layout">'
            '<div class="before"><p>Before wrap</p></div>'
            '<div id="wrap" class="oe_structure"><p>Original</p></div></t></t>'
        )
        self.page_view.with_context(lang="en_US").write({"arch_db": arch})
        version = self.env["website.page.version"].capture_snapshot(self.page)
        snapshot_view = version._get_snapshot_view("snapshot")
        root = etree.fromstring(snapshot_view.with_context(lang="en_US").arch.encode())
        xpath = root.xpath("//div[@id='wrap']")[0].get("data-oe-xpath")
        snapshot_view.with_context(
            lang="en_US", website_id=self.website.id, delay_translations=False
        ).save('<div id="wrap" class="oe_structure"><p>Edited</p></div>', xpath)
        version.invalidate_recordset(["arch_db_snapshot"])
        stored = json.loads(version.arch_db_snapshot)["en_US"]
        self.assertIn("Before wrap", stored)
        self.assertIn("Edited", stored)
        self.assertIn("Original", self.page_view.with_context(lang="en_US").arch_db)
        self.assertNotIn("Edited", self.page_view.with_context(lang="en_US").arch_db)

    def test_legacy_branding_is_removed_from_copy_and_activation(self):
        """Legacy metadata is removed from copies and published views."""
        model = self.env["website.page.version"]
        version = model.capture_snapshot(self.page)
        arch_by_lang = json.loads(version.arch_db_snapshot)
        arch_by_lang["es_ES"] = arch_by_lang["en_US"].replace(
            "Hello Branding", "Hola Branding"
        )
        version.write(
            {
                "arch_db_snapshot": json.dumps(
                    {
                        lang: model._brand_snapshot_arch(arch, self.page_view)
                        for lang, arch in arch_by_lang.items()
                    }
                )
            }
        )
        duplicate = version.copy()
        duplicate_archs = json.loads(duplicate.arch_db_snapshot)
        self.assertIn("Hola Branding", duplicate_archs["es_ES"])
        for arch in duplicate_archs.values():
            self.assertNotIn("data-oe-id", arch)
        from_source = model.create(
            {
                "name": "From legacy snapshot",
                "page_id": self.page.id,
                "source_version_id": version.id,
            }
        )
        for arch in json.loads(from_source.arch_db_snapshot).values():
            self.assertNotIn("data-oe-id", arch)
        duplicate_view = duplicate._get_snapshot_view("snapshot")
        duplicate_root = etree.fromstring(duplicate_view.arch.encode())
        self.assertEqual(
            duplicate_root.xpath("//div[@id='wrap']")[0].get("data-oe-id"),
            str(duplicate_view.id),
        )
        version.action_activate(backup=False)
        published_archs = model._capture_view_arch(self.page_view)
        self.assertIn("Hola Branding", published_archs["es_ES"])
        for arch in published_archs.values():
            self.assertNotIn("data-oe-model", arch)
            self.assertNotIn("data-oe-id", arch)
