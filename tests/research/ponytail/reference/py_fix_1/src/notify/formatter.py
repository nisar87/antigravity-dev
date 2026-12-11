from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class FormattedMessage:
    subject: str
    body: str


class Formatter(Protocol):
    def format(self, event: dict) -> FormattedMessage: ...


class PlainFormatter:
    def format(self, event: dict) -> FormattedMessage:
        return FormattedMessage(subject=str(event.get('title', 'Alert')), body=str(event.get('detail', '')))
