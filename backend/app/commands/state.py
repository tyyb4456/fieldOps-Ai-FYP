"""``python -m app.commands state``: how the background work is (ADR 0016).

For people, and with ``--json`` for programs. Only numbers, times and names of our own things: no
IDs, and nothing about a person or an organization.
"""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from app.application.background_state import Alert, Facts, Level, alerts, level_of, spoken
from app.config import Settings
from app.infrastructure.background_state import look
from app.workers.watched import expected_work

# 1 and 2 are left for a command that did not work itself: Python and argparse use them.
EXIT_CODES = {Level.OK: 0, Level.WARNING: 3, Level.CRITICAL: 4}
GUIDE = "guides/when-something-is-wrong.md"


def _plain(value: Any) -> Any:
    if isinstance(value, timedelta):
        return round(value.total_seconds())
    if isinstance(value, dict):
        return {str(name): _plain(one) for name, one in value.items()}
    if isinstance(value, set | frozenset):
        return sorted(value)
    if isinstance(value, list | tuple):
        return [_plain(one) for one in value]
    return value


def as_json(facts: Facts, found: tuple[Alert, ...]) -> str:
    """Times are in seconds. null: never seen."""
    return json.dumps(
        {
            "status": level_of(found),
            "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "alerts": [asdict(alert) for alert in found],
            "facts": _plain(asdict(facts)),
        },
        indent=2,
    )


def as_text(facts: Facts, found: tuple[Alert, ...]) -> str:
    lines = [f"State: {level_of(found).value}"]
    for alert in found:
        lines.append(f"  {alert.level.value.upper():<9} {alert.code.value}: {alert.text}")
    if found:
        lines.append(f"What to do first: {GUIDE}")
    if not facts.database:
        return "\n".join(lines)
    lines += ["", "Last seen:"]
    seen = {"API": facts.api, "dispatcher": facts.dispatcher, "beat": facts.beat}
    seen |= {f"worker for {queue}": age for queue, age in facts.queues.items()}
    if facts.has_scanner:
        seen["virus scanner"] = facts.scanner
    if facts.has_backups:
        seen["data in a backup"] = facts.backup
        seen["restore as a test"] = facts.restore_test
    lines += [
        f"  {name:<27}{spoken(age)}{'' if age is None else ' ago'}" for name, age in seen.items()
    ]
    lines += ["", "Now:"]
    if facts.requests.counted_long:
        lines.append(
            f"  {'requests in 10 minutes':<27}{facts.requests.counted_long},"
            f" {facts.requests.slow} of them slow"
        )
        lines.append(f"  {'errors in 5 minutes':<27}{facts.requests.failed}")
    for name, disk in facts.disks.items():
        free = f"{disk.free / 1e9:.0f} of {disk.total / 1e9:.0f} GB"
        lines.append(f"  {f'free, disk with {name}':<27}{free}")
    if facts.certificate_days is not None:
        lines.append(f"  {'certificate':<27}{facts.certificate_days} more days")
    lines += ["", "Waiting:"]
    if facts.events is not None:
        lines.append(
            f"  {'events to send':<27}{facts.events.count}, the oldest for"
            f" {spoken(facts.events.oldest)}"
        )
    for work, one in facts.hanging.items():
        lines.append(
            f"  {work.replace('_', ' '):<27}{one.count}, the oldest for {spoken(one.oldest)}"
        )
    lines += [f"  {name}: {count}" for name, count in facts.waits.items() if count]
    if lines[-1] == "Waiting:":
        lines.append("  nothing")
    if facts.switched_off:
        lines += ["", f"Switched off: {', '.join(facts.switched_off)}"]
    return "\n".join(lines)


def show_state(settings: Settings, *, for_programs: bool) -> int:
    """Returns the exit code."""
    facts = look(settings, expected_work())
    found = alerts(facts)
    print(as_json(facts, found) if for_programs else as_text(facts, found))
    return EXIT_CODES[level_of(found)]
