"""The rules of the preparation, the process that reads pages, and who makes vectors."""

import re
import sys
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.documents import Piece
from app.application.knowledge.prepare import context_line
from app.application.knowledge.search import MIN_SCORE
from app.config import EmbedderChoice, Settings
from app.domain.knowledge.documents import (
    JobProblem,
    JobStatus,
    PageProblem,
    PieceKind,
    TextQuality,
    TextWarning,
    VersionAction,
    VersionStatus,
    page_problem,
    version_actions,
)
from app.infrastructure.knowledge.embedders import FakeEmbedder, build_embedder
from app.infrastructure.knowledge.embedding import BGE_SMALL_EN
from app.infrastructure.knowledge.inspector import SubprocessTextReader
from app.infrastructure.knowledge.model_files import EMBEDDING, RERANKING, ModelFiles
from app.infrastructure.knowledge.pdf import PyMuPDFLoader
from app.infrastructure.knowledge.rerankers import build_reranker
from tests.pdfs import pdf

HOSTILE = "tests.unit.knowledge.hostile_pdf_program"
MB = 1024 * 1024
A = VersionAction


@pytest.fixture
def save(tmp_path: Path) -> Callable[[bytes], Path]:
    def write(content: bytes) -> Path:
        path = tmp_path / "document.pdf"
        path.write_bytes(content)
        return path

    return write


# --- Rules --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "job", "ready", "expected"),
    [
        (VersionStatus.CHECKED, JobStatus.PROCESSING, False, (A.REVOKE,)),
        (VersionStatus.CHECKED, JobStatus.FAILED, False, (A.PREPARE, A.REVOKE)),
        (VersionStatus.CHECKED, JobStatus.SUCCEEDED, True, (A.PUBLISH, A.PREPARE, A.REVOKE)),
        # The text belongs to earlier details.
        (VersionStatus.CHECKED, JobStatus.QUEUED, True, (A.REVOKE,)),
        (VersionStatus.PUBLISHED, JobStatus.SUCCEEDED, True, (A.PREPARE, A.REVOKE)),
        (VersionStatus.SUPERSEDED, JobStatus.SUCCEEDED, False, (A.PREPARE, A.REVOKE)),
        (VersionStatus.SUPERSEDED, JobStatus.SUCCEEDED, True, (A.PUBLISH, A.PREPARE, A.REVOKE)),
        (VersionStatus.REVOKED, JobStatus.FAILED, False, (A.DELETE_FILE,)),
        (VersionStatus.REJECTED, JobStatus.SUCCEEDED, False, ()),
    ],
)
def test_what_can_be_done(
    status: VersionStatus, job: JobStatus, ready: bool, expected: tuple[VersionAction, ...]
) -> None:
    assert version_actions(status, job, is_ready=ready) == expected


def test_nothing_is_left_to_do_without_a_file() -> None:
    assert version_actions(VersionStatus.REVOKED, JobStatus.FAILED, has_file=False) == ()


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("The pump does not start. Check the power supply first.", None),
        ("  12  ", PageProblem.NO_TEXT),
        ("\ue001\ue002\ufffd" * 40, PageProblem.UNREADABLE_SIGNS),
        # A few signs of a symbol font are normal.
        ("Press \ue001 to start the pump. Then wait until the light is green.\n" * 3, None),
        ("پمپ شروع نہیں ہوتا۔ پہلے بجلی کی فراہمی چیک کریں، پھر والو۔", None),  # noqa: RUF001
    ],
)
def test_pages_that_a_person_should_look_at(text: str, problem: PageProblem | None) -> None:
    assert page_problem(text) is problem


def test_warnings_of_a_text() -> None:
    def quality(not_read: int = 0, without_text: int = 0, unreadable: int = 0) -> TextQuality:
        return TextQuality(
            pages=100, not_read=not_read, without_text=without_text, unreadable=unreadable
        )

    assert quality(without_text=10).warnings == ()
    assert quality(1, 11, 1).warnings == tuple(TextWarning)
    assert quality(20, 30).has_enough_text
    assert not quality(20, 31).has_enough_text


def test_a_document_about_many_models_leaves_room_for_the_text() -> None:
    piece = Piece(
        position=0, text="x", section="Codes", page_start=1, page_end=1, kind=PieceKind.TEXT
    )
    line = context_line(piece, title="Manual", models=[f"M-{n}" for n in range(50)])
    assert line == "[Manual (M-0, M-1, M-2, M-3, M-4) | Codes]"


# --- The process that reads pages ---------------------------------------------------------


def test_it_reads_the_same_as_the_loader(save: Callable[[bytes], Path]) -> None:
    """With its real limits, so this also shows that they are enough on this system."""
    path = save(pdf(13))
    whole = PyMuPDFLoader().load(path)
    reader = SubprocessTextReader()
    assert reader.read(path, [3, 12, 13]) == (whole[2], whole[11], whole[12])


def test_a_page_that_is_not_there(save: Callable[[bytes], Path]) -> None:
    with pytest.raises(CheckFailedError) as failed:
        SubprocessTextReader().read(save(pdf(2)), [3])
    assert failed.value.problem is JobProblem.READING_FAILED


