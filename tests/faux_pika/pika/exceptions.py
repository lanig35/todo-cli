"""Exceptions du faux pika : mêmes noms et même hiérarchie que celles du vrai, pour la partie que todo utilise."""


class AMQPError(Exception):
    pass


class AMQPConnectionError(AMQPError):
    pass


class IncompatibleProtocolError(AMQPConnectionError):
    pass


class ProbableAuthenticationError(AMQPConnectionError):
    pass


class ProbableAccessDeniedError(AMQPConnectionError):
    pass


class ConnectionWrongStateError(AMQPConnectionError):
    pass


class AMQPChannelError(AMQPError):
    pass


class ChannelWrongStateError(AMQPChannelError):
    pass


class ChannelClosed(AMQPChannelError):
    def __init__(self, reply_code, reply_text):
        super().__init__(int(reply_code), str(reply_text))

    @property
    def reply_code(self):
        return self.args[0]

    @property
    def reply_text(self):
        return self.args[1]


class ChannelClosedByBroker(ChannelClosed):
    pass


class StreamLostError(AMQPConnectionError):
    pass


class NackError(AMQPChannelError):
    pass


class UnroutableError(AMQPChannelError):
    pass
