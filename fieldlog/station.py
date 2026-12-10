from threading import Lock
from .checkpoint import Checkpoint
from .compaction import Compaction
from .directory import Directory
from .issue import issue
from .journal import Journal
from .parcel import Parcel


class Station:
    def __init__(self, root, site):
        self.directory = Directory(root, site)
        try:
            self.site = site
            self.writer = Lock()
            self.probe = None
            self.journal = Journal(self.directory.root)
            checkpoint = Checkpoint(self.directory.root)
            self.ledger = checkpoint.load()
            self.journal.recover(self.ledger)
            self.compaction = Compaction(checkpoint, self.journal)
        except BaseException:
            self.directory.close()
            raise

    def sheet(self):
        with self.writer:
            return self.ledger.sheet(self.site)

    def _confirm(self, parcel):
        position = self.ledger.position + 1
        self.journal.append(position, parcel, self.probe)
        self.ledger.apply(position, parcel)

    def revise(self, sheet, point, samples):
        with self.writer:
            serial = self.ledger.serials.next_at(self.site)
            parcel = issue(self.site, serial, sheet, point, samples)
            self._confirm(parcel)
            return parcel.wire()

    def receive(self, envelope):
        parcel = Parcel.read(envelope)
        with self.writer:
            self._confirm(parcel)

    def compact(self):
        self.compaction.run(self.ledger, self.writer, self.probe)

    def close(self):
        self.directory.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