@pytest.mark.parametrize(
    ("what", "problem"),
    [
        ("sleep", JobProblem.LIMIT_REACHED),
        ("memory", JobProblem.LIMIT_REACHED),
        ("crash", JobProblem.READING_FAILED),
        ("talk", JobProblem.READING_FAILED),
        ("other pages", JobProblem.READING_FAILED),
        ("no text", JobProblem.READING_FAILED),
        ("too long", JobProblem.READING_FAILED),
    ],
)
def test_an_answer_is_not_trusted(
    save: Callable[[bytes], Path], what: str, problem: JobProblem
) -> None:
    reader = SubprocessTextReader(
        seconds_to_start=3 if what == "sleep" else 60, seconds_per_page=0, program=HOSTILE,
        memory_bytes=256 * MB,
    )  # fmt: skip
    with pytest.raises(CheckFailedError) as failed:
        reader.read(save(what.encode()), [1])
    assert failed.value.problem is problem


def test_text_that_the_database_would_refuse(save: Callable[[bytes], Path]) -> None:
    (page,) = SubprocessTextReader(program=HOSTILE).read(save(b"odd signs"), [1])
    assert page.text == "a?b"


# --- Vectors ------------------------------------------------------------------------------


def test_the_fake_one_knows_the_same_words() -> None:
    one = FakeEmbedder()
    query = one.embed_query("the pump leaks")
    near, far = one.embed_passages(["The pump leaks oil.", "Replace a fan belt"])

    def similarity(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert len(query) == 384
    assert similarity(query, query) == pytest.approx(1.0)
    assert similarity(query, near) > similarity(query, far)


def test_without_a_model_there_are_no_vectors(tmp_path: Path) -> None:
    missing = Settings(
        embedder=EmbedderChoice.LOCAL, embedding_models_folder=tmp_path, _env_file=None
    )
    for settings in (Settings(_env_file=None), missing):
        with pytest.raises(CheckFailedError) as failed:
            build_embedder(settings).embed_passages(["x"])
        assert failed.value.problem is JobProblem.EMBEDDER_UNAVAILABLE


@pytest.mark.parametrize("model", [EMBEDDING, RERANKING], ids=lambda model: model.name)
def test_only_the_right_file_is_saved(model: ModelFiles, tmp_path: Path) -> None:
    content = {source: source.encode() for _, source, _ in model.files}
    files = tuple(
        (name, source, sha256(content[source]).hexdigest()) for name, source, _ in model.files
    )
    ours = replace(model, files=files)
    asked: list[str] = []

    def download(url: str) -> bytes:
        asked.append(url)
        return next(body for source, body in content.items() if url.endswith(source))

    assert ours.fetch(tmp_path, download=download)
    assert not ours.fetch(tmp_path, download=download)
    assert len(asked) == 2
    # A fixed revision, and not whatever is there today.
    assert all(re.match(r"https://huggingface\.co/.+/resolve/[0-9a-f]{40}/", url) for url in asked)

    (ours.folder(tmp_path) / "model.onnx").write_bytes(b"something else")
    with pytest.raises(ValueError, match=r"model\.onnx"):
        ours.fetch(tmp_path, download=lambda url: b"something else")


def test_the_reranker_comes_with_the_local_model(tmp_path: Path) -> None:
    assert build_reranker(Settings(_env_file=None)) is None
    missing = Settings(
        embedder=EmbedderChoice.LOCAL, embedding_models_folder=tmp_path, _env_file=None
    )
    reranker = build_reranker(missing)
    assert reranker is not None
    with pytest.raises(CheckFailedError):
        reranker.scores("Why?", ["Because."])


@pytest.mark.skipif(
    not RERANKING.is_complete(Settings(_env_file=None).embedding_models_folder),
    reason="the model is not on this computer",
)
def test_the_real_reranker_knows_what_answers_a_question() -> None:
    reranker = build_reranker(Settings(embedder=EmbedderChoice.LOCAL, _env_file=None))
    assert reranker is not None
    answer = "Berlin had a population of 3,520,031 registered inhabitants."
    other = "Berlin is well known for its museums."
    good, bad = reranker.scores("How many people live in Berlin?", [answer, other])
    assert good > MIN_SCORE > bad


def test_the_names_and_sizes_fit() -> None:
    assert (BGE_SMALL_EN.name, BGE_SMALL_EN.dimensions) == (EMBEDDING.name, 384)


@pytest.mark.skipif(
    not EMBEDDING.is_complete(Settings(_env_file=None).embedding_models_folder),
    reason="the model is not on this computer",
)
def test_the_real_model_gives_a_text_always_the_same_vector() -> None:
    settings = Settings(embedder=EmbedderChoice.LOCAL, _env_file=None)
    one = build_embedder(settings)
    text = "The pump does not start."
    alone = one.embed_passages([text])
    assert one.embed_passages(["Something much longer. " * 40, text])[1] == alone[0]
    assert len(alone[0]) == one.dimensions


def test_the_model_is_loaded_at_the_first_search_and_not_at_the_start() -> None:
    import subprocess

    code = "import sys, app.main, app.workers.jobs; sys.exit('onnxruntime' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603
