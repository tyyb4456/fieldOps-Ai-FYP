"""Reads, cuts and embeds a checked document, so that it can be published (Doc 07 §6 to §9).

A long manual takes longer than one task may run. So everything is saved in small steps, and a
task that has worked for a while leaves the rest to a new event. After a crash the next worker
goes on after the last step that was saved. Nothing can be found before the last transaction.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from time import monotonic
from uuid import UUID

from app.application.context import ActorContext
from app.application.files import FileStorage, local_copy
from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.documents import (
    Embedder,
    Page,
    Piece,
    TextReader,
    TextSplitter,
)
from app.application.knowledge.events import ask_for
from app.application.knowledge.registry import (
    DocumentRecord,
    JobRecord,
    NewChunk,
    ReadPage,
)
from app.application.knowledge.working import JobWorker
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.knowledge.documents import (
    MAX_CHUNKS,
    DocType,
    JobProblem,
    JobStage,
    PageProblem,
    TextQuality,
    page_problem,
)

# A task ends its work after this, far from its limit of ten minutes, and other files get a turn.
WORK_TIME = timedelta(minutes=4)
# Longer than the longest step (reading ten pages), and renewed with every step.
CLAIM_TIME = timedelta(minutes=3)
PAGES_AT_ONCE = 10
CHUNKS_AT_ONCE = 32
# More pages that cannot be read mean that something is wrong with the file, or with the server.
MOST_UNREAD_PAGES = 20
# A model reads only 512 tokens, and a document can be about 50 models.
_MODELS_IN_CONTEXT = 5


@dataclass(frozen=True, slots=True, kw_only=True)
class _Task:
    worker: ActorContext
    event_id: UUID
    job: JobRecord
    claim: str
    ends_at: float

    @property
    def is_over(self) -> bool:
        return monotonic() >= self.ends_at


def context_line(piece: Piece, *, title: str, models: Sequence[str]) -> str:
    """A table alone does not say which machine it is about."""
    name = f"{title} ({', '.join(models[:_MODELS_IN_CONTEXT])})" if models else title
    return f"[{name} | {piece.section}]" if piece.section else f"[{name}]"


def embedded_text(context: str, text: str) -> str:
    return f"{context}\n{text}"


class PrepareDocument(JobWorker):
    """It needs no permission because only a worker calls it, for an event that a check or an
    admin has saved."""

    consumer = "prepare_document"
    claim_time = CLAIM_TIME
    first_stage = JobStage.EXTRACTING
    failed_action = "knowledge.preparation_failed"

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        reader: TextReader,
        splitter: TextSplitter,
        embedder: Embedder,
        *,
        work_folder: Path,
        work_time: timedelta = WORK_TIME,
    ) -> None:
        super().__init__(open_unit_of_work)
        self._storage = storage
        self._reader = reader
        self._splitter = splitter
        self._embedder = embedder
        self._work_folder = work_folder
        self._work_time = work_time

    def execute(self, event_id: UUID, organization_id: UUID, job_id: UUID) -> None:
        self._run(event_id, organization_id, job_id)

    def _stage(self, job: JobRecord) -> JobStage:
        # It goes on where the last one stopped.
        return job.stage or self.first_stage

    def _work(self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str) -> None:
        task = _Task(
            worker=worker,
            event_id=event_id,
            job=job,
            claim=claim,
            ends_at=monotonic() + self._work_time.total_seconds(),
        )
        if self._read(task) and self._cut(task) and self._embed(task):
            self._finish(task)
        else:
            self._leave_the_rest(task)

    def _step(self, task: _Task, **job: object) -> None:
        """Renews the claim before something that takes time."""
        self._change(task.worker, task.job.id, task.claim, **self._renewed(), **job)

    def _renewed(self) -> dict[str, object]:
        return {"claimed_until": datetime.now(UTC) + self.claim_time}

    def _leave_the_rest(self, task: _Task) -> None:
        def ask(uow: UnitOfWork) -> None:
            uow.receipts.add(task.event_id, self.consumer)
            ask_for(uow, task.job.id, task.job.kind)

        self._save(task.worker, task.job.id, task.claim, ask, claimed_by=None, claimed_until=None)

    # --- Reading --------------------------------------------------------------------------

    def _read(self, task: _Task) -> bool:
        """False: time is over, and there is more to do. The same holds for the next steps."""
        with self._open_unit_of_work(task.worker) as uow:
            total = self._version_pages(uow, task.job)
            known = uow.knowledge.page_numbers(task.job.version_id)
        missing = [number for number in range(1, total + 1) if number not in known]
        if not missing:
            return True
        self._step(task, stage=JobStage.EXTRACTING, done=len(known), total=total)
        with local_copy(self._storage, task.job.storage_key, self._work_folder) as path:
            if path is None:
                raise CheckFailedError(JobProblem.FILE_MISSING)
            done = len(known)
            for pages in self._pages(task, path, missing):
                done += len(pages)
                self._save_pages(task, pages, done)
                if task.is_over:
                    return done == total
        return True

    @staticmethod
    def _version_pages(uow: UnitOfWork, job: JobRecord) -> int:
        version = uow.knowledge.lock_version(job.document_id, job.version_id)
        if version.page_count is None:
            raise RuntimeError("only a checked version is prepared")
        return version.page_count

    def _pages(self, task: _Task, path: Path, missing: Sequence[int]) -> Iterator[list[ReadPage]]:
        # Always the same ten, whoever begins.
        for _, group in groupby(missing, key=lambda number: (number - 1) // PAGES_AT_ONCE):
            numbers = list(group)
            self._step(task)
            try:
                yield [_read_page(page) for page in self._reader.read(path, numbers)]
            except CheckFailedError:
                # One of them is the reason. The others should not be lost.
                for number in numbers:
                    self._step(task)
                    yield [self._one_page(path, number)]

    def _one_page(self, path: Path, number: int) -> ReadPage:
        try:
            (page,) = self._reader.read(path, [number])
        except CheckFailedError:
            return ReadPage(number=number, text="", problem=PageProblem.NOT_READ)
        return _read_page(page)

    def _save_pages(self, task: _Task, pages: Sequence[ReadPage], done: int) -> None:
        def write(uow: UnitOfWork) -> None:
            uow.knowledge.add_pages(task.job.version_id, pages)

        self._save(
            task.worker,
            task.job.id,
            task.claim,
            write,
            done=done,
            attempts=0,
            **self._renewed(),
        )
        with self._open_unit_of_work(task.worker) as uow:
            unread = uow.knowledge.problem_pages(task.job.version_id).get(PageProblem.NOT_READ, ())
        if len(unread) > MOST_UNREAD_PAGES:
            raise CheckFailedError(JobProblem.READING_FAILED)

    # --- Cutting --------------------------------------------------------------------------

    def _cut(self, task: _Task) -> bool:
        job, model = task.job, self._embedder.name
        with self._open_unit_of_work(task.worker) as uow:
            before = uow.knowledge.embedding_model(job.id)
            if before == model:
                return True
            quality = _quality(
                self._version_pages(uow, job), uow.knowledge.problem_pages(job.version_id)
            )
            document = uow.knowledge.get(job.document_id)
            pages = uow.knowledge.text(job.version_id)
        if not quality.has_enough_text:
            raise CheckFailedError(JobProblem.NO_TEXT)
        self._step(task)
        chunks = self._chunks(document, pages)

        def write(uow: UnitOfWork) -> None:
            if before is not None:
                # The model was changed while this job was waiting.
                uow.knowledge.delete_chunks(job.version_id, except_of=_index_of(uow, job))
            uow.knowledge.add_chunks(job.version_id, job.id, chunks, model=model)

        # A change of the details cancels this job, so the title is still the right one here.
        self._save(
            task.worker,
            job.id,
            task.claim,
            write,
            stage=JobStage.EMBEDDING,
            done=0,
            total=len(chunks),
            **self._renewed(),
        )
        return True

    def _chunks(self, document: DocumentRecord, pages: Sequence[Page]) -> list[NewChunk]:
        pieces = self._splitter(pages, parts_list=document.doc_type is DocType.PARTS)
        if not pieces:
            raise CheckFailedError(JobProblem.NO_TEXT)
        if len(pieces) > MAX_CHUNKS:
            raise CheckFailedError(JobProblem.TOO_MUCH_TEXT)
        models = [one.model for one in document.equipment]
        found = []
        for piece in pieces:
            context = context_line(piece, title=document.title, models=models)
            text = embedded_text(context, piece.text)
            found.append(
                NewChunk(
                    piece=piece,
                    context=context,
                    content_hash=sha256(text.encode()).hexdigest(),
                )
            )
        return found

    # --- Embedding ------------------------------------------------------------------------

    def _embed(self, task: _Task) -> bool:
        # At least one step in every task. Otherwise a slow server would never get to the end.
        while True:
            with self._open_unit_of_work(task.worker) as uow:
                waiting = uow.knowledge.chunks_to_embed(task.job.id, limit=CHUNKS_AT_ONCE)
            if not waiting:
                return True
            vectors = self._embedder.embed_passages([chunk.text for chunk in waiting])
            found = {chunk.id: vector for chunk, vector in zip(waiting, vectors, strict=True)}
            left = self._save_vectors(task, found)
            if task.is_over:
                return left == 0

    def _save_vectors(self, task: _Task, vectors: Mapping[UUID, Sequence[float]]) -> int:
        """How many are left."""
        with self._open_unit_of_work(task.worker) as uow:
            self._hold(uow, task.job.id, task.claim)
            uow.knowledge.save_vectors(vectors)
            count = uow.knowledge.count_chunks(task.job.id)
            uow.knowledge.change_job(
                task.job.id,
                done=count.embedded,
                total=count.total,
                attempts=0,
                **self._renewed(),
            )
            uow.commit()
            return count.total - count.embedded

    # --- The end --------------------------------------------------------------------------

    def _finish(self, task: _Task) -> None:
        job = task.job

        def write(uow: UnitOfWork) -> None:
            """From here on these chunks count, and the earlier ones are gone."""
            problems = uow.knowledge.problem_pages(job.version_id)
            count = uow.knowledge.count_chunks(job.id)
            uow.knowledge.change_version(
                job.version_id,
                index_job_id=job.id,
                chunk_count=count.total,
                pages_not_read=len(problems.get(PageProblem.NOT_READ, ())),
                pages_without_text=len(problems.get(PageProblem.NO_TEXT, ())),
                pages_unreadable=len(problems.get(PageProblem.UNREADABLE_SIGNS, ())),
            )
            uow.knowledge.delete_chunks(job.version_id, except_of=[job.id])
            uow.knowledge.change_job(job.id, done=count.total, total=count.total)

        self._end(
            task.worker,
            task.event_id,
            job,
            task.claim,
            action="knowledge.version_prepared",
            write=write,
        )


def _index_of(uow: UnitOfWork, job: JobRecord) -> list[UUID]:
    current = uow.knowledge.lock_version(job.document_id, job.version_id).index_job_id
    return [] if current is None else [current]


def _read_page(page: Page) -> ReadPage:
    return ReadPage(number=page.number, text=page.text, problem=page_problem(page.text))


def _quality(pages: int, problems: Mapping[PageProblem, Sequence[int]]) -> TextQuality:
    return TextQuality(
        pages=pages,
        not_read=len(problems.get(PageProblem.NOT_READ, ())),
        without_text=len(problems.get(PageProblem.NO_TEXT, ())),
        unreadable=len(problems.get(PageProblem.UNREADABLE_SIGNS, ())),
    )
