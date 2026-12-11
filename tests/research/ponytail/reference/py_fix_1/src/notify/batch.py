from src.notify.formatter import Formatter
from src.notify.transport import Transport


class BatchNotifier:
    def __init__(self, formatter: Formatter, transport: Transport) -> None:
        self._formatter = formatter
        self._transport = transport

    def flush(self, recipients: list[str], events: list[dict]) -> None:
        for r in recipients:
            for ev in events:
                msg = self._formatter.format(ev)
                self._transport.send(r, msg.subject, msg.body)
