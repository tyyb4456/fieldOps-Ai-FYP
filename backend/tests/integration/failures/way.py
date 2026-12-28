"""The way of one complaint, from the report to "it is fixed", over HTTP.

Five people do what they do in the web app. Each waits until it is their turn, and sends a request
again when the server has a problem, with the same key. So the way ends, whatever breaks meanwhile.
"""

import random
import time
from dataclasses import dataclass, field
from typing import Any

from tests.images import photo
from tests.integration.failures.house import House, Person

ADMIN = "demo.admin@example.test"
CUSTOMERS = ("demo.farah@example.test", "demo.hana@example.test")
PHOTO = ("photo.jpg", photo(size=(800, 600)), "image/jpeg")


@dataclass
class Way:
    house: House
    number: int
    seconds: float = 300
    complaint_id: str = ""
    photo_id: str = ""
    people: list[Person] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.admin = self.house.person(ADMIN)
        self.customer = self.house.person(CUSTOMERS[self.number % len(CUSTOMERS)])
        self.words = f"Machine {self.number} is loud and then stops."
        self.end = time.monotonic() + self.seconds

    @property
    def path(self) -> str:
        return f"/complaints/{self.complaint_id}"

    def _until(self, person: Person, path: str, check: Any, what: str) -> Any:
        while True:
            found = check(person.get(path))
            if found:
                return found
            assert time.monotonic() < self.end, f"{self.words} {what}\n{self._where_it_is()}"
            # Not all of them in the same moment.
            time.sleep(0.2 + random.random() * 0.3)  # noqa: S311 - not for a secret

    def _where_it_is(self) -> str:
        return str(
            self.house.sql(
                "SELECT c.status, r.execution_status, r.current_stage, r.waiting_for,"
                " r.last_error_code, r.recover_count FROM complaints c"
                " LEFT JOIN workflow_runs r ON r.complaint_id = c.id WHERE c.id = :id",
                id=self.complaint_id,
            )
        )

    def _review(self, kind: str) -> tuple[str, dict[str, Any]]:
        def mine(complaint: dict[str, Any]) -> str | None:
            waiting = complaint["pending_reviews"]
            return next((one["review_id"] for one in waiting if one["type"] == kind), None)

        review_id = self._until(self.admin, self.path, mine, f"waits for {kind}")
        return f"/reviews/{review_id}", self.admin.get(f"/reviews/{review_id}")

    def _decide(self, kind: str, address: str = "decision", **body: object) -> None:
        path, review = self._review(kind)
        body["expected_version"] = review["version"]
        answer = self.admin.until_answered(f"{path}/{address}", body)
        assert answer.status_code == 200, answer.text

    def report(self) -> None:
        body = {"description": self.words, "confirm_not_duplicate": True}
        self.complaint_id = self.customer.send("/complaints", body)["complaint_id"]
        self.photo_id = self.customer.send(f"{self.path}/files", file=PHOTO)["id"]

    def assign(self) -> None:
        self._decide("complaint_review", decision="approve")
        self._review("assignment_review")
        found = self.admin.get(f"{self.path}/technician-recommendations")
        possible = found["technicians"]["eligible"]
        self.technician_id = possible[self.number % len(possible)]["technician_id"]
        self._decide(
            "assignment_review",
            "assignment-decision",
            decision="approve",
            technician_id=self.technician_id,
        )
        details = self.admin.get(f"/admin/technicians/{self.technician_id}")
        self.technician = self.house.person(details["email"])

    def work(self) -> None:
        orders = self._until(
            self.admin, self.path, lambda complaint: complaint["work_orders"], "gets a job"
        )
        job = f"/work-orders/{orders[-1]['work_order_id']}"
        ready = self._until(
            self.technician,
            job,
            lambda one: one if one["status"] == "assigned" else None,
            "can be started",
        )
        self.technician.send(f"{job}/start", {"expected_version": ready["version"]})
        report = {
            "work_performed": ["Cleaned the line."],
            "observations": ["It drains."],
            "parts_used": [],
            "outcome": "fixed",
            "expected_version": self.technician.get(job)["version"],
        }
        self.technician.send(f"{job}/completion", report)
        self._decide("report_review", decision="approve")

    def confirm(self) -> None:
        version = self._until(
            self.customer,
            self.path,
            lambda one: one["version"] if one["status"] == "awaiting_customer_confirmation" else 0,
            "waits for the customer",
        )
        body = {"outcome": "fixed", "expected_version": version}
        self.customer.send(f"{self.path}/resolution", body)

    def refuse(self) -> None:
        """The admin says no, and the customer gets an email about it."""
        self._decide("complaint_review", decision="reject", comment="We do not repair this.")

    def whole(self) -> None:
        self.report()
        self.assign()
        self.work()
        self.confirm()
