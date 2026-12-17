"""The one error type every tool raises. The dispatcher turns it into the error envelope."""

CODES = {"forbidden", "not_found", "invalid_request", "needs_clarification"}


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        assert code in CODES, code
        super().__init__(message)
        self.code = code
        self.message = message
