import struct
import zlib

PAGE = 4096
HEADER = struct.Struct('>4sQI')


def extent(size):
    return ((HEADER.size + size + PAGE - 1) // PAGE) * PAGE


def encode(tag, body):
    header = HEADER.pack(tag, len(body), zlib.crc32(body))
    return header + body + bytes(extent(len(body)) - len(header) - len(body))


def read(stream, tag):
    header = stream.read(HEADER.size)
    if len(header) < HEADER.size:
        return None
    actual, length, checksum = HEADER.unpack(header)
    if actual != tag:
        raise OSError('unexpected media frame')
    rest = extent(length) - HEADER.size
    data = stream.read(rest)
    if len(data) != rest:
        return None
    body = data[:length]
    if zlib.crc32(body) != checksum:
        raise OSError('media checksum mismatch')
    return body
