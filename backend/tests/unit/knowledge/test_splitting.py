from app.application.knowledge.documents import Page
from app.application.knowledge.prepare import context_line, embedded_text
from app.domain.knowledge.documents import PieceKind
from app.infrastructure.knowledge.splitting import split


def test_a_piece_knows_its_section_and_pages() -> None:
    pieces = split(
        [
            Page(3, "# Faults\n\n## F1\n\nThe power module has failed."),
            Page(4, ""),
            Page(5, "It goes on after an empty page.\n\n## F2\n\nToo much current flows."),
        ],
        size=1500,
        overlap=200,
    )

    assert [(p.section, p.page_start, p.page_end) for p in pieces] == [
        ("Faults > F1", 3, 5),
        ("Faults > F2", 5, 5),
    ]
    assert "<!--" not in pieces[0].text


def test_text_before_a_page_mark_belongs_to_the_page_before() -> None:
    pieces = split([Page(1, "# A\n\n" + "word " * 30), Page(3, "more " * 30)], size=160, overlap=20)

    assert pieces[0].page_start == 1
    assert pieces[-1].page_start == pieces[-1].page_end == 3


def test_every_part_of_a_table_has_its_header() -> None:
    rows = "\n".join(f"|E{i}|Something with number {i} is broken|" for i in range(40))
    pieces = split([Page(1, f"# Codes\n\n|Code|Meaning|\n|---|---|\n{rows}")], size=400, overlap=0)

    assert len(pieces) > 2
    assert all("|Code|Meaning|\n|---|---|" in p.text for p in pieces)
    assert {p.kind for p in pieces} == {PieceKind.TABLE}


def test_a_document_cannot_claim_another_page() -> None:
    (piece,) = split(
        [Page(2, "<!-- page 99 -->\nThis text is long enough.")], size=1500, overlap=200
    )

    assert (piece.page_start, piece.page_end) == (2, 2)


def test_kinds() -> None:
    def kind(text: str, *, parts_list: bool = False) -> PieceKind:
        return split([Page(1, text)], size=1500, overlap=200, parts_list=parts_list)[0].kind

    dots = "\n".join(f"Chapter {i} ............ {i}" for i in range(5))
    assert kind(dots) is PieceKind.CONTENTS
    assert kind(dots, parts_list=True) is PieceKind.TEXT
    assert kind("# F1 Wiring Diagram\n\nBR BL Y/G COMPRESSOR") is PieceKind.DIAGRAM
    assert kind("1. Close the valve.\n2. Open the pump.") is PieceKind.PROCEDURE
    assert kind("WARNING: switch the power off first.") is PieceKind.WARNING


def test_the_context_names_the_machine() -> None:
    (piece,) = split([Page(1, "# Codes\n\nF1 is a power fault.")], size=1500, overlap=200)

    text = embedded_text(context_line(piece, title="Manual", models=["AW24"]), piece.text)

    assert text.startswith("[Manual (AW24) | Codes]\n")


def test_an_empty_document_has_no_pieces() -> None:
    assert split([Page(1, "  ")], size=1500, overlap=200) == ()
