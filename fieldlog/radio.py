from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Transmission:
    envelope: bytes
    rate: int = 1024

    @property
    def seconds(self):
        return Fraction(len(self.envelope), self.rate)

    def deliver(self, receiver, window):
        if self.seconds > window:
            raise BufferError('radio window exhausted')
        receiver.receive(self.envelope)
