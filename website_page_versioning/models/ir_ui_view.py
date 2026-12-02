# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models

SNAPSHOT_VIEW_PREFIX = "website_page_versioning.snapshot_"
SNAPSHOT_CHILD_PREFIX = "website_page_versioning.snapshot_child_"


class IrUiView(models.Model):
    """Keep the editable draft snapshots in sync with the builder saves."""

    _inherit = "ir.ui.view"

    def _wpv_snapshot_version(self):
        """Return the version owning this dedicated snapshot view.

        Dedicated views are ``snapshot_<version>`` (main arch) and
        ``snapshot_child_<version>_<structure>`` (oe_structure children).
        Returns an empty recordset for any other view.
        """
        self.ensure_one()
        key = self.key or ""
        for prefix in (SNAPSHOT_CHILD_PREFIX, SNAPSHOT_VIEW_PREFIX):
            if not key.startswith(prefix):
                continue
            token = key[len(prefix) :].split("_", 1)[0]
            if not token.isdigit():
                return self.env["website.page.version"]
            return self.env["website.page.version"].sudo().browse(int(token)).exists()
        return self.env["website.page.version"]

    def _wpv_is_snapshot_view(self):
        """Return whether this is a dedicated page-version snapshot view."""
        self.ensure_one()
        return bool(self._wpv_snapshot_version())

    def _wpv_is_ephemeral_view(self):
        """Return whether this view is a throw-away draft view.

        Modules extending the versioning to other targets can add their own
        dedicated views here; the base builder hooks will then leave the
        editable content in place instead of extracting it to a child view.
        """
        self.ensure_one()
        return self._wpv_is_snapshot_view()

    def _wpv_is_brandable_element(self, element, view):
        """Return whether ``element`` is the editable root of a draft view."""
        return bool(element.get("id") == "wrap" and view._wpv_is_ephemeral_view())

    def _wpv_saved_view(self, website):
        self.ensure_one()
        if website:
            specific = (
                self.env["ir.ui.view"]
                .sudo()
                .search(
                    [("key", "=", self.key), ("website_id", "=", website.id)], limit=1
                )
            )
            if specific:
                return specific
        return self

    def distribute_branding(self, element, *args, **kwargs):
        """Keep the snapshot wrap editable when QWeb distributes branding."""
        branding = {}
        view_id = element.get("data-oe-id", "")
        if (
            self.env.context.get("inherit_branding")
            and element.tag == "div"
            and element.get("data-oe-model") == "ir.ui.view"
            and element.get("data-oe-field") == "arch"
            and element.get("data-oe-xpath")
            and view_id.isdigit()
        ):
            view = self.sudo().browse(int(view_id)).exists()
            if view and view._wpv_is_brandable_element(element, view):
                branding = {
                    attr: element.get(attr)
                    for attr in (
                        "data-oe-model",
                        "data-oe-id",
                        "data-oe-field",
                        "data-oe-xpath",
                    )
                    if element.get(attr) is not None
                }
        result = super().distribute_branding(element, *args, **kwargs)
        if branding:
            element.attrib.update(branding)
        return result

    def save_oe_structure(self, el):
        """Keep the ``oe_structure`` content inline in the dedicated views.

        The builder extracts every edited ``oe_structure`` block into a new
        child view. For the ephemeral snapshot views that would move the edited
        content into a throw-away view (and empty the block being edited), so
        the content is kept inline and then recaptured into the version.
        """
        if self._wpv_is_ephemeral_view():
            return False
        return super().save_oe_structure(el)

    def save(self, value, xpath=None):
        """Recapture a draft edited through its dedicated snapshot views.

        The builder saves the draft natively (``ir.ui.view.save``) on the
        dedicated ``snapshot_<id>`` view or one of its ``oe_structure``
        children. The write may land on a website-specific COW copy. This hook
        always runs after the write and copies the saved state back into the
        version, which stays the source of truth.
        """
        versions = self.env["website.page.version"]
        for view in self:
            versions |= view._wpv_snapshot_version()
        versions._check_not_archived()
        res = super().save(value, xpath=xpath)
        if not versions:
            return res
        self.env["ir.ui.view"].flush_model(["arch_db"])
        current_website = self.env["website"].get_current_website()
        drafts = versions.filtered(
            lambda version: (
                version.state == "draft"
                and (
                    (not current_website and not version.website_id)
                    or (current_website and version.website_id == current_website)
                )
            )
        )
        if not drafts:
            return res
        # Flush the pending arch writes so the raw SQL recapture sees them.
        self.env["ir.ui.view"].flush_model(["arch_db"])
        for view in self:
            saved_view = view._wpv_saved_view(current_website)
            for version in drafts:
                version._update_from_dedicated_views(saved_view)
        return res
