from threading import Lock


class Compaction:
    def __init__(self, checkpoint, journal):
        self.checkpoint = checkpoint
        self.journal = journal
        self.single = Lock()

    def run(self, ledger, writer, probe):
        with self.single:
            with writer:
                cut = ledger.position
                image = ledger.image()
            self.checkpoint.stage(image, probe)
            with writer:
                self.checkpoint.publish()
                self.journal.discard_through(cut)
