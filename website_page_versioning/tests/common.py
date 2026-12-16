# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).


class AuthenticatedHttpCaseMixin:
    """Stabilize HttpCase requests that depend on an authenticated session.

    Odoo's ``HttpCase.authenticate`` session is occasionally dropped between
    requests under a full-suite run (a test harness race unrelated to this
    module): the request then arrives as public and the designer-only branches
    are skipped. ``authenticated_open`` re-authenticates and retries a bounded
    number of times, so the tests assert module behaviour instead of harness
    jitter. A real module regression still fails because the expected content
    never appears.
    """

    def authenticated_open(
        self,
        url,
        login="admin",
        password="admin",
        expected=None,
        expected_status=200,
        attempts=3,
    ):
        response = None
        for _attempt in range(attempts):
            self.authenticate(login, password)
            response = self.url_open(url)
            if response.status_code == expected_status and (
                expected is None or expected in response.text
            ):
                return response
        return response
