import os
from . import frame
from .ledger import Ledger
from .pagewrite import put

TAG = b'FC01'


class Checkpoint:
    def __init__(self, root):
        self.path = root / 'survey.ckp'
        self.pending = root / 'survey.pending'

    def load(self):
        if not self.path.exists():
            return Ledger()
        with self.path.open('rb') as stream:
            body = frame.read(stream, TAG)
            if body is None or stream.read(1):
                raise OSError('invalid published checkpoint')
        return Ledger.restore(body)

    def stage(self, image, probe):
        with self.pending.open('wb') as stream:
            put(stream, frame.encode(TAG, image), 'compact', probe)

    def publish(self):
        os.replace(self.pending, self.path)
