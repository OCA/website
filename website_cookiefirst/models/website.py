# Copyright 2021 Studio73 - Ioan Galan <ioan@studio73.es>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import fields, models


class Website(models.Model):
    _inherit = "website"

    cookiefirst_identifier = fields.Char(
        string="Cookiefirst ID",
        help="This field holds the ID, needed for Cookiefirst functionality.",
    )

    def _allConsentsGranted(self):
        # Cookiefirst sends the consent updates once the visitor chooses
        if self._is_cookiefirst_active():
            return False
        return super()._allConsentsGranted()

    def _is_cookiefirst_active(self):
        """Whether the Cookiefirst banner is loaded on this website."""
        self.ensure_one()
        return bool(self.cookiefirst_identifier and self.domain)
