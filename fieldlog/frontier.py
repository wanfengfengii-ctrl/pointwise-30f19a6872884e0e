from .parcel import Parcel


class PointState:
    def __init__(self):
        self.live = {}
        self.floor = {}

    def accept(self, parcel):
        site, number = parcel.key
        if number <= self.floor.get(site, 0) or parcel.key in self.live:
            return
        for source, end in parcel.parents:
            self.floor[source] = max(end, self.floor.get(source, 0))
        for key in tuple(self.live):
            source, index = key
            if index <= self.floor.get(source, 0):
                del self.live[key]
        self.live[parcel.key] = parcel

    def ordered(self):
        return tuple(self.live[key] for key in sorted(self.live))

    def dump(self):
        return [sorted(self.floor.items()), [p.wire().hex() for p in self.ordered()]]

    @classmethod
    def load(cls, fields):
        floor, records = fields
        state = cls()
        state.floor = dict(floor)
        for record in records:
            parcel = Parcel.read(bytes.fromhex(record))
            state.live[parcel.key] = parcel
        return state
