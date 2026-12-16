# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models
from odoo.exceptions import UserError


class WebsitePageVersionCreateWizard(models.TransientModel):
    """Wizard to create a page version blank or cloned from another."""

    _name = "website.page.version.create.wizard"
    _description = "Create Page Version Wizard"

    page_id = fields.Many2one(
        comodel_name="website.page",
        required=True,
    )
    name = fields.Char(required=True)
    source_version_id = fields.Many2one(
        comodel_name="website.page.version",
        string="Copy from",
        domain="[('page_id', '=', page_id)]",
        help="Leave empty to capture the current page content.",
    )

    def action_create(self):
        """Create the version and open it in form view."""
        self.ensure_one()
        if not self.page_id:
            raise UserError(self.env._("Choose a website page first."))
        version_model = self.env["website.page.version"]
        if self.source_version_id:
            new_version = self.source_version_id.copy()
            new_version.write(
                {
                    "name": self.name,
                    "page_id": self.page_id.id,
                }
            )
        else:
            new_version = version_model.capture_snapshot(self.page_id, name=self.name)
        return {
            "type": "ir.actions.act_window",
            "res_model": "website.page.version",
            "res_id": new_version.id,
            "view_mode": "form",
            "target": "current",
            "views": [(False, "form")],
        }
