# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib
import json
import re
import urllib.parse

from lxml import etree
from psycopg2 import IntegrityError

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class WebsitePageVersion(models.Model):
    """Frozen snapshot of a website.page content.

    Stores the translatable ``arch_db`` of the page view and its
    ``oe_structure`` children as data, so versions are immune to module
    updates and never pollute the view catalog.
    """

    _name = "website.page.version"
    _inherit = "mail.thread"
    _description = "Website Page Version"
    _order = "capture_date desc, id desc"

    name = fields.Char(required=True)
    page_id = fields.Many2one(
        comodel_name="website.page",
        required=True,
        ondelete="cascade",
        index=True,
    )
    website_id = fields.Many2one(
        comodel_name="website",
        compute="_compute_website_id",
        store=True,
        index=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        compute="_compute_company_id",
        store=True,
        index=True,
        readonly=True,
    )
    target_type = fields.Selection(
        selection=[("page", "Website page")],
        string="Target",
        required=True,
        default="page",
        index=True,
        ondelete={"page": "set default"},
    )
    view_id = fields.Many2one(
        comodel_name="ir.ui.view",
        readonly=True,
        help="Specific view serving the page at capture time (traceability).",
    )
    arch_db_snapshot = fields.Text(
        required=False,
        help="Serialized JSON dict {lang_code: xml_arch} with the full "
        "translatable arch_db content. Editable while in draft state "
        "to support the builder draft editing mode. When a version is "
        "created with an empty snapshot, the current page content is "
        "captured automatically.",
    )
    structure_snapshot_ids = fields.One2many(
        comodel_name="website.page.version.structure",
        inverse_name="version_id",
        string="oe_structure Snapshots",
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("scheduled", "Scheduled"),
            ("published", "Published"),
            ("archived", "Archived"),
        ],
        default="draft",
        required=True,
        index=True,
    )
    snapshot_hash = fields.Char(
        compute="_compute_snapshot_hash",
        store=True,
        help="sha1 of the normalized snapshot, for integrity and duplicate detection.",
    )
    author_id = fields.Many2one(
        comodel_name="res.users",
        default=lambda self: self.env.user,
        required=True,
        readonly=True,
    )
    capture_date = fields.Datetime(
        default=fields.Datetime.now,
        required=True,
        readonly=True,
    )
    note = fields.Text()
    published_override_url = fields.Char(
        string="Published URL (comparison)",
        help="Optional URL used as the published side of the comparison. "
        "Set it to compare a version against a page served outside the "
        "website.page catalog.",
    )
    source_version_id = fields.Many2one(
        comodel_name="website.page.version",
        string="Copy from",
        domain="[('page_id', '=', page_id)]",
        help="Select an existing version to copy its snapshot into the new "
        "version. Only available while creating the record.",
        copy=False,
    )
    is_backup = fields.Boolean(
        readonly=True,
        copy=False,
        help="Automatic rollback snapshot captured before activating a "
        "version or a campaign. Kept for traceability, not meant to be "
        "activated by hand.",
    )

    @api.depends("page_id.website_id")
    def _compute_website_id(self):
        for version in self:
            version.website_id = version.page_id.website_id

    @api.depends("website_id.company_id")
    def _compute_company_id(self):
        for version in self:
            version.company_id = version.website_id.company_id

    def _snapshot_hash_payload(self):
        """Return the data hashed to detect duplicate snapshots."""
        self.ensure_one()
        return {
            "arch": self.arch_db_snapshot or "",
            "structures": [
                (snapshot.view_key, snapshot.arch_db_snapshot)
                for snapshot in self.structure_snapshot_ids.sorted("view_key")
            ],
        }

    @api.depends(
        "arch_db_snapshot",
        "structure_snapshot_ids.arch_db_snapshot",
        "structure_snapshot_ids.view_key",
    )
    def _compute_snapshot_hash(self):
        for version in self:
            normalized = json.dumps(version._snapshot_hash_payload(), sort_keys=True)
            version.snapshot_hash = hashlib.sha1(normalized.encode()).hexdigest()

    @api.model
    def _parse_arch_by_lang(self, value):
        """Parse and validate a ``{lang: xml}`` snapshot payload.

        The snapshot must be a JSON object mapping language codes to XML
        strings. A malformed shape would otherwise fail later, when the
        version is rendered or activated, so it is rejected at write time.
        """
        if not value:
            return {}
        try:
            payload = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                self.env._("Snapshot content must be valid JSON: %s", exc)
            ) from exc
        if not isinstance(payload, dict):
            raise ValidationError(
                self.env._("Snapshot content must be a JSON object keyed by language.")
            )
        for lang, arch in payload.items():
            if not isinstance(lang, str) or not isinstance(arch, str):
                raise ValidationError(
                    self.env._(
                        "Snapshot content must map language codes to XML strings."
                    )
                )
            if arch.strip():
                try:
                    etree.fromstring(arch.encode("utf-8"))
                except etree.XMLSyntaxError as exc:
                    raise ValidationError(
                        self.env._("Snapshot content is not valid XML: %s", exc)
                    ) from exc
        return payload

    @api.constrains("arch_db_snapshot")
    def _check_arch_db_snapshot_json(self):
        for version in self.filtered("arch_db_snapshot"):
            version._parse_arch_by_lang(version.arch_db_snapshot)

    @api.constrains("state", "target_type", "page_id")
    def _check_single_published(self):
        """Only one page version can be published at a time."""
        for version in self.filtered(
            lambda item: (
                item.state == "published"
                and item.target_type == "page"
                and item.page_id
            )
        ):
            if self.search_count(
                [
                    ("page_id", "=", version.page_id.id),
                    ("target_type", "=", "page"),
                    ("state", "=", "published"),
                    ("id", "!=", version.id),
                ]
            ):
                raise ValidationError(
                    self.env._(
                        "Only one version of this page can be published at a "
                        "time. Activate another version instead of having two "
                        "published versions."
                    )
                )

    @api.constrains("target_type", "page_id")
    def _check_target(self):
        for version in self:
            if version.target_type == "page" and not version.page_id:
                raise ValidationError(
                    self.env._("A page version must reference a website page.")
                )

    @api.model_create_multi
    def create(self, vals_list):
        """Copy the source snapshot or capture the current page content."""
        for vals in vals_list:
            page_id = vals.get("page_id")
            if (
                not vals.get("arch_db_snapshot")
                and not vals.get("source_version_id")
                and page_id
            ):
                page = self.env["website.page"].browse(page_id)
                if page.exists():
                    vals.update(self._snapshot_payload(page))
        records = super().create(vals_list)
        for vals, version in zip(vals_list, records, strict=False):
            source_id = vals.get("source_version_id")
            if source_id:
                source = self.browse(source_id)
                version.write(
                    {
                        "arch_db_snapshot": source.arch_db_snapshot,
                        "structure_snapshot_ids": [
                            fields.Command.clear(),
                        ]
                        + [
                            fields.Command.create(
                                {
                                    "view_key": s.view_key,
                                    "arch_db_snapshot": s.arch_db_snapshot,
                                }
                            )
                            for s in source.structure_snapshot_ids
                        ],
                        "source_version_id": False,
                    }
                )
        for version in records.filtered(lambda record: record.page_id):
            version._prepare_snapshot_view()
        return records

    def _capture_view_arch(self, view):
        """Return the full translatable arch_db of ``view`` as {lang: xml}.

        The ORM resolves ``arch_db`` to a single language string (verified
        in Odoo 19: neither the field without a lang context nor ``read``
        return the JSONB dict), so the complete dictionary is read with one
        raw SQL query, mirroring ``_wpv_write_archs``.
        """
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", (view.id,))
        row = self.env.cr.fetchone()
        if not row or not row[0]:
            return {}
        return {str(k): (v or "") for k, v in row[0].items()}

    def _get_oe_structure_views(self, view):
        """Return child oe_structure views of ``view``.

        The lookup matches keys ``<view.key>_<...>`` with a LIKE whose
        wildcards are escaped, so a key containing ``%``/``_`` does not match
        unrelated views and an empty key does not degenerate into a pattern
        matching everything.
        """
        key = view.key or ""
        if not key:
            return self.env["ir.ui.view"].browse()
        escaped = key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        domain = [("key", "=like", escaped + "\\_%")]
        if view.website_id:
            domain.append(("website_id", "in", (view.website_id.id, False)))
        return self.env["ir.ui.view"].search(domain)

    @api.model
    def _default_name_timestamp(self):
        """Return the local timestamp used to build automatic names."""
        return fields.Datetime.context_timestamp(self, fields.Datetime.now()).strftime(
            "%Y-%m-%d %H:%M"
        )

    @api.model
    def _make_default_name(self, page):
        """Return the automatic name of a new version of ``page``."""
        page.ensure_one()
        return f"{page.name} - {self._default_name_timestamp()}"

    @api.model
    def _make_backup_name(self, page):
        """Return the automatic name of a rollback snapshot of ``page``."""
        page.ensure_one()
        return self.env._(
            "%(name)s - Backup %(date)s",
            name=page.name,
            date=self._default_name_timestamp(),
        )

    @api.model
    def _snapshot_payload(self, page):
        """Return the frozen snapshot payload for ``page`` without creating it.

        The dict (``view_id``, ``arch_db_snapshot`` and the
        ``structure_snapshot_ids`` commands) can be passed straight to
        ``create``, avoiding a temporary version row on automatic captures.
        """
        page.ensure_one()
        view = page.view_id
        structures = []
        for structure_view in self._get_oe_structure_views(view):
            structures.append(
                fields.Command.create(
                    {
                        "view_key": structure_view.key,
                        "arch_db_snapshot": json.dumps(
                            self._capture_view_arch(structure_view)
                        ),
                    }
                )
            )
        return {
            "view_id": view.id,
            "arch_db_snapshot": json.dumps(
                {
                    lang: self._strip_snapshot_branding(arch)
                    for lang, arch in self._capture_view_arch(view).items()
                }
            ),
            "structure_snapshot_ids": structures,
        }

    @api.model
    def capture_snapshot(self, page, name=None, note=None, is_backup=False):
        """Create a frozen version from the current state of ``page``.

        :param page: website.page record
        :param bool is_backup: mark the version as an automatic rollback
            snapshot (captured before activating another version).
        :returns: the created website.page.version
        """
        page.ensure_one()
        return self.create(
            {
                "name": name or self._make_default_name(page),
                "page_id": page.id,
                "note": note,
                "is_backup": is_backup,
                **self._snapshot_payload(page),
            }
        )

    @api.model
    def capture_from_views(self, view_ids, name=None, note=None):
        """Capture the page served by one of ``view_ids`` as a new draft.

        The builder exposes several view ids in the editable DOM (page view,
        snippets, layout); the page is resolved by matching its view_id
        against the list, including website-specific COW parents.
        """
        view_ids = [int(v) for v in (view_ids or []) if v]
        if not view_ids:
            raise UserError(self.env._("No views provided."))
        views = self.env["ir.ui.view"].browse(view_ids).exists()
        if not views:
            raise UserError(self.env._("Views not found."))
        page = self.env["website.page"].search([("view_id", "in", views.ids)], limit=1)
        if not page:
            parent_ids = [v.inherit_id.id for v in views if v.inherit_id]
            if parent_ids:
                page = self.env["website.page"].search(
                    [("view_id", "in", parent_ids)], limit=1
                )
        if not page:
            raise UserError(self.env._("No page found for the given views."))
        return self.capture_snapshot(page, name=name, note=note)

    def _get_dedicated_view(self, key, preferred=None):
        """Return the dedicated view with ``key``, preferring the COW copy.

        The builder may have written a website-specific COW copy of the
        dedicated view; that copy holds the latest content and must win over
        the generic one. ``preferred`` is the view that actually received the
        save and takes precedence when its key matches.
        """
        self.ensure_one()
        if preferred and (preferred.key or "") == key:
            return preferred
        website = self.website_id
        website_ids = (False, website.id) if website else (False,)
        views = (
            self.env["ir.ui.view"]
            .with_context(active_test=False)
            .sudo()
            .search([("key", "=", key), ("website_id", "in", website_ids)])
        )
        return views.filtered("website_id")[:1] or views[:1]

    def _update_from_dedicated_views(self, saved_view):
        """Recapture a draft from its dedicated snapshot views after a save.

        The builder saves the draft natively (``ir.ui.view.save``) on the
        dedicated ``snapshot_<id>`` view or on one of its ``oe_structure``
        children, possibly through a website-specific COW copy. This method
        recaptures the main arch and every oe_structure snapshot from those
        views, in place, so the version stays the source of truth and the
        snapshot record ids remain stable.
        """
        self.ensure_one()
        if self.state != "draft":
            return False
        prefix = f"website_page_versioning.snapshot_{self.id}"
        child_prefix = f"website_page_versioning.snapshot_child_{self.id}_"
        key = saved_view.key or ""
        if not (key == prefix or key.startswith((prefix + "_", child_prefix))):
            return False
        main_view = self._get_dedicated_view(prefix, preferred=saved_view)
        if not main_view:
            return False
        live_arch_by_lang = self._capture_view_arch(self.page_id.view_id)
        main_arch_by_lang = self._capture_view_arch(main_view)
        for lang, arch in main_arch_by_lang.items():
            arch = self._strip_snapshot_branding(arch)
            live_arch = live_arch_by_lang.get(lang) or live_arch_by_lang.get("en_US")
            template_name = self._get_template_name(live_arch or "")
            if template_name:
                arch = self._replace_template_name(arch, template_name)
            main_arch_by_lang[lang] = arch
        for snapshot in self.structure_snapshot_ids:
            child_view = self._get_dedicated_view(
                f"{child_prefix}{snapshot.id}", preferred=saved_view
            )
            if child_view:
                snapshot.arch_db_snapshot = json.dumps(
                    self._capture_view_arch(child_view)
                )
        self.arch_db_snapshot = json.dumps(main_arch_by_lang)
        # The builder saves into the website-specific COW copy, while the
        # preview renders the generic snapshot view. Refresh that view so the
        # saved content is visible as soon as the editor reloads.
        self._prepare_snapshot_view()
        self._invalidate_page_cache()
        return True

    @staticmethod
    def _get_template_name(arch):
        match = re.search(r"\bt-name\s*=\s*['\"]([^'\"]+)['\"]", arch or "")
        return match.group(1) if match else False

    @staticmethod
    def _replace_template_name(arch, template_name):
        return re.sub(
            r"(\bt-name\s*=\s*['\"])[^'\"]+(['\"])",
            lambda match: f"{match.group(1)}{template_name}{match.group(2)}",
            arch or "",
            count=1,
        )

    @staticmethod
    def _brand_snapshot_arch(arch, view):
        """Make the snapshot's #wrap the editable root for the builder."""
        if not arch:
            return arch
        root = etree.fromstring(arch.encode("utf-8"))
        wraps = root.xpath("descendant-or-self::div[@id='wrap']")
        if not wraps:
            return arch
        wrap = wraps[0]
        classes = wrap.get("class", "").split()
        if "o_editable" not in classes:
            classes.insert(0, "o_editable")
        wrap.set("class", " ".join(classes))
        wrap.set("data-oe-model", "ir.ui.view")
        wrap.set("data-oe-id", str(view.id))
        wrap.set("data-oe-field", "arch")
        wrap.set("data-oe-xpath", root.getroottree().getpath(wrap))
        return etree.tostring(root, encoding="unicode")

    @staticmethod
    def _strip_snapshot_branding(arch):
        """Remove the dedicated view's editor metadata from a page snapshot."""
        if not arch or "data-oe-model" not in arch:
            return arch
        root = etree.fromstring(arch.encode("utf-8"))
        wraps = root.xpath("descendant-or-self::div[@id='wrap']")
        if not wraps:
            return arch
        wrap = wraps[0]
        if (
            wrap.get("data-oe-model") != "ir.ui.view"
            or wrap.get("data-oe-field") != "arch"
        ):
            return arch
        for attr in ("data-oe-model", "data-oe-id", "data-oe-field", "data-oe-xpath"):
            wrap.attrib.pop(attr, None)
        classes = [cls for cls in wrap.get("class", "").split() if cls != "o_editable"]
        if classes:
            wrap.set("class", " ".join(classes))
        else:
            wrap.attrib.pop("class", None)
        return etree.tostring(root, encoding="unicode")

    def _prepare_snapshot_view(self, key_prefix="snapshot"):
        """Prepare the dedicated view used to render a page snapshot."""
        self.ensure_one()
        if not self.page_id:
            return self.env["ir.ui.view"].browse()
        try:
            arch_by_lang = json.loads(self.arch_db_snapshot or "{}")
        except (TypeError, ValueError):
            return self.env["ir.ui.view"].browse()
        if not arch_by_lang:
            return self.env["ir.ui.view"].browse()
        clean_archs = {
            lang: self._strip_snapshot_branding(arch)
            for lang, arch in arch_by_lang.items()
        }
        if clean_archs != arch_by_lang:
            self.arch_db_snapshot = json.dumps(clean_archs)
        arch_by_lang = clean_archs

        snapshot_key = f"website_page_versioning.{key_prefix}_{self.id}"
        snapshot_view = self._get_snapshot_view(key_prefix)
        snapshot_ctx = self.env["ir.ui.view"].with_context(website_id=False)
        if not snapshot_view:
            try:
                with self.env.cr.savepoint():
                    snapshot_view = snapshot_ctx.sudo().create(
                        {
                            "name": self.name,
                            "type": "qweb",
                            "key": snapshot_key,
                            "website_id": False,
                        }
                    )
            except IntegrityError:
                snapshot_view = snapshot_ctx.sudo().search(
                    [("key", "=", snapshot_key), ("website_id", "=", False)],
                    limit=1,
                )
                if not snapshot_view:
                    raise
        render_arch_by_lang = {
            lang: self._brand_snapshot_arch(
                self._replace_template_name(arch, snapshot_key),
                snapshot_view,
            )
            for lang, arch in arch_by_lang.items()
        }
        self.page_id._wpv_write_archs(snapshot_view, render_arch_by_lang)
        self._materialize_snapshot_structures(snapshot_view)
        return snapshot_view

    def _get_snapshot_view(self, key_prefix="snapshot"):
        """Find the dedicated snapshot view without changing the database."""
        self.ensure_one()
        snapshot_key = f"website_page_versioning.{key_prefix}_{self.id}"
        return (
            self.env["ir.ui.view"]
            .with_context(website_id=False)
            .sudo()
            .search(
                [("key", "=", snapshot_key), ("website_id", "=", False)],
                limit=1,
            )
        )

    def copy(self, default=None):
        """Duplicate a version as a new draft with its own snapshots."""
        self.ensure_one()
        default = dict(default or {})
        default.setdefault("name", self.env._("%s (copy)", self.name))
        default.setdefault("state", "draft")
        default.setdefault("author_id", self.env.user.id)
        default.setdefault("capture_date", fields.Datetime.now())
        new = super().copy(default)
        # Recreate structure snapshots to avoid shared state.
        if self.structure_snapshot_ids:
            new.write(
                {
                    "structure_snapshot_ids": [
                        fields.Command.create(
                            {
                                "view_key": s.view_key,
                                "arch_db_snapshot": s.arch_db_snapshot,
                            }
                        )
                        for s in self.structure_snapshot_ids
                    ],
                }
            )
        new._prepare_snapshot_view()
        return new

    @api.ondelete(at_uninstall=False)
    def _unlink_snapshot_views(self):
        for version in self:
            self._unlink_version_snapshot_views(version)

    def _unlink_version_snapshot_views(self, version):
        views = self._snapshot_views(version)
        depths = {}
        for view in views:
            depth = 0
            parent = view.inherit_id
            while parent and parent in views:
                depth += 1
                parent = parent.inherit_id
            depths[view.id] = depth
        views.sorted(key=lambda view: depths.get(view.id, 0), reverse=True).unlink()

    def _snapshot_views(self, version):
        """Return the dedicated snapshot views of ``version`` (main + children)."""
        view_env = self.env["ir.ui.view"].sudo()
        prefix = f"website_page_versioning.snapshot_{version.id}"
        child_prefix = f"website_page_versioning.snapshot_child_{version.id}_"
        escaped_prefix = prefix.replace("\\", "\\\\").replace("_", "\\_")
        escaped_child_prefix = child_prefix.replace("\\", "\\\\").replace("_", "\\_")
        views = view_env.search([("key", "=like", escaped_prefix + "%")])
        views |= view_env.search([("key", "=like", escaped_child_prefix + "%")])
        return views.filtered(
            lambda view: (
                (view.key or "") == prefix
                or (view.key or "").startswith(prefix + "_")
                or (view.key or "").startswith(child_prefix)
            )
        )

    def action_edit_draft(self):
        """Open the website builder on the page with the draft version loaded.

        The builder URL carries ?wpv_version_id=<id> so the page response
        renders the snapshot instead of the published view, and the plugin
        redirects the save into the snapshot.
        """
        self.ensure_one()
        if not self.page_id:
            raise UserError(self.env._("The version is not linked to a page."))
        self._check_not_archived()
        self._prepare_snapshot_view()
        path = f"{self.page_id.url}?wpv_version_id={self.id}"
        query = urllib.parse.quote(path, safe="")
        url = f"/odoo/action-website.website_preview?path={query}&enable_editor=1"
        return {
            "type": "ir.actions.act_url",
            "url": url,
            "target": "self",
        }

    def _check_not_archived(self):
        if any(version.state == "archived" for version in self):
            raise UserError(
                self.env._(
                    "Archived versions cannot be edited. Set the version to "
                    "draft or duplicate it first."
                )
            )

    def action_compare(self):
        """Open the compare view (draft vs published) for this version."""
        self.ensure_one()
        if self.page_id:
            self._prepare_snapshot_view()
        url = f"/wpv/compare/{self.id}"
        if self.env.user.has_group("base.group_no_one"):
            url += "?dev=1"
        return {
            "type": "ir.actions.act_url",
            "url": url,
            "target": "self",
        }

    def get_compare_archs(self, lang=None):
        """Return the published and draft arch for the requested language.

        :returns: dict {'published': str, 'draft': str}
        """
        self.ensure_one()
        lang = lang or self.env.context.get("lang") or "en_US"
        snapshot = json.loads(self.arch_db_snapshot or "{}")
        draft_arch = (
            snapshot.get(lang)
            or snapshot.get("en_US")
            or (next(iter(snapshot.values())) if snapshot else "")
        )
        published_arch = self.page_id.view_id.with_context(lang=lang).arch_db or ""
        return {"published": published_arch, "draft": draft_arch}

    def _wpv_compare_object(self):
        """Return the record shown by the comparison view."""
        self.ensure_one()
        return self.page_id

    def _wpv_compare_target_url(self):
        """Return the public URL of the version target."""
        self.ensure_one()
        return self.page_id.url

    def _wpv_compare_published_url(self):
        """Return the URL used as the published side of the comparison."""
        self.ensure_one()
        return self.published_override_url or self._wpv_compare_target_url()

    def _wpv_compare_company(self):
        """Return the company that scopes the comparison access."""
        self.ensure_one()
        return self.website_id.company_id

    def _get_diff_with_published(self, lang=None):
        """Unified diff between the published page and this version."""
        import difflib

        archs = self.get_compare_archs(lang)
        return "\n".join(
            difflib.unified_diff(
                archs["published"].splitlines(),
                archs["draft"].splitlines(),
                fromfile="published",
                tofile=self.name or "version",
                lineterm="",
            )
        )

    def action_capture_snapshot(self):
        """Capture the current page content into this version.

        Useful from the backend form when the snapshot was created empty
        or needs to be refreshed from the live page.
        """
        self.ensure_one()
        if self.state not in ("draft", "scheduled"):
            raise UserError(
                self.env._("Only draft or scheduled versions can be edited.")
            )
        payload = self._snapshot_payload(self.page_id)
        self.write(
            {
                "view_id": payload["view_id"],
                "arch_db_snapshot": payload["arch_db_snapshot"],
                "structure_snapshot_ids": [fields.Command.clear()]
                + payload["structure_snapshot_ids"],
            }
        )
        self._prepare_snapshot_view()
        return True

    def _lock_page(self):
        """Serialize concurrent activations of the same page (cron/manual).

        Locks page ids in a deterministic order to reduce deadlock risk
        when multiple pages are activated in the same transaction.
        """
        page_ids = sorted({v.page_id.id for v in self if v.page_id})
        if not page_ids:
            return
        self.env.cr.execute(
            "SELECT id FROM website_page WHERE id IN %s FOR UPDATE",
            (tuple(page_ids),),
        )

    def _with_campaigns(self, states):
        groups = self.env["website.page.schedule"]._read_group(
            [("version_id", "in", self.ids), ("state", "in", states)],
            ["version_id"],
        )
        return self.browse([version.id for (version,) in groups])

    def _invalidate_page_cache(self):
        """Invalidate template and v19 page response caches after the swap."""
        self.page_id._wpv_clear_templates_cache()

    def _restore_oe_structure_snapshots(self):
        """Upsert oe_structure child views from the structure snapshots.

        Existing views are matched by key + website of the page and their full
        per-language arch is written at once (jsonb), keeping every language
        consistent. Missing views are created as QWeb views. Missing children
        would otherwise silently break the restored page.
        """
        self.ensure_one()
        view_env = self.env["ir.ui.view"].sudo()
        website_id = self.website_id.id if self.website_id else False
        snapshot_keys = set(self.structure_snapshot_ids.mapped("view_key"))
        if self.website_id:
            live_structures = self._get_oe_structure_views(self.page_id.view_id)
            live_structures = live_structures.filtered(
                lambda view: view.website_id == self.website_id
            )
            live_structures.filtered(
                lambda view: view.key not in snapshot_keys
            ).unlink()
        for snapshot in self.structure_snapshot_ids:
            arch_by_lang = json.loads(snapshot.arch_db_snapshot or "{}")
            if not arch_by_lang:
                continue
            structure_view = view_env.search(
                [
                    ("key", "=", snapshot.view_key),
                    ("website_id", "=", website_id),
                ],
                limit=1,
            )
            if not structure_view:
                default_lang = next(iter(arch_by_lang))
                structure_view = view_env.create(
                    {
                        "name": snapshot.view_key,
                        "type": "qweb",
                        "key": snapshot.view_key,
                        "website_id": website_id,
                        "arch_db": arch_by_lang[default_lang],
                    }
                )
            self.page_id._wpv_write_archs(
                structure_view, arch_by_lang, preserve_missing=True
            )

    def _materialize_snapshot_structures(self, snapshot_view):
        """Create the oe_structure children of a dedicated snapshot view.

        A page edited in the builder stores its content in ``oe_structure``
        child views (``mode='extension'`` inheriting the page view), not in the
        main arch. Rendering a version through a standalone view therefore
        needs those children recreated against ``snapshot_view`` so the
        rendered snapshot includes the actual content.
        """
        self.ensure_one()
        view_env = self.env["ir.ui.view"].with_context(website_id=False).sudo()
        website_id = self.website_id.id if self.website_id else False
        snapshot_children = []
        for snapshot in self.structure_snapshot_ids:
            arch_by_lang = json.loads(snapshot.arch_db_snapshot or "{}")
            if not arch_by_lang:
                continue
            key = f"website_page_versioning.snapshot_child_{self.id}_{snapshot.id}"
            snapshot_children.append((key, arch_by_lang, snapshot))
        snapshot_children.sort(
            key=lambda item: (len(item[2].view_key or ""), item[2].view_key or "")
        )
        expected_keys = {key for key, _arch_by_lang, _snapshot in snapshot_children}
        stale_children = view_env.search(
            [
                ("inherit_id", "=", snapshot_view.id),
                ("website_id", "in", (False, website_id)),
            ]
        ).filtered(
            lambda child: (
                (child.key or "").startswith(
                    f"website_page_versioning.snapshot_child_{self.id}_"
                )
                and child.key not in expected_keys
            )
        )
        stale_children.unlink()
        # Legacy dedicated children (older key scheme) are no longer used and
        # would duplicate the replaced content; drop them on every render.
        legacy_children = view_env.search(
            [("inherit_id", "=", snapshot_view.id)]
        ).filtered(
            lambda child: (child.key or "").startswith(
                f"website_page_versioning.snapshot_{self.id}_"
            )
        )
        legacy_children.unlink()
        for key, arch_by_lang, snapshot in snapshot_children:
            child = view_env.search(
                [("key", "=", key), ("website_id", "=", website_id)],
                limit=1,
            )
            if not child and website_id:
                child = view_env.search(
                    [("key", "=", key), ("website_id", "=", False)],
                    limit=1,
                )
            if not child:
                try:
                    with self.env.cr.savepoint():
                        child = view_env.create(
                            {
                                "name": f"{snapshot_view.name} ({snapshot.view_key})",
                                "type": "qweb",
                                "mode": "extension",
                                "key": key,
                                "website_id": False,
                                "inherit_id": snapshot_view.id,
                                "arch_db": next(iter(arch_by_lang.values())),
                            }
                        )
                except IntegrityError:
                    # A concurrent render created the view first; reuse it.
                    child = view_env.search(
                        [("key", "=", key), ("website_id", "=", website_id)],
                        limit=1,
                    )
                    if not child and website_id:
                        child = view_env.search(
                            [("key", "=", key), ("website_id", "=", False)],
                            limit=1,
                        )
                    if not child:
                        raise
            self.page_id._wpv_write_archs(child, arch_by_lang)

    def action_activate(self, backup=True):
        """Swap this snapshot into the active view of the page.

        Writes arch_db per language on the page's specific view and upserts
        the oe_structure children. A rollback snapshot of the previous state
        is captured automatically before the swap (unless ``backup`` is False,
        used when the caller already captured its own rollback snapshot).
        """
        for version in self:
            if version.state == "archived":
                raise UserError(self.env._("Archived versions cannot be activated."))
            if not version.arch_db_snapshot:
                raise UserError(
                    self.env._(
                        "Cannot activate a version with an empty snapshot. "
                        "Capture the snapshot first."
                    )
                )
            try:
                arch_by_lang = json.loads(version.arch_db_snapshot)
            except json.JSONDecodeError as exc:
                raise UserError(
                    self.env._("Snapshot content is not valid JSON: %s", exc)
                ) from exc
            version._lock_page()
            clean_archs = {
                lang: version._strip_snapshot_branding(arch)
                for lang, arch in arch_by_lang.items()
            }
            if clean_archs != arch_by_lang:
                version.arch_db_snapshot = json.dumps(clean_archs)
            arch_by_lang = clean_archs
            if backup:
                # Rollback snapshot of the state being replaced.
                version.capture_snapshot(
                    version.page_id,
                    name=self._make_backup_name(version.page_id),
                    is_backup=True,
                )
            view = version.page_id.view_id
            # One write for the whole dict: per-language writes clobber it.
            # Languages added to the page after the capture are preserved.
            version.page_id._wpv_write_archs(view, arch_by_lang, preserve_missing=True)
            version._restore_oe_structure_snapshots()
            published = version.page_id.version_ids.filtered(
                lambda v: v.state == "published"
            )
            scheduled = published._with_campaigns(("scheduled",))
            scheduled.write({"state": "scheduled"})
            (published - scheduled).write({"state": "archived"})
            version.state = "published"
            version._invalidate_page_cache()
        return True

    def action_archive(self):
        """Archive this version.

        A published version cannot be archived: it is the content currently
        served on the page. Activate another version first.
        """
        for version in self:
            if version.state == "published":
                raise UserError(
                    self.env._(
                        "A published version cannot be archived. Activate "
                        "another version first."
                    )
                )
        self._lock_page()
        if self.env["website.page.schedule"].search_count(
            [
                ("version_id", "in", self.ids),
                ("state", "in", ("scheduled", "active")),
            ],
            limit=1,
        ):
            raise UserError(
                self.env._(
                    "A version with scheduled or active campaigns cannot be "
                    "archived. Cancel the campaigns first."
                )
            )
        self.write({"state": "archived"})
        return True

    def action_set_draft(self):
        """Return an archived version to draft."""
        self.filtered(lambda v: v.state == "archived").write({"state": "draft"})
        return True

    @api.model
    def action_create_demo_data(self):
        """Create demo versions and a campaign.

        Called from demo/demo_data.xml when the database is installed with
        demo data. Uses the standard contact us page so the examples work on
        a fresh website.
        """
        page = self.env.ref("website.contactus_page", raise_if_not_found=False)
        if not page:
            return
        base_arch = page.view_id.with_context(lang="en_US").arch_db or ""
        if not base_arch:
            return
        existing = self.search([("page_id", "=", page.id)])
        if len(existing) >= 2:
            return

        # Summer edition.
        arch_a = base_arch.replace(
            '<h1 class="text-center">',
            '<h1 class="text-center text-primary">',
        ).replace(
            "Contact Us",
            "Contact Us - Summer Edition",
        )
        version_a = self.create(
            {
                "name": "Contact Us - Summer Edition",
                "page_id": page.id,
                "view_id": page.view_id.id,
                "arch_db_snapshot": json.dumps({"en_US": arch_a}),
                "state": "draft",
                "note": "Demo version with a summer heading.",
            }
        )

        # Short call to action.
        arch_b = base_arch.replace(
            "Contact Us",
            "Get in Touch",
        ).replace(
            "We'd love to hear from you",
            "Reach out and we will reply within 24 hours.",
        )
        self.create(
            {
                "name": "Contact Us - Short CTA",
                "page_id": page.id,
                "view_id": page.view_id.id,
                "arch_db_snapshot": json.dumps({"en_US": arch_b}),
                "state": "draft",
                "note": "Demo version with a shorter call to action.",
            }
        )

        # Demo campaign: activate the summer version tomorrow for one hour.
        now = fields.Datetime.now()
        self.env["website.page.schedule"].create(
            {
                "name": "Demo Summer Campaign",
                "page_id": page.id,
                "version_id": version_a.id,
                "date_start": fields.Datetime.add(now, hours=24),
                "date_end": fields.Datetime.add(now, hours=25),
                "state": "scheduled",
            }
        )


class WebsitePageVersionStructure(models.Model):
    """Snapshot of one child oe_structure view of a page version."""

    _name = "website.page.version.structure"
    _description = "Website Page Version oe_structure Snapshot"

    version_id = fields.Many2one(
        comodel_name="website.page.version",
        required=True,
        ondelete="cascade",
        index=True,
    )
    view_key = fields.Char(required=True, readonly=True)
    arch_db_snapshot = fields.Text(
        required=True,
        readonly=True,
        help="Serialized JSON dict {lang_code: xml_arch}.",
    )

    @api.constrains("arch_db_snapshot")
    def _check_arch_db_snapshot_json(self):
        parser = self.env["website.page.version"]
        for structure in self.filtered("arch_db_snapshot"):
            parser._parse_arch_by_lang(structure.arch_db_snapshot)
