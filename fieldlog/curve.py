from dataclasses import dataclass


@dataclass(frozen=True)
class Curve:
    first: int
    second: int

    def __post_init__(self):
        for sample in (self.first, self.second):
            if type(sample) is not int or not -32768 <= sample <= 32767:
                raise ValueError('sample outside signed 16-bit range')

    def pair(self):
        return self.first, self.second

    @property
    def amplitude(self):
        return abs(self.second - self.first)
