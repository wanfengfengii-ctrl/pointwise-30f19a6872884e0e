import json
from .frontier import PointState
from .serials import Serials
from .sheet import Sheet


class Ledger:
    def __init__(self):
        self.position = 0
        self.serials = Serials()
        self.points = {}

    def apply(self, position, parcel):
        if position != self.position + 1:
            raise OSError('nonconsecutive receipt')
        if parcel.point not in self.points:
            self.points[parcel.point] = PointState()
        self.points[parcel.point].accept(parcel)
        self.serials.observe(parcel.key)
        self.position = position

    def sheet(self, site):
        return Sheet(site, {point: state.ordered() for point, state in self.points.items()})

    def image(self):
        points = [[point, state.dump()] for point, state in sorted(self.points.items())]
        return json.dumps([self.position, self.serials.dump(), points], separators=(',', ':')).encode()

    @classmethod
    def restore(cls, data):
        position, serials, points = json.loads(data)
        ledger = cls()
        ledger.position = position
        ledger.serials = Serials(serials)
        ledger.points = {point: PointState.load(state) for point, state in points}
        return ledger
