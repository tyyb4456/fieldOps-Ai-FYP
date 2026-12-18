"""Keeps the errors of a provider out of an answer.

Some providers send their own error as if the model had said it. The person must not read it, and
such an answer must not count as whole. So the beginning of a line is held back for as long as it
could be such an error. All other text goes on at once.
"""

import re


class SpokenText:
    """The text of one reply of a model. ``error`` is how the line begins, after any signs."""

    def __init__(self, error: str | None) -> None:
        self._error = error
        self._all = ""
        self._shown = 0
        self.is_error = False

    def add(self, piece: str) -> str:
        """What can be shown now."""
        if self.is_error:
            return ""
        self._all += piece
        if self._error is None:
            return self._show(len(self._all))
        # The signs can be over several lines, such as two line breaks and a warning sign.
        line = re.search(r"\s*(?:\A|\n)[\W_]*(?P<words>[^\n]*)\Z", self._all)
        found = re.search(rf"\s*(?:\A|\n)[\W_]*{re.escape(self._error)}", self._all)
        if found is not None:
            self.is_error = True
            return self._show(found.start())
        if line is not None and self._error.startswith(line["words"]):
            return self._show(line.start())
        return self._show(len(self._all))

    def rest(self) -> str:
        """The reply has ended, so what was held back was no error."""
        return "" if self.is_error else self._show(len(self._all))

    def _show(self, end: int) -> str:
        begin, self._shown = self._shown, max(self._shown, end)
        return self._all[begin : self._shown]
