from threading import Lock
from .checkpoint import Checkpoint
from .compaction import Compaction
from .directory import Directory
from .exports import ExportStore, encode_body, normalize_points, validate_limit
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
            self.exports = ExportStore(self.directory.root)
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

    def freeze_export(self, points):
        """冻结指定测点在当前读单上的一个时点，返回可跨重开使用的交接号。

        快照编码在 writer 临界区内完成；交接件的介质写入（含 probe 的
        export 半写观察）在锁外进行，因此冻结期间仍可收卷与整理。
        """
        selected = normalize_points(points)
        with self.writer:
            snapshot = self.ledger.sheet(self.site)
            ticket = self.exports.reserve()
            body = encode_body(selected, snapshot)
        self.exports.write_artifact(ticket, body, self.probe)
        self.exports.commit(ticket, selected, body)
        return ticket

    def export_page(self, ticket, after, limit):
        """取交接号下按测点升序的一页，返回 (测点行列表, 下一页凭据)。

        ``after=None`` 取首页；否则传入上一页返回的凭据。没有后续页时
        凭据为 None。同一凭据与同一 limit 可反复取回同一页。
        """
        validate_limit(limit)
        entry = self.exports.get(ticket)
        if entry is None:
            raise KeyError(ticket)
        start = self.exports.cursor_index(after, entry['id'], entry['count'])
        with self.writer:
            entry = self.exports.get(ticket)
            if entry is None:
                raise KeyError(ticket)
            page = self.exports.read_page(entry, start, limit)
            next_index = start + len(page)
            if next_index < entry['count']:
                credential = self.exports.new_cursor(entry['id'], next_index)
            else:
                credential = None
        return page, credential

    def release_export(self, ticket):
        """确认释放交接号；之后该号及其凭据均不可用，其他交接不受影响。"""
        with self.writer:
            self.exports.release(ticket)

    def close(self):
        self.directory.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
