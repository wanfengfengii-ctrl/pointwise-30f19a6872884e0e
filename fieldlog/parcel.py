import json
from dataclasses import dataclass
from .curve import Curve
from .identity import point_number, version


@dataclass(frozen=True)
class Parcel:
    point: int
    key: tuple
    curve: Curve
    parents: tuple

    def wire(self):
        fields = [self.point, *self.key, self.curve.pair(), self.parents]
        return json.dumps(fields, separators=(',', ':')).encode('ascii')

    @classmethod
    def read(cls, wire):
        point, site, serial, samples, parents = json.loads(wire)
        return cls(point_number(point), version((site, serial)), Curve(*samples),
                   tuple(version(item) for item in parents))
