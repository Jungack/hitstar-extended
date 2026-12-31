"""Problems to report to the user, from the command line or the admin page.

Each one has an English message for the command line, and a code with values that the
admin page turns into English or French (see admin_ui/i18n.js, "errors").
"""


class UserError(Exception):
    """Something the user asked for that can't be done, and why."""

    status = 400  # the HTTP status the admin page answers with

    def __init__(self, code: str, message: str, **params):
        super().__init__(message)
        self.code = code
        self.params = params

    @property
    def message(self) -> str:
        return str(self)


class NotFound(UserError):
    status = 404


class Conflict(UserError):
    status = 409
