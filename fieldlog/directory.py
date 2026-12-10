import os
from pathlib import Path
from .identity import positive
from .lease import Lease


class Directory:
    def __init__(self, root, site):
        positive(site)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lease = Lease(self.root / 'writer.lock')
        try:
            self._bind(site)
        except BaseException:
            self.close()
            raise

    def _bind(self, site):
        label = self.root / 'station'
        if label.exists():
            if int(label.read_text('ascii')) != site:
                raise ValueError('station identity mismatch')
        else:
            pending = label.with_suffix('.new')
            with pending.open('w', encoding='ascii') as output:
                output.write(str(site))
                output.flush()
                os.fsync(output.fileno())
            os.replace(pending, label)

    def close(self):
        self.lease.close()
