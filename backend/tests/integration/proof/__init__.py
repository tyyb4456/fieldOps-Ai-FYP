"""Spike A's scenarios as permanent tests on the real graph (Phase 7, Part D; Doc 06 §13.1), and
the emails (scenario 15, ADR 0015, Part E).

Marker ``proof``: they start real worker and dispatcher processes, so they are not part of the
normal integration run. ``uv run pytest -m proof`` runs them; CI runs them on Ubuntu with the
``solo`` and the ``prefork`` pool.
"""
