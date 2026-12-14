"""Exceptions du faux redis : mêmes noms et même hiérarchie que redis-py."""


class RedisError(Exception):
    pass


class ConnectionError(RedisError):  # noqa: A001 (même nom que redis-py)
    pass


class TimeoutError(RedisError):  # noqa: A001
    pass


class AuthenticationError(ConnectionError):
    pass


class ResponseError(RedisError):
    pass


class NoPermissionError(ResponseError):
    pass
