from src.notify.formatter import Formatter
from src.notify.transport import Transport


class Dispatcher:
    def __init__(self, formatter: Formatter, transport: Transport) -> None:
        self._formatter = formatter
        self._transport = transport

    def notify(self, recipient: str, event: dict) -> None:
        msg = self._formatter.format(event)
        self._transport.send(recipient, msg.subject, msg.body)
