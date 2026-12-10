import os
from . import frame, receipt
from .pagewrite import put, sync

TAG = b'FR01'


class Journal:
    def __init__(self, root):
        self.path = root / 'receipts.wal'
        self.path.touch(exist_ok=True)

    def append(self, position, parcel, probe):
        data = frame.encode(TAG, receipt.pack(position, parcel))
        with self.path.open('ab') as stream:
            put(stream, data, 'receipt', probe)

    def recover(self, ledger):
        with self.path.open('r+b') as stream:
            while True:
                start = stream.tell()
                body = frame.read(stream, TAG)
                if body is None:
                    if stream.tell() != start:
                        stream.truncate(start)
                        sync(stream)
                    return
                position, parcel = receipt.unpack(body)
                if position > ledger.position:
                    ledger.apply(position, parcel)

    def discard_through(self, position):
        pending = self.path.with_suffix('.new')
        with self.path.open('rb') as source, pending.open('wb') as output:
            while True:
                body = frame.read(source, TAG)
                if body is None:
                    break
                number, = receipt.POSITION.unpack_from(body)
                if number > position:
                    output.write(frame.encode(TAG, body))
            sync(output)
        os.replace(pending, self.path)
