"""Nothing is sent to LangSmith (ADR 0010, decision 7).

LangChain brings the LangSmith client with it, and one variable in the environment would switch it
on. Then whole conversations would leave the server. Until the masking of Doc 11 §16.6 exists,
this switches it off, whatever the environment says.
"""

import langsmith


def turn_tracing_off() -> None:
    """For the whole process and all its threads. Safe to call more than once."""
    langsmith.configure(enabled=False)
