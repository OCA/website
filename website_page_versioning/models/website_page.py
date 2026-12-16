# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
import time

from werkzeug.exceptions import NotFound

from odoo import api, fields, models


class WebsitePage(models.Model):
    """Extend website.page with versioning, scheduling and draft preview."""

    _inherit = "website.page"

    version_ids = fields.One2many(
        comodel_name="website.page.version",
        inverse_name="page_id",
        string="Versions",
    )
    version_count = fields.Integer(
        compute="_compute_version_count",
        compute_sudo=True,
    )

    @api.depends("version_ids")
    def _compute_version_count(self):
        for page in self:
            page.version_count = len(page.version_ids)

    def _get_cache_key(self, request):
        """Add the previewed draft version to the page cache key."""
        key = super()._get_cache_key(request)
        args = getattr(request.httprequest, "args", None)
        version_id = args and args.get("wpv_version_id", type=int)
        if version_id:
            key = (*key, f"wpv_version_{version_id}")
        return key

    def _allow_to_use_cache(self, request):
        """Never serve the page-response cache for a draft version preview."""
        args = getattr(request.httprequest, "args", None)
        if args and args.get("wpv_version_id", type=int):
            return False
        return super()._allow_to_use_cache(request)

    def action_view_versions(self):
        """Open the list of versions of this page."""
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "website_page_versioning.action_website_page_version"
        )
        action["domain"] = [("page_id", "=", self.id)]
        action["context"] = {"default_page_id": self.id}
        return action

    def _get_response_raw(self, request):
        """Render the draft snapshot for ``?wpv_version_id=<id>`` previews."""
        version = self._wpv_get_request_version(request)
        if not version:
            return super()._get_response_raw(request)
        return self._render_snapshot(request, version)

    def _render_version_snapshot(self, request, version, key_prefix, show_ribbon=False):
        """Render ``version`` through its dedicated snapshot view."""
        try:
            arch_by_lang = json.loads(version.arch_db_snapshot or "{}")
        except (TypeError, ValueError):
            return super()._get_response_raw(request)
        if not arch_by_lang:
            return super()._get_response_raw(request)

        if show_ribbon and not request.httprequest.args.get("wpv_compare"):
            request.update_context(
                wpv_preview_version={
                    "id": version.id,
                    "page_id": version.page_id.id,
                    "name": version.name,
                    "state": version.state,
                    "state_label": dict(
                        version._fields["state"]._description_selection(version.env)
                    ).get(version.state, version.state),
                    "is_published": version.state == "published",
                }
            )

        snapshot_view = version._get_snapshot_view(key_prefix)
        if not snapshot_view:
            raise NotFound("The draft snapshot is not prepared.")
        response = request.render(
            snapshot_view.id,
            {"main_object": self},
            mimetype="text/html",
        )
        response.time = time.time()
        return response

    def _wpv_get_request_version(self, request):
        """Return the draft version to render for this request, if any."""
        version_id = request.httprequest.args.get("wpv_version_id", type=int)
        if version_id:
            version = request.env["website.page.version"].sudo().browse(version_id)
            if not version.exists() or version.page_id != self:
                return None
            if version.website_id and version.website_id != request.website:
                return None
            company = version.website_id.company_id if version.website_id else False
            if company and company not in request.env.user.company_ids:
                return None
            # Designer-only: never leak unpublished content to anonymous users.
            if not request.env.user.has_group("website.group_website_designer"):
                return None
            return version
        return None

    def _render_snapshot(self, request, version, show_ribbon=True):
        """Render a draft snapshot through a dedicated view."""
        return self._render_version_snapshot(
            request, version, "snapshot", show_ribbon=show_ribbon
        )

    def _wpv_write_archs(self, view, archs, preserve_missing=False):
        """Write the per-language arch of ``view`` in a single jsonb statement.

        Odoo 19 cannot write a multi-language ``arch_db`` through the ORM
        (per-language writes clobber the other languages), so raw SQL is used
        and the ``arch`` caches are invalidated afterwards. The write is
        skipped when the stored arch already matches.

        With ``preserve_missing`` the languages already stored but absent from
        ``archs`` are kept: activating a version must not delete translations
        added after the version was captured.
        """
        payload = {str(k): (v or "") for k, v in archs.items()}
        lang = self.env.lang or "en_US"
        if not payload.get(lang):
            payload[lang] = payload.get("en_US") or next(iter(payload.values()), "")
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", (view.id,))
        row = self.env.cr.fetchone()
        stored = (
            {str(k): (v or "") for k, v in row[0].items()} if row and row[0] else {}
        )
        target = {**stored, **payload} if preserve_missing else payload
        if stored == target:
            return
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = %s::jsonb, "
            "write_date = (now() at time zone 'UTC') WHERE id = %s",
            (json.dumps(target), view.id),
        )
        view.invalidate_recordset(["arch_db", "arch", "write_date"])
        self._wpv_clear_templates_cache()

    def _wpv_clear_templates_cache(self):
        """Drop the compiled-template caches after a raw arch change.

        Both the ``templates`` ormcache and the cursor-level preloaded-tree
        cache must be cleared, or stale templates keep being served.
        """
        self.env.registry.clear_cache("templates")
        cr = self.env.cr
        if hasattr(cr, "cache"):
            cr.cache.pop("_compile_batch_", None)
