class Serials:
    def __init__(self, pairs=()):
        self._last = dict(pairs)

    def observe(self, key):
        site, serial = key
        self._last[site] = max(self._last.get(site, 0), serial)

    def next_at(self, site):
        return self._last.get(site, 0) + 1

    def dump(self):
        return sorted(self._last.items())
