# Copyright 2026 Camptocamp SA (https://www.camptocamp.com).
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from werkzeug.exceptions import NotFound

from odoo.http import route

from odoo.addons.portal.controllers.portal import CustomerPortal


class CustomerPortalDisableAccountDeletion(CustomerPortal):
    @route()
    def deactivate_account(self, *args, **kwargs):
        # COMPLETE OVERWRITE: the whole route exists to delete the account,
        # which is what this module disables. Without it, a hand-made request
        # could still delete the account even though the button is hidden.
        raise NotFound()
