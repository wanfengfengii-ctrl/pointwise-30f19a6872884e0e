from types import MappingProxyType


class Sheet:
    def __init__(self, site, points):
        self.site = site
        self._points = MappingProxyType({k: tuple(v) for k, v in points.items()})

    def entries(self, point):
        return self._points.get(point, ())

    def rows(self, point):
        return [(*p.key, *p.curve.pair(), p.curve.amplitude) for p in self.entries(point)]
