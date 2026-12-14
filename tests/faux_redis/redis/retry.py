"""Faux `redis.retry` : garde la politique demandée, pour que le test la vérifie."""


class Retry:
    def __init__(self, backoff, retries):
        self.backoff, self.retries = backoff, retries
