# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import urllib.parse

import werkzeug.exceptions

from odoo import http
from odoo.http import request


class WebsitePageVersioningController(http.Controller):
    """Frontend endpoints for version comparison."""

    @http.route(
        "/wpv/compare/<int:version_id>",
        type="http",
        auth="user",
        website=True,
    )
    def compare(self, version_id, **kw):
        """Render the draft vs published comparison (designers only)."""
        version = request.env["website.page.version"].sudo().browse(version_id)
        if not version.exists() or not version._wpv_compare_object():
            raise werkzeug.exceptions.NotFound()
        group_defs = request.env["res.groups"]._get_group_definitions()
        designer_id = group_defs.get_id("website.group_website_designer")
        if (
            designer_id
            not in request.env.user.with_context(active_test=False).group_ids.ids
        ):
            raise werkzeug.exceptions.Forbidden()
        website = version.website_id
        if website and website != request.website:
            raise werkzeug.exceptions.NotFound()
        company = version._wpv_compare_company()
        if company and company not in request.env.user.company_ids:
            raise werkzeug.exceptions.Forbidden()
        is_dev = self._is_dev_user()
        lang = request.lang.code
        target_url = version._wpv_compare_target_url()
        published_url = version._wpv_compare_published_url()
        draft_url = f"{target_url}?wpv_version_id={version.id}&wpv_compare=1"
        edit_path = f"{target_url}?wpv_version_id={version.id}"
        if lang != request.website.default_lang_id.code:
            draft_url += f"&lang={lang}"
            edit_path += f"&lang={lang}"
            published_url += ("&" if "?" in published_url else "?") + f"lang={lang}"
        edit_query = urllib.parse.quote(edit_path, safe="")
        edit_url = (
            f"/odoo/action-website.website_preview?path={edit_query}&enable_editor=1"
        )
        return request.render(
            "website_page_versioning.compare_view",
            {
                "version": version,
                "page": version._wpv_compare_object(),
                "draft_url": draft_url,
                "published_url": published_url,
                "edit_url": edit_url,
                "version_name": version.name,
                "is_dev": is_dev,
                "technical_diff": (
                    version._get_diff_with_published(lang) if is_dev else False
                ),
            },
        )

    @staticmethod
    def _is_dev_user():
        """True when the current user belongs to base.group_no_one."""
        group_defs = request.env["res.groups"]._get_group_definitions()
        no_one_id = group_defs.get_id("base.group_no_one")
        return (
            no_one_id in request.env.user.with_context(active_test=False).group_ids.ids
        )
