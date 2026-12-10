"""关站交接（freeze_export / export_page / release_export）的持久化层。

一次冻结把指定测点在某一时点的公开读单原样编码成一个不可变交接件：

* ``catalog.json`` 原子替换，登记完整交接号、测点数与交接件文件名；
* ``tickets/<id>.xhe`` 是带 CRC 帧的自描述快照，正文含每个测点的
  定长索引，翻页只定位并解码本页的至多 128 个测点；
* ``tickets/<id>.xhe.part`` 是写到一半的暂存件，重开时一律清扫；
* 页凭据是带目录密钥签名的不透明游标，内嵌交接号与起始序号，
  跨重开有效，错用交接号或篡改都会被拒绝。

存储格式是本工程自有格式；对外只暴露 Station 的三个方法与凭据字符串。
"""

import base64
import hashlib
import hmac
import json
import os
import struct
import threading
from pathlib import Path

from . import frame
from .identity import point_number
from .pagewrite import put

EXPORT_TAG = b'XE01'
BODY_MAGIC = b'XHB1'
CATALOG_NAME = 'catalog.json'
CATALOG_TMP = 'catalog.json.tmp'
TICKETS_DIR = 'tickets'
TICKET_SUFFIX = '.xhe'
PART_SUFFIX = '.xhe.part'
CURSOR_PREFIX = 'XE1-'
CATALOG_VERSION = 1

MAX_POINTS = 4096
MAX_LIMIT = 128
MIN_LIMIT = 1


class ExportError(ValueError):
    """页凭据或交接参数不合法。"""


def normalize_points(points):
    """校验并排序冻结测点，返回互异升序元组。"""
    try:
        raw = list(points)
    except TypeError as exc:
        raise ValueError('points must be an iterable of point numbers') from exc
    if len(raw) > MAX_POINTS:
        raise ValueError(f'points must contain at most {MAX_POINTS} distinct points')
    selected = []
    seen = set()
    for value in raw:
        point = point_number(value)
        if point in seen:
            raise ValueError(f'duplicate export point {point}')
        seen.add(point)
        selected.append(point)
    selected.sort()
    return tuple(selected)


def validate_limit(limit):
    if type(limit) is not int or not MIN_LIMIT <= limit <= MAX_LIMIT:
        raise ValueError(f'limit must be an integer in [{MIN_LIMIT}, {MAX_LIMIT}]')
    return limit


def _uvarint_encode(value):
    if value < 0:
        raise ValueError('unsigned varint requires non-negative value')
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _uvarint_decode(data, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ValueError('truncated varint')
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError('varint too long')


def _b64encode(raw):
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _b64decode(text):
    if not isinstance(text, str):
        raise ValueError('credential must be a string')
    padded = text + '=' * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode('ascii'))


def encode_body(selected, sheet):
    """把快照读单编码为交接正文（不含帧头）。

    布局：MAGIC(4) + count(u32) + count*offset(u64，相对正文起点)
    之后依次是记录：u32 载荷长度 + 载荷。载荷为
    point(uvarint) + 行数(uvarint) + 每行
    site(uvarint) + serial(uvarint) + first(i16be) + second(i16be)。
    振幅可由两个样点派生，不重复落盘。
    """
    body = bytearray(BODY_MAGIC)
    body += struct.pack('>I', len(selected))
    index_offset = len(body)
    body += b'\x00' * (8 * len(selected))
    offsets = []
    for point in selected:
        offsets.append(len(body))
        payload = bytearray()
        payload += _uvarint_encode(point)
        entries = sheet.entries(point)
        payload += _uvarint_encode(len(entries))
        for parcel in entries:
            site, serial = parcel.key
            payload += _uvarint_encode(site)
            payload += _uvarint_encode(serial)
            payload += struct.pack('>hh', parcel.curve.first, parcel.curve.second)
        body += struct.pack('>I', len(payload))
        body += payload
    for index, offset in enumerate(offsets):
        struct.pack_into('>Q', body, index_offset + 8 * index, offset)
    return bytes(body)


