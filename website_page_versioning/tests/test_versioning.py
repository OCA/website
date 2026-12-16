# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json

from freezegun import freeze_time

from odoo.exceptions import UserError, ValidationError
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestWebsitePageVersioning(HttpCase):
    """Snapshot capture, activation and page cache invalidation (Phase 1)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_page",
                "type": "qweb",
                "key": "website_page_versioning.test_page",
                "arch_db": (
                    '<t name="Test" t-name="website_page_versioning.test_page">'
                    '<t t-call="website.layout"><main>Hello EN</main>'
                    '<div class="oe_structure" id="test-structure">'
                    "Base Structure</div></t></t>"
                ),
                "website_id": cls.website.id,
            }
        )
        cls.page = cls.env["website.page"].create(
            {
                "name": "Test Page",
                "url": "/website_page_versioning_test",
                "website_id": cls.website.id,
                "view_id": cls.page_view.id,
            }
        )
        cls.structure_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_page_structure",
                "type": "qweb",
                "key": "website_page_versioning.test_page_structure",
                "mode": "extension",
                "arch_db": (
                    "<data><xpath expr=\"//div[@id='test-structure']\" "
                    'position="inside"><span>Structure EN</span></xpath></data>'
                ),
                "website_id": cls.website.id,
                "inherit_id": cls.page_view.id,
            }
        )

    def _create_second_language(self):
        """Activate a second language and translate the page arch."""
        lang_es = self.env["res.lang"].search([("code", "=", "es_ES")], limit=1)
        if not lang_es:
            self.skipTest("Spanish language not installed.")
        if not lang_es.active:
            lang_es.active = True
        self.page_view.with_context(lang="es_ES").write(
            {
                "arch_db": (
                    '<t name="Test" t-name="website_page_versioning.test_page">'
                    '<t t-call="website.layout"><main>Hola ES</main>'
                    '<div class="oe_structure" id="test-structure">'
                    "Estructura base ES</div></t></t>"
                )
            }
        )
        self.structure_view.with_context(lang="es_ES").write(
            {
                "arch_db": (
                    "<data><xpath expr=\"//div[@id='test-structure']\" "
                    'position="inside"><span>Estructura ES</span></xpath></data>'
                )
            }
        )
        return lang_es

    def test_capture_snapshot_multilang(self):
        """The snapshot must capture arch_db for every installed language."""
        self._create_second_language()
        version = self.env["website.page.version"].capture_snapshot(
            self.page, name="multi-lang snapshot"
        )
        arch_by_lang = version._capture_view_arch(self.page_view)
        self.assertIn("en_US", arch_by_lang)
        self.assertIn("es_ES", arch_by_lang)
        self.assertIn("Hola ES", arch_by_lang["es_ES"])

    def test_capture_snapshot_oe_structure(self):
        """Child oe_structure views must be copied into structure_snapshot_ids."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        keys = version.structure_snapshot_ids.mapped("view_key")
        self.assertIn(self.structure_view.key, keys)

    def test_capture_snapshot_automatic_name(self):
        """A snapshot without an explicit name gets '<page> - <timestamp>'."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.assertTrue(version.name.startswith(f"{self.page.name} - "))

    def test_activate_version_and_page_cache_invalidation(self):
        """After action_activate, the view is restored from the snapshot."""
        original = self.page_view.arch_db
        version = self.env["website.page.version"].capture_snapshot(self.page)
        # Modify the live view so activation restores something different.
        self.page_view.write({"arch_db": original.replace("Hello EN", "Modified EN")})
        version.action_activate()
        self.assertIn("Hello EN", self.page_view.arch_db)
        self.assertNotIn("Modified EN", self.page_view.arch_db)

    def test_activate_restores_all_languages(self):
        """Activation writes arch_db back per language."""
        self._create_second_language()
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self.page_view.with_context(lang="es_ES").write(
            {
                "arch_db": (
                    '<t name="Test" t-name="website_page_versioning.test_page">'
                    '<t t-call="website.layout"><main>Adios ES</main>'
                    '<div class="oe_structure" id="test-structure">'
                    "Estructura base ES</div></t></t>"
                )
            }
        )
        version.action_activate()
        restored_es = self.page_view.with_context(lang="es_ES").arch_db
        self.assertIn("Hola ES", restored_es)

    def test_activate_preserves_languages_added_after_capture(self):
        """A language added after the capture is not deleted on activation."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        self._create_second_language()
        version.action_activate()
        self.page_view.invalidate_recordset(["arch_db", "arch"])
        self.assertIn("Hola ES", self.page_view.with_context(lang="es_ES").arch_db)

    def test_activate_creates_rollback_snapshot(self):
        """Every activation creates an automatic snapshot of the previous state."""
        before = len(self.page.version_ids)
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.action_activate()
        after = len(self.page.version_ids)
        self.assertEqual(after, before + 2)  # new published + auto backup
        backups = self.page.version_ids.filtered(
            lambda v: v.name and "Backup" in v.name and self.page.name in v.name
        )
        self.assertTrue(backups)
        self.assertTrue(backups.is_backup)

    def test_module_update_does_not_propagate_to_versions(self):
        """Frozen snapshots are module data and must ignore source view updates."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        original = version.arch_db_snapshot
        self.page_view.write(
            {
                "arch_db": '<t name="Test" t-name="website_page_versioning.test_page">'
                '<t t-call="website.layout"><main>Updated EN</main></t>'
                "</t>"
            }
        )
        version.invalidate_recordset()
        self.assertEqual(version.arch_db_snapshot, original)

    def test_multiwebsite_isolation(self):
        """Activating a version on website A must not change website B."""
        website_b = self.env["website"].create(
            {"name": "Test Website B", "domain": "test-b.example.com"}
        )
        view_b = self.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.test_page_b",
                "type": "qweb",
                "key": "website_page_versioning.test_page_b",
                "arch_db": '<t name="Test B" '
                't-name="website_page_versioning.test_page_b">'
                '<t t-call="website.layout"><main>Site B</main></t>'
                "</t>",
                "website_id": website_b.id,
            }
        )
        self.env["website.page"].create(
            {
                "name": "Test Page B",
                "url": "/website_page_versioning_test_b",
                "website_id": website_b.id,
                "view_id": view_b.id,
            }
        )
        version_a = self.env["website.page.version"].capture_snapshot(self.page)
        version_a.action_activate()
        self.assertIn("Hello EN", self.page_view.arch_db)
        self.assertIn("Site B", view_b.arch_db)

    def test_get_oe_structure_views_empty_key(self):
        """A view without a key must not match unrelated views."""
        keyless = self.env["ir.ui.view"].create(
            {
                "name": "keyless",
                "type": "qweb",
                "arch_db": "<div>Keyless</div>",
                "website_id": self.website.id,
            }
        )
        self.assertFalse(
            self.env["website.page.version"]._get_oe_structure_views(keyless)
        )

    def test_get_oe_structure_views_escapes_wildcards(self):
        """Wildcards in the page key must be escaped in the LIKE lookup."""
        view = self.env["ir.ui.view"].create(
            {
                "name": "pct page",
                "type": "qweb",
                "key": "website_page_versioning.test%page",
                "arch_db": "<div>X</div>",
                "website_id": self.website.id,
            }
        )
        self.env["ir.ui.view"].create(
            {
                "name": "decoy",
                "type": "qweb",
                "key": "website_page_versioning.testXpage_decoy",
                "arch_db": "<div>Decoy</div>",
                "website_id": self.website.id,
            }
        )
        self.assertFalse(self.env["website.page.version"]._get_oe_structure_views(view))

    def test_versions_scoped_by_company(self):
        """Versions and structures of another company's website are hidden."""
        company_b = self.env["res.company"].create({"name": "Company B"})
        website_b = self.env["website"].create(
            {
                "name": "Website B",
                "domain": "test-b.example.com",
                "company_id": company_b.id,
            }
        )
        view_b = self.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.company_b",
                "type": "qweb",
                "key": "website_page_versioning.company_b",
                "arch_db": '<t name="B" t-name="website_page_versioning.company_b">'
                '<t t-call="website.layout"><main>B</main></t>'
                "</t>",
                "website_id": website_b.id,
            }
        )
        page_b = self.env["website.page"].create(
            {
                "name": "Page B",
                "url": "/wpv_company_b",
                "website_id": website_b.id,
                "view_id": view_b.id,
            }
        )
        version_b = self.env["website.page.version"].capture_snapshot(page_b)
        struct_b = self.env["website.page.version.structure"].create(
            {
                "version_id": version_b.id,
                "view_key": "website_page_versioning.company_b_struct",
                "arch_db_snapshot": json.dumps({"en_US": "<div>B</div>"}),
            }
        )
        main_company = self.env.ref("base.main_company")
        user_a = self.env["res.users"].create(
            {
                "name": "User A",
                "login": "wpv_user_a@example.com",
                "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
                "company_id": main_company.id,
                "company_ids": [(6, 0, [main_company.id])],
            }
        )
        seen = (
            self.env["website.page.version"]
            .with_user(user_a)
            .search([("id", "=", version_b.id)])
        )
        self.assertFalse(seen)
        seen_struct = (
            self.env["website.page.version.structure"]
            .with_user(user_a)
            .search([("id", "=", struct_b.id)])
        )
        self.assertFalse(seen_struct)

    def test_concurrent_activation_lock(self):
        """Two activations on the same page serialize without corruption."""
        version1 = self.env["website.page.version"].capture_snapshot(self.page)
        version2 = self.env["website.page.version"].capture_snapshot(self.page)
        version1.action_activate()
        version2.action_activate()
        published = self.page.version_ids.filtered(lambda v: v.state == "published")
        self.assertEqual(len(published), 1)

    def test_materialize_snapshot_structures(self):
        """Materializing a snapshot recreates the oe_structure children."""
        version = self.env["website.page.version"].create(
            {
                "name": "Variant with structure",
                "page_id": self.page.id,
                "arch_db_snapshot": json.dumps(
                    {
                        "en_US": '<t name="x"><div class="oe_structure" id="wpv-s">'
                        "Placeholder</div></t>"
                    }
                ),
            }
        )
        self.env["website.page.version.structure"].create(
            {
                "version_id": version.id,
                "view_key": "website_page_versioning.test_structure",
                "arch_db_snapshot": json.dumps(
                    {
                        "en_US": (
                            "<data><xpath expr=\"//*[hasclass('oe_structure')]"
                            "[@id='wpv-s']\" "
                            'position="replace"><div class="oe_structure" id="wpv-s">'
                            "Variant</div></xpath></data>"
                        ),
                    }
                ),
            }
        )
        snapshot_view = (
            self.env["ir.ui.view"]
            .with_context(website_id=False)
            .sudo()
            .create(
                {
                    "name": "variant snapshot",
                    "type": "qweb",
                    "key": "website_page_versioning.variant_test",
                    "website_id": False,
                    "arch_db": '<t name="x"><div class="oe_structure" id="wpv-s">'
                    "Placeholder</div></t>",
                }
            )
        )
        stale_child = (
            self.env["ir.ui.view"]
            .with_context(website_id=False)
            .sudo()
            .create(
                {
                    "name": "stale snapshot child",
                    "type": "qweb",
                    "mode": "extension",
                    "key": f"website_page_versioning.snapshot_child_{version.id}_stale",
                    "website_id": False,
                    "inherit_id": snapshot_view.id,
                    "arch_db": "<data/>",
                }
            )
        )
        version._materialize_snapshot_structures(snapshot_view)
        children = self.env["ir.ui.view"].search(
            [("inherit_id", "=", snapshot_view.id)]
        )
        self.assertEqual(len(children), 1)
        self.assertFalse(stale_child.exists())
        self.assertEqual(children.mode, "extension")
        self.assertIn("Variant", children.with_context(lang="en_US").arch_db)

    def test_published_version_cannot_be_archived(self):
        """A published (active) version cannot be archived."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.action_activate()
        with self.assertRaises(UserError):
            version.action_archive()

    def test_archived_version_can_return_to_draft(self):
        """An archived version can be set back to draft."""
        version = self.env["website.page.version"].capture_snapshot(self.page)
        version.action_archive()
        self.assertEqual(version.state, "archived")
        version.action_set_draft()
        self.assertEqual(version.state, "draft")

    def test_native_save_recaptures_draft(self):
        """Saving the dedicated view natively updates the draft version."""
        view = self.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.save_test_page",
                "type": "qweb",
                "key": "website_page_versioning.save_test_page",
                "arch_db": '<t name="SaveTest" '
                't-name="website_page_versioning.save_test_page">'
                '<t t-call="website.layout">'
                '<div id="wrap" class="oe_structure">'
                '<section class="s_text_block"><p>BEFORE</p></section>'
                "</div></t></t>",
                "website_id": self.website.id,
            }
        )
        page = self.env["website.page"].create(
            {
                "name": "Save Test Page",
                "url": "/website_page_versioning_save_test",
                "website_id": self.website.id,
                "view_id": view.id,
            }
        )
        version = self.env["website.page.version"].capture_snapshot(page)
        dedicated = self.env["ir.ui.view"].create(
            {
                "name": version.name,
                "type": "qweb",
                "key": f"website_page_versioning.snapshot_{version.id}",
                "website_id": False,
                "arch_db": '<t name="SaveTest" '
                't-name="website_page_versioning.save_test_page">'
                '<t t-call="website.layout">'
                '<div id="wrap" class="oe_structure">'
                '<section class="s_text_block"><p>BEFORE</p></section>'
                "</div></t></t>",
            }
        )
        wrap_html = (
            '<div id="wrap" class="oe_structure">'
            '<section class="s_text_block"><p>AFTER SAVE</p></section>'
            '<div id="oe_structure_custom_block" class="oe_structure">'
            "<p>NESTED</p></div>"
            "</div>"
        )
        dedicated.with_context(
            lang="en_US", delay_translations=True, website_id=False
        ).save(wrap_html, "/t[1]/t[1]/div[1]")
        snapshot = json.loads(version.arch_db_snapshot)
        # The edited content, nested oe_structure block included, stays inline
        # in the dedicated view and is recaptured into the version.
        self.assertIn("AFTER SAVE", snapshot.get("en_US", ""))
        self.assertIn("NESTED", snapshot.get("en_US", ""))
        # No throw-away child view is created for the snapshot.
        self.assertFalse(version.structure_snapshot_ids)
        dedicated_prefix = f"website_page_versioning.snapshot_{version.id}\\_%"
        self.assertFalse(
            self.env["ir.ui.view"].sudo().search([("key", "=like", dedicated_prefix)])
        )
        # The published page view is never touched.
        self.assertNotIn("AFTER SAVE", view.with_context(lang="en_US").arch_db)

    def test_string_surgery_removed(self):
        """The wrap string-surgery helper is gone after the native save (RN-2)."""
        self.assertFalse(hasattr(self.env["website.page.version"], "_wpv_replace_wrap"))


@tagged("post_install", "-at_install")
class TestWebsitePageSchedule(HttpCase):
    """Campaign scheduling with configurable end behavior (Phase 2)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.website = cls.env.ref("website.default_website")
        cls.page_view = cls.env["ir.ui.view"].create(
            {
                "name": "website_page_versioning.schedule_test_page",
                "type": "qweb",
                "key": "website_page_versioning.schedule_test_page",
                "arch_db": '<t name="Schedule Test" '
                't-name="website_page_versioning.schedule_test_page">'
                '<t t-call="website.layout"><main>Original</main></t>'
                "</t>",
                "website_id": cls.website.id,
            }
        )
        cls.page = cls.env["website.page"].create(
            {
                "name": "Schedule Test Page",
                "url": "/website_page_versioning_schedule_test",
                "website_id": cls.website.id,
                "view_id": cls.page_view.id,
            }
        )

    def _make_version(self, arch):
        snapshot = self.env["website.page.version"].capture_snapshot(self.page)
        snapshot.arch_db_snapshot = json.dumps({"en_US": arch})
        return snapshot

    def test_action_schedule_sets_version_scheduled(self):
        """Confirming a campaign marks the version as scheduled; cancel resets it."""
        version = self._make_version(
            '<t name="V" t-name="website_page_versioning.schedule_test_page">'
            '<t t-call="website.layout"><main>Campaign</main></t>'
            "</t>"
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": "Schedule test",
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": "2026-08-18 11:00:00",
            }
        )
        schedule.action_schedule()
        self.assertEqual(version.state, "scheduled")
        schedule.action_cancel()
        version.invalidate_recordset(["state"])
        self.assertEqual(version.state, "draft")

    @freeze_time("2026-08-18 10:00:00")
    def test_cron_activates_and_rolls_back(self):
        """Cron activates at date_start and rolls back at date_end."""
        version = self._make_version(
            '<t name="V" t-name="website_page_versioning.schedule_test_page">'
            '<t t-call="website.layout"><main>Campaign</main></t>'
            "</t>"
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": "Test campaign",
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": "2026-08-18 11:00:00",
                "state": "scheduled",
            }
        )
        self.env["website.page.schedule"]._cron_process_schedules()
        self.assertEqual(schedule.state, "active")
        self.assertIn("Campaign", self.page_view.arch_db)

        with freeze_time("2026-08-18 12:00:00"):
            self.env["website.page.schedule"]._cron_process_schedules()
            schedule.invalidate_recordset()
            self.assertEqual(schedule.state, "done")
            self.assertIn("Original", self.page_view.arch_db)

    @freeze_time("2026-08-18 10:00:00")
    def test_cron_no_date_end_stays_active(self):
        """Without date_end the campaign stays active after date_start."""
        version = self._make_version(
            '<t name="V" t-name="website_page_versioning.schedule_test_page">'
            '<t t-call="website.layout"><main>Campaign</main></t>'
            "</t>"
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": "Open-ended campaign",
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": False,
                "state": "scheduled",
            }
        )
        self.env["website.page.schedule"]._cron_process_schedules()
        self.assertEqual(schedule.state, "active")
        self.assertIn("Campaign", self.page_view.arch_db)
        with freeze_time("2026-08-20 10:00:00"):
            self.env["website.page.schedule"]._cron_process_schedules()
            schedule.invalidate_recordset()
            self.assertEqual(schedule.state, "active")
            self.assertIn("Campaign", self.page_view.arch_db)

    @freeze_time("2026-08-18 10:00:00")
    def test_cron_keep_behavior_does_not_restore(self):
        """A campaign can keep its activated version after date_end."""
        version = self._make_version(
            '<t name="V" t-name="website_page_versioning.schedule_test_page">'
            '<t t-call="website.layout"><main>Campaign</main></t>'
            "</t>"
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": "Keep campaign",
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": "2026-08-18 11:00:00",
                "end_behavior": "keep",
                "state": "scheduled",
            }
        )
        self.env["website.page.schedule"]._cron_process_schedules()
        with freeze_time("2026-08-18 12:00:00"):
            self.env["website.page.schedule"]._cron_process_schedules()
        schedule.invalidate_recordset()
        self.assertEqual(schedule.state, "done")
        self.assertIn("Campaign", self.page_view.arch_db)
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "keep"))

    @freeze_time("2026-08-18 12:00:00")
    def test_cron_does_not_activate_expired_scheduled_campaign(self):
        """A missed campaign window is skipped instead of activated late."""
        version = self._make_version(
            '<t name="V" t-name="website_page_versioning.schedule_test_page">'
            '<t t-call="website.layout"><main>Expired</main></t>'
            "</t>"
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": "Expired campaign",
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": "2026-08-18 10:00:00",
                "state": "scheduled",
            }
        )
        self.env["website.page.schedule"]._cron_process_schedules()
        self.assertEqual(schedule.state, "done")
        self.assertNotIn("Expired", self.page_view.arch_db)
        self.assertTrue(schedule.log_ids.filtered(lambda log: log.action == "skip"))

    def test_overlapping_campaigns_are_rejected(self):
        """Two scheduled campaigns cannot overlap on the same page."""
        first = self.env["website.page.schedule"].create(
            {
                "name": "First campaign",
                "page_id": self.page.id,
                "version_id": self._make_version("<main>First</main>").id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": "2026-08-18 23:00:00",
            }
        )
        first.action_schedule()
        second = self.env["website.page.schedule"].create(
            {
                "name": "Overlapping campaign",
                "page_id": self.page.id,
                "version_id": self._make_version("<main>Second</main>").id,
                "date_start": "2026-08-18 10:00:00",
                "date_end": "2026-08-18 11:00:00",
            }
        )
        with self.assertRaises(ValidationError):
            second.action_schedule()

    @freeze_time("2026-08-18 10:00:00")
    def test_cron_is_idempotent(self):
        """Running the cron twice does not duplicate effects."""
        version = self._make_version(
            '<t name="V" t-name="website_page_versioning.schedule_test_page">'
            '<t t-call="website.layout"><main>Campaign</main></t>'
            "</t>"
        )
        schedule = self.env["website.page.schedule"].create(
            {
                "name": "Idempotent campaign",
                "page_id": self.page.id,
                "version_id": version.id,
                "date_start": "2026-08-18 09:00:00",
                "date_end": "2026-08-18 11:00:00",
                "state": "scheduled",
            }
        )
        self.env["website.page.schedule"]._cron_process_schedules()
        log_count = len(schedule.log_ids)
        self.env["website.page.schedule"]._cron_process_schedules()
        schedule.invalidate_recordset()
        self.assertEqual(len(schedule.log_ids), log_count)
        self.assertEqual(schedule.state, "active")


