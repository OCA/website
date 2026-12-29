# Copyright 2026 BCIM - Jacques-Etienne Baudoux <je@bcim.be>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from unidecode import unidecode

from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _slugify_one(cls, value, max_length=None):
        # Transliterate first, so that the result is truncated to max_length
        return super()._slugify_one(unidecode(value), max_length=max_length)