def decode_record(payload):
    pos = 0
    point, pos = _uvarint_decode(payload, pos)
    row_count, pos = _uvarint_decode(payload, pos)
    rows = []
    for _ in range(row_count):
        site, pos = _uvarint_decode(payload, pos)
        serial, pos = _uvarint_decode(payload, pos)
        first, second = struct.unpack_from('>hh', payload, pos)
        pos += 4
        rows.append((site, serial, first, second, abs(second - first)))
    if pos != len(payload):
        raise ValueError('trailing bytes in export record')
    return point, rows


def _fsync_directory(path):
    flags = os.O_RDONLY
    if hasattr(os, 'O_DIRECTORY'):
        flags |= os.O_DIRECTORY
    try:
        handle = os.open(str(path), flags)
    except OSError:
        return
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


class ExportStore:
    """交接目录的登记表、交接件读写、凭据签发与崩溃恢复。"""

    def __init__(self, root):
        self.root = Path(root)
        self.dir = self.root / 'exports'
        self.tickets_dir = self.dir / TICKETS_DIR
        self.catalog_path = self.dir / CATALOG_NAME
        self.catalog_tmp = self.dir / CATALOG_TMP
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tickets_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.catalog = self._load_or_create_catalog()
        self._recover()

    # ---- catalog -------------------------------------------------------

    def _load_or_create_catalog(self):
        if self.catalog_path.exists():
            try:
                catalog = json.loads(self.catalog_path.read_text('utf-8'))
            except (OSError, ValueError) as exc:
                raise OSError('invalid export catalog') from exc
            if (not isinstance(catalog, dict)
                    or catalog.get('version') != CATALOG_VERSION
                    or not isinstance(catalog.get('next_ticket'), int)
                    or not isinstance(catalog.get('secret'), str)
                    or not isinstance(catalog.get('tickets'), dict)):
                raise OSError('invalid export catalog')
            try:
                secret = _b64decode(catalog['secret'])
            except (ValueError, TypeError) as exc:
                raise OSError('invalid export catalog secret') from exc
            if len(secret) != hashlib.sha256().digest_size:
                raise OSError('invalid export catalog secret')
            catalog['_secret_bytes'] = secret
            return catalog
        secret = os.urandom(hashlib.sha256().digest_size)
        catalog = {
            'version': CATALOG_VERSION,
            'next_ticket': 1,
            'secret': _b64encode(secret),
            'tickets': {},
            '_secret_bytes': secret,
        }
        self._persist(catalog)
        return catalog

    def _persist(self, catalog=None):
        catalog = catalog or self.catalog
        public = {
            'version': catalog['version'],
            'next_ticket': catalog['next_ticket'],
            'secret': catalog['secret'],
            'tickets': catalog['tickets'],
        }
        data = json.dumps(public, separators=(',', ':'), sort_keys=True).encode('utf-8')
        with self.catalog_tmp.open('wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(self.catalog_tmp, self.catalog_path)
        _fsync_directory(self.dir)

    # ---- recovery ------------------------------------------------------

    def _frame_is_complete(self, path):
        try:
            with path.open('rb') as stream:
                body = frame.read(stream, EXPORT_TAG)
                if body is None or stream.read(1):
                    return False
            return body[:len(BODY_MAGIC)] == BODY_MAGIC
        except OSError:
            return False

    def _recover(self):
        """重开后只保留登记表中完整的交接，清扫一切半写/孤儿件。"""
        changed = False
        tickets = self.catalog['tickets']
        for key, entry in list(tickets.items()):
            path = self.tickets_dir / entry['file']
            if not self._frame_is_complete(path):
                tickets.pop(key, None)
                changed = True
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
        for child in list(self.tickets_dir.iterdir()):
            name = child.name
            if name.endswith(PART_SUFFIX):
                child.unlink()
                changed = True
            elif name.endswith(TICKET_SUFFIX):
                ticket_id = name[:-len(TICKET_SUFFIX)]
                if ticket_id not in tickets:
                    child.unlink()
                    changed = True
        if self.catalog_tmp.exists():
            self.catalog_tmp.unlink()
            changed = True
        if changed:
            with self._lock:
                self._persist()

    # ---- ticket lifecycle ----------------------------------------------

    def reserve(self):
        """分配一个交接号；号在提交登记前若进程被杀，重开后可复用。"""
        with self._lock:
            ticket = self.catalog['next_ticket']
            self.catalog['next_ticket'] = ticket + 1
            return ticket

    def write_artifact(self, ticket, body, probe):
        """写不可变交接件；probe 沿用 Station.probe 的 export 半写观察。"""
        framed = frame.encode(EXPORT_TAG, body)
        final = self.tickets_dir / f'{ticket}{TICKET_SUFFIX}'
        staging = self.tickets_dir / f'{ticket}{PART_SUFFIX}'
        with staging.open('wb') as stream:
            put(stream, framed, 'export', probe)
        os.replace(staging, final)
        _fsync_directory(self.tickets_dir)
        return final

    def commit(self, ticket, selected, body):
        with self._lock:
            entry = {
                'id': ticket,
                'count': len(selected),
                'file': f'{ticket}{TICKET_SUFFIX}',
                'body_bytes': len(body),
            }
            self.catalog['tickets'][str(ticket)] = entry
            self._persist()
            return entry

    def get(self, ticket):
        return self.catalog['tickets'].get(str(ticket))

    def release(self, ticket):
        with self._lock:
            key = str(ticket)
            entry = self.catalog['tickets'].pop(key, None)
            if entry is None:
                raise KeyError(ticket)
            self._persist()
        path = self.tickets_dir / entry['file']
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        _fsync_directory(self.tickets_dir)
        return entry

    # ---- paging --------------------------------------------------------

    def read_page(self, entry, start, limit):
        count = entry['count']
        take = min(limit, count - start)
        if take <= 0:
            return []
        path = self.tickets_dir / entry['file']
        with path.open('rb') as stream:
            header = stream.read(frame.HEADER.size)
            if len(header) != frame.HEADER.size:
                raise OSError('short export frame header')
            tag, _length, _checksum = frame.HEADER.unpack(header)
            if tag != EXPORT_TAG:
                raise OSError('unexpected export frame tag')
            body_start = frame.HEADER.size
            if stream.read(len(BODY_MAGIC)) != BODY_MAGIC:
                raise OSError('bad export body magic')
            count_blob = stream.read(4)
            if len(count_blob) != 4:
                raise OSError('short export body count')
            stored_count, = struct.unpack('>I', count_blob)
            if stored_count != count:
                raise OSError('export point count mismatch')
            stream.seek(body_start + len(BODY_MAGIC) + 4 + 8 * start)
            index_blob = stream.read(8 * take)
            if len(index_blob) != 8 * take:
                raise OSError('short export page index')
            offsets = struct.unpack('>' + 'Q' * take, index_blob)
            page = []
            for offset in offsets:
                stream.seek(body_start + offset)
                length_blob = stream.read(4)
                if len(length_blob) != 4:
                    raise OSError('short export record length')
                record_length, = struct.unpack('>I', length_blob)
                payload = stream.read(record_length)
                if len(payload) != record_length:
                    raise OSError('short export record payload')
                page.append(decode_record(payload))
        return page

    # ---- credentials ---------------------------------------------------

    def _sign(self, body):
        return hmac.new(self.catalog['_secret_bytes'], body, hashlib.sha256).digest()

    def new_cursor(self, ticket, index):
        payload = json.dumps([CATALOG_VERSION, ticket, index],
                             separators=(',', ':')).encode('ascii')
        return CURSOR_PREFIX + _b64encode(payload) + '.' + _b64encode(self._sign(payload))

    def cursor_index(self, token, ticket, count):
        if token is None:
            return 0
        if type(token) is not str or not token.startswith(CURSOR_PREFIX):
            raise ExportError('invalid export page credential')
        try:
            encoded_body, encoded_sig = token[len(CURSOR_PREFIX):].split('.', 1)
            body = _b64decode(encoded_body)
            signature = _b64decode(encoded_sig)
        except (ValueError, TypeError):
            raise ExportError('invalid export page credential') from None
        if not hmac.compare_digest(signature, self._sign(body)):
            raise ExportError('invalid export page credential')
        try:
            version, token_ticket, index = json.loads(body.decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            raise ExportError('invalid export page credential') from None
        if (version != CATALOG_VERSION
                or type(token_ticket) is not int
                or type(index) is not int):
            raise ExportError('invalid export page credential')
        if token_ticket != ticket:
            raise ExportError('credential belongs to another handover ticket')
        if index < 0 or index > count:
            raise ExportError('export page credential index out of range')
        return index
