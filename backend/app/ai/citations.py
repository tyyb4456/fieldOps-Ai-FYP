"""Which parts of documents an answer is based on.

A model writes the ID of a part behind what it takes from it: ``[ev-3f9a1c07]``. The IDs are
random and new in every answer, so no document can contain one that counts. People never see them:
they are taken out of the text before it is saved or sent, also when they arrive in pieces, and
what remains is the list of the sources.
"""

import logging
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.application.knowledge.retrieval import Evidence
from app.application.knowledge.sources import Source

logger = logging.getLogger(__name__)

# Models also write other hyphens.
_ID = "(?i:ev[-\u2010\u2011\u2013][0-9a-f]{8})(?![\\w-])"
# In square brackets, what a model made up looks like ours too. Elsewhere it can be a word of
# the document, such as the model "EV-100".
_ANY = rf"(?:{_ID}|ev[-\u2010\u2011\u2013]\w+)"
_AND = r"[ \t]*(?:[,;&]|and)?[ \t]*"
_LABEL = r"[ \t]*(?:(?i:sources?|evidence(?:_ids?)?)[ \t]*:?[ \t]*)?"
_MARKER = (
    rf"(?:[\[\u3010]{_LABEL}{_ANY}(?:{_AND}{_ANY})*[ \t]*[\]\u3011]"
    rf"|\({_LABEL}{_ID}(?:{_AND}{_ID})*[ \t]*\)"
    rf"|(?<![\w-]){_ID}(?:[ \t]*[,;][ \t]*{_ID})*)"
)
_MARKERS = re.compile(rf"(?P<before>[ \t]*){_MARKER}(?:[ \t]*{_MARKER})*(?P<after>[ \t]*)")
_ONE = re.compile(_ANY)
# What could still become a marker: a bracket that is not closed, or the beginning of an ID.
# Spaces belong to it, because they go together with the marker.
_MAYBE = re.compile(
    rf"[ \t]*(?:{_MARKER}[ \t]*)*"
    r"(?:[\[(\u3010][\w \t,;:&\u2010\u2011\u2013-]{0,200}"
    rf"|(?<![\w-])(?:{_ID}[ \t]*[,;][ \t]*)*"
    r"(?i:e(?:v(?:[-\u2010\u2011\u2013][0-9a-f]{0,8})?)?)?)?\Z"
)
_FORGED = re.compile(rf"(?<![\w-])({_ID})")


def without_ids(text: str) -> str:
    """Text of a document must not look like one of our IDs."""
    return _FORGED.sub(lambda found: found[0].replace(found[0][2], " "), text)


_ID_BEFORE_WORDS = re.compile(rf"(?<=[(\[])(?:[ \t]*{_ID}[ \t]*[,;:])+[ \t]*")


def without_marks(text: str) -> str:
    """For a report, which names its sources beside the text: people see neither the IDs nor the
    words of our tools. "(ev-3f9a1c07, other_equipment)" becomes "(other equipment)"."""
    clean = _MARKERS.sub(lambda found: found["after"], _ID_BEFORE_WORDS.sub("", text))
    clean = re.sub(r"\b(this|other|all)_equipment\b", r"\1 equipment", clean).strip()
    # Nothing but marks: better than an empty finding.
    return clean or text


@dataclass(slots=True)
class EvidenceRegister:
    """What the searches of one answer or investigation have returned, by ID."""

    searches: int = 0
    items: dict[str, Evidence] = field(default_factory=dict)

    def add(self, evidence: Evidence) -> str:
        """The same part has the same ID in every search."""
        for known, item in self.items.items():
            if item.chunk_id == evidence.chunk_id:
                return known
        evidence_id = f"ev-{secrets.token_hex(4)}"
        self.items[evidence_id] = evidence
        return evidence_id

    def source(self, evidence_id: str) -> Source:
        item = self.items[evidence_id]
        return Source(
            document_id=item.document_id,
            version_id=item.document_version_id,
            title=item.document_title,
            version=item.document_version,
            page_start=item.page_start,
            page_end=item.page_end,
        )

    def references(self, evidence_ids: Iterable[str]) -> tuple[dict[str, object], ...]:
        """For an investigation: the parts that it cites, without their text (Doc 03 §4.12)."""
        return tuple(
            {
                "evidence_id": evidence_id,
                **self.source(evidence_id).as_json(),
                "section": self.items[evidence_id].section,
                "chunk_id": str(self.items[evidence_id].chunk_id),
            }
            for evidence_id in sorted(evidence_ids)
        )


class Citations:
    """Takes the IDs out of one reply, and keeps what they stand for."""

    def __init__(self, register: EvidenceRegister) -> None:
        self._register = register
        self._all = ""
        self._shown = 0
        self._cited: dict[str, None] = {}

    def add(self, piece: str) -> str:
        """What can be shown now."""
        self._all += piece
        maybe = _MAYBE.search(self._all)
        return self._show(self._all if maybe is None else self._all[: maybe.start()])

    def rest(self) -> str:
        """The reply has ended."""
        text = self._show(self._all)
        unknown = self._cited.keys() - self._register.items.keys()
        if unknown:
            logger.warning("an answer named sources that do not exist", extra={"n": len(unknown)})
        return text

    def _show(self, text: str) -> str:
        clean = _MARKERS.sub(self._take, text)
        begin, self._shown = self._shown, max(self._shown, len(clean))
        return clean[begin:]

    def _take(self, found: re.Match[str]) -> str:
        for one in _ONE.findall(found[0]):
            self._cited.setdefault(re.sub("[\u2010\u2011\u2013]", "-", one).lower())
        at_the_start = found.start() == 0 or found.string[found.start() - 1] == "\n"
        return "" if at_the_start else found["after"]

    def sources(self) -> tuple[Source, ...]:
        """In the order of the text. What no search has returned is no source."""
        return tuple(
            self._register.source(one) for one in self._cited if one in self._register.items
        )
