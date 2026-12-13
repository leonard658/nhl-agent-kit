"""The one error type core raises. The CLI and TUI show `code` and `message`."""


class CoreError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