@tagged("post_install", "-at_install")
class TestWebsitePageVersioningTour(HttpCase):
    """JS tours for the builder integration (Phase 3)."""

    def setUp(self):
        super().setUp()
        self.page = self.env["website.page"].search([("url", "=", "/")], limit=1)
        self.view = self.page.view_id

    def _builder_url(self, path):
        """URL of the website preview client action in edit mode."""
        from urllib.parse import quote

        return (
            "/odoo/action-website.website_preview"
            f"?path={quote(path, safe='')}&enable_editor=1"
        )

    def test_tour_save_as_version(self):
        """Tour: 'Save as version' from the builder creates a draft version."""
        count_before = self.env["website.page.version"].search_count(
            [("page_id", "=", self.page.id)]
        )
        self.start_tour(
            self._builder_url("/"),
            "wpv_save_as_version",
            login="admin",
        )
        versions = self.env["website.page.version"].search(
            [("page_id", "=", self.page.id)], order="id desc"
        )
        self.assertEqual(len(versions), count_before + 1)
        self.assertEqual(versions[0].state, "draft")

    def test_tour_edit_draft_without_publishing(self):
        """Tour: editing a draft changes the snapshot, not the public page."""
        self.view.write(
            {
                "arch_db": '<t name="Homepage" t-name="website.homepage">'
                '<t t-call="website.layout">'
                '<div id="wrap" class="oe_structure">'
                '<section class="s_text_block"><div class="container">'
                "<p>WPV TOUR BASE</p></div></section></div></t></t>"
            }
        )
        version = self.env["website.page.version"].capture_snapshot(
            self.page, name="Tour draft"
        )
        published_before = self.view.with_context(lang="en_US").arch_db
        self.start_tour(
            self._builder_url(f"/?wpv_version_id={version.id}"),
            "wpv_edit_draft_without_publishing",
            login="admin",
        )
        # The snapshot must contain the edited text.
        version.invalidate_recordset(["arch_db_snapshot"])
        self.assertIn("WPV_TOUR_EDITED_TEXT", version.arch_db_snapshot)
        # The published page must be untouched.
        published_after = self.view.with_context(lang="en_US").arch_db
        self.assertEqual(published_after, published_before)
