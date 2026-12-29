"""A connection to Redis whose loss does not end the worker (ADR 0016).

When the connection is lost, kombu 5.7 closes it and opens another one. A message that the worker
still holds belongs to the closed one. Whoever confirms it, or gives it back, makes the closed
channel ask for its address, and there is none any more. This ``AttributeError`` is no error that
Celery expects, so it ended the whole worker: in 6 of 120 cuts, while many short tasks were running.

A closed channel says "the connection is lost" here. Celery knows that everywhere, and goes on. The
message stays in Redis as not done and comes back after the visibility timeout.
"""

from typing import Any

from celery.app.amqp import AMQP
from kombu.connection import Connection
from kombu.transport import redis
from redis.exceptions import ConnectionError as ConnectionLostError


class _Channel(redis.Channel):
    def _connparams(self, asynchronous: bool = False) -> Any:
        if self.connection is None or self.connection.client is None:
            raise ConnectionLostError("this channel is closed")
        return super()._connparams(asynchronous=asynchronous)  # type: ignore[no-untyped-call]


class _Transport(redis.Transport):
    Channel = _Channel


class _Connection(Connection):
    def get_transport_cls(self) -> Any:
        found = super().get_transport_cls()  # type: ignore[no-untyped-call]
        # Others, for example the one in memory, stay as they are.
        return _Transport if found is redis.Transport else found


class KeepsGoingAmqp(AMQP):  # type: ignore[misc]
    Connection = _Connection
    BrokerConnection = _Connection
