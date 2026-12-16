# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib
import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import config

_logger = logging.getLogger(__name__)


class WebsitePageSchedule(models.Model):
    """Campaign: activate a page version in a date range.

    Without an end date the version stays active until cancelled. Overlaps on
    the same page are rejected.
    """

    _name = "website.page.schedule"
    _inherit = "mail.thread"
    _description = "Website Page Version Schedule"
    _order = "date_start desc, id desc"

    name = fields.Char(required=True)
    page_id = fields.Many2one(
        comodel_name="website.page",
        required=True,
        ondelete="cascade",
        index=True,
    )
    version_id = fields.Many2one(
        comodel_name="website.page.version",
        required=True,
        ondelete="restrict",
    )
    website_id = fields.Many2one(
        related="page_id.website_id",
        store=True,
        index=True,
    )
    date_start = fields.Datetime(required=True)
    date_end = fields.Datetime(
        help="When set, the previous version is restored on this date and "
        "the campaign ends.",
    )
    end_behavior = fields.Selection(
        selection=[
            ("restore", "Restore previous version"),
            ("keep", "Keep activated version"),
        ],
        default="restore",
        required=True,
        help="Action performed when the campaign reaches date_end.",
    )
    priority = fields.Integer(
        default=10,
        help="Ordering hint used to process the due campaigns (lower first).",
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("scheduled", "Scheduled"),
            ("active", "Active"),
            ("done", "Done"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        required=True,
        index=True,
    )
    previous_version_id = fields.Many2one(
        comodel_name="website.page.version",
        readonly=True,
        help="Automatic snapshot of the content replaced at activation, "
        "used for rollback when the campaign ends.",
    )
    log_ids = fields.One2many(
        comodel_name="website.page.schedule.log",
        inverse_name="schedule_id",
        string="Execution Log",
        readonly=True,
    )

    _date_range_check = models.Constraint(
        "CHECK(date_start < date_end)",
        "The start date must be before the end date.",
    )

    @api.constrains("page_id", "version_id", "state")
    def _check_page_version(self):
        for schedule in self:
            if schedule.version_id.page_id != schedule.page_id:
                raise ValidationError(
                    self.env._(
                        "The scheduled version must belong to the selected page."
                    )
                )
            if schedule.state == "scheduled" and schedule.version_id.state not in (
                "draft",
                "scheduled",
            ):
                raise ValidationError(
                    self.env._(
                        "Only a draft version can be scheduled; "
                        "version '%(name)s' is %(state)s.",
                        name=schedule.version_id.name,
                        state=dict(
                            schedule.version_id._fields["state"]._description_selection(
                                self.env
                            )
                        ).get(schedule.version_id.state, schedule.version_id.state),
                    )
                )

    @api.constrains("page_id", "date_start", "date_end", "state")
    def _check_overlap(self):
        page_ids = sorted(self.mapped("page_id").ids)
        if page_ids:
            self.env.cr.execute(
                "SELECT id FROM website_page WHERE id IN %s FOR UPDATE",
                (tuple(page_ids),),
            )
        for schedule in self.filtered(
            lambda record: record.state in ("scheduled", "active")
        ):
            domain = [
                ("id", "!=", schedule.id),
                ("page_id", "=", schedule.page_id.id),
                ("state", "in", ("scheduled", "active")),
                ("date_start", "<", schedule.date_end or "9999-12-31 23:59:59"),
                "|",
                ("date_end", "=", False),
                ("date_end", ">", schedule.date_start),
            ]
            if self.search_count(domain):
                raise ValidationError(
                    self.env._("Campaigns for the same page cannot overlap.")
                )

    @api.onchange("page_id", "date_start", "date_end", "state")
    def _onchange_overlap(self):
        """Warn about an overlap before the constraint blocks the save."""
        if not self.page_id or self.state not in ("scheduled", "active"):
            return
        if not self.date_start:
            return
        if self.date_end:
            domain = [
                ("page_id", "=", self.page_id.id),
                ("state", "in", ("scheduled", "active")),
                ("date_start", "<", self.date_end),
                ("date_end", ">", self.date_start),
            ]
        else:
            domain = [
                ("page_id", "=", self.page_id.id),
                ("state", "in", ("scheduled", "active")),
                "|",
                ("date_end", "=", False),
                ("date_end", ">", self.date_start),
            ]
        if self.id:
            domain.append(("id", "!=", self.id))
        overlaps = self.search(domain)
        if overlaps:
            return {
                "warning": {
                    "title": self.env._("Overlapping campaign"),
                    "message": self.env._(
                        "This campaign overlaps with: %s.",
                        ", ".join(overlaps.mapped("name")),
                    ),
                }
            }

    def action_schedule(self):
        """Confirm the campaign (draft -> scheduled)."""
        page_ids = sorted(self.mapped("page_id").ids)
        if page_ids:
            self.env.cr.execute(
                "SELECT id FROM website_page WHERE id IN %s FOR UPDATE",
                (tuple(page_ids),),
            )
        self.write({"state": "scheduled"})
        for schedule in self:
            if schedule.version_id.state == "draft":
                schedule.version_id.state = "scheduled"
        return True

    def action_cancel(self):
        """Cancel a campaign that is not done yet.

        Cancelling an active campaign applies its configured ``end_behavior``
        first, so a campaign without ``date_end`` (which never ends on its own)
        can always be stopped: the previous version is restored or the
        activated one is kept, according to the campaign configuration.
        """
        records = self.filtered(lambda s: s.state != "done")
        versions = records.mapped("version_id")
        versions._lock_page()
        active = records.filtered(lambda schedule: schedule.state == "active")
        records.write({"state": "cancelled"})
        for schedule in active:
            schedule._apply_end_behavior()
        scheduled = versions.filtered(lambda version: version.state == "scheduled")
        pending = scheduled._with_campaigns(("scheduled", "active"))
        (scheduled - pending).write({"state": "draft"})
        return True

    def _log(self, action, message):
        """Append an execution log entry."""
        self.ensure_one()
        return self.env["website.page.schedule.log"].create(
            {"schedule_id": self.id, "action": action, "message": message}
        )

    def _has_recent_log(self, action, message):
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                last = self.env["website.page.schedule.log"].search(
                    [("schedule_id", "=", self.id)], limit=1
                )
                return bool(
                    last
                    and last.action == action
                    and last.message == message
                    and last.date
                    >= fields.Datetime.subtract(fields.Datetime.now(), hours=1)
                )
        except Exception:  # noqa: BLE001 - a broken log query must not break the cron
            return False

    def _log_safely(self, action, message):
        try:
            with self.env.cr.savepoint():
                if action == "skip" and self._has_recent_log(action, message):
                    return
                self._log(action, message)
        except Exception:
            _logger.exception("Failed to log website page schedule %s", self.id)
            if action != "error":
                self._log_safely(
                    "error",
                    self.env._("Could not record the campaign event. See server log."),
                )

    def _log_processing_error(self, error):
        error_type = f"{type(error).__module__}.{type(error).__qualname__}"
        traceback = error.__traceback__
        while traceback and traceback.tb_next:
            traceback = traceback.tb_next
        location = (
            (traceback.tb_frame.f_code.co_filename, traceback.tb_lineno)
            if traceback
            else ()
        )
        key = f"{self.state}:{error_type}:{error}:{location}"
        reference = hashlib.sha256(key.encode("utf-8", errors="replace")).hexdigest()[
            :12
        ]
        message = self.env._(
            "Processing failed, see server log. Reference: %s", reference
        )
        if self._has_recent_log("error", message):
            return
        _logger.exception(
            "Failed to process website page schedule %s (reference %s)",
            self.id,
            reference,
        )
        self._log_safely("error", message)

    def _do_activate(self):
        """Activate the campaign version and snapshot the previous state."""
        self.ensure_one()
        backup = self.env["website.page.version"].capture_snapshot(
            self.page_id,
            name=self.env["website.page.version"]._make_backup_name(self.page_id),
            is_backup=True,
        )
        self.previous_version_id = backup
        # The rollback snapshot is already captured above.
        self.version_id.action_activate(backup=False)
        self.state = "active"
        self._log_safely(
            "activate", self.env._("Version %s activated.", self.version_id.name)
        )

    def _apply_end_behavior(self):
        """Restore the previous version or keep the activated one."""
        self.ensure_one()
        if self.end_behavior == "restore" and self.previous_version_id:
            # Already a frozen snapshot; no extra backup needed.
            self.previous_version_id.action_activate(backup=False)
            self._log_safely("rollback", self.env._("Restored previous version."))
        elif self.end_behavior == "keep":
            self._log_safely("keep", self.env._("Kept the activated version."))
        else:
            self._log_safely("rollback", self.env._("No previous version to restore."))

    def _do_finish(self):
        """Apply the configured behavior when the campaign ends."""
        self.ensure_one()
        self._apply_end_behavior()
        self.state = "done"

    @api.model
    def _cron_process_schedules(self, batch_size=50):
        """Minutely cron: activate due campaigns and finish ended ones.

        Uses ir.cron._commit_progress (v19 batch pattern) so long runs
        commit partial progress. Overlaps are rejected at creation time, so
        at most one campaign per page is due; the page rows are locked and
        the selection re-checked inside the transaction to keep the
        activation idempotent across workers.
        """
        now = fields.Datetime.now()
        domain = [
            "|",
            "&",
            ("state", "=", "scheduled"),
            ("date_start", "<=", now),
            "&",
            ("state", "=", "active"),
            "&",
            ("date_end", "!=", False),
            ("date_end", "<=", now),
        ]
        schedules = self.search(
            domain, order="priority asc, date_start desc", limit=batch_size
        )
        total = self.search_count(domain)
        processed = 0

        # Group by page and keep only the winning campaign per page.
        by_page = {}
        for schedule in schedules:
            by_page.setdefault(schedule.page_id.id, []).append(schedule)

        for page_id, selected_schedules in by_page.items():
            self.env.cr.execute(
                "SELECT id FROM website_page WHERE id = %s FOR UPDATE",
                (page_id,),
            )
            page_schedules = self.search(
                [
                    ("id", "in", [schedule.id for schedule in selected_schedules]),
                    *domain,
                ],
                order="priority asc, date_start desc",
            )
            if not page_schedules:
                continue
            winner = page_schedules[0]
            losers = page_schedules[1:]
            for loser in losers:
                try:
                    with self.env.cr.savepoint():
                        if (
                            loser.state == "scheduled"
                            and loser.date_end
                            and loser.date_end <= now
                        ):
                            # The loser cannot run anymore; close it.
                            loser._log_safely(
                                "skip",
                                self.env._(
                                    "Skipped: campaign '%s' won and this campaign "
                                    "window has ended.",
                                    winner.name,
                                ),
                            )
                            loser.write({"state": "done"})
                        else:
                            loser._log_safely(
                                "skip",
                                self.env._(
                                    "Skipped: lower priority campaign '%s' won.",
                                    winner.name,
                                ),
                            )
                except Exception:
                    _logger.exception("Failed to log skipped schedule %s", loser.id)
            try:
                with self.env.cr.savepoint():
                    if winner.state == "scheduled":
                        if winner.date_end and winner.date_end <= now:
                            winner._log_safely(
                                "skip",
                                self.env._("Campaign window ended before activation."),
                            )
                            winner.state = "done"
                        else:
                            winner._do_activate()
                    else:
                        winner._do_finish()
            except Exception as error:  # noqa: BLE001 - report and continue the batch
                winner._log_processing_error(error)
            processed += len(page_schedules)

        # _commit_progress commits internally and breaks tests; skip in tests.
        if not config.get("test_enable"):
            self.env["ir.cron"]._commit_progress(processed, remaining=total - processed)


class WebsitePageScheduleLog(models.Model):
    """Execution log entry of a schedule campaign."""

    _name = "website.page.schedule.log"
    _description = "Website Page Schedule Log"
    _order = "date desc, id desc"

    schedule_id = fields.Many2one(
        comodel_name="website.page.schedule",
        required=True,
        ondelete="cascade",
        index=True,
    )
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    action = fields.Selection(
        selection=[
            ("activate", "Activation"),
            ("rollback", "Rollback"),
            ("keep", "Kept activated version"),
            ("skip", "Skipped (overlap)"),
            ("error", "Error"),
        ],
        required=True,
    )
    message = fields.Text()
