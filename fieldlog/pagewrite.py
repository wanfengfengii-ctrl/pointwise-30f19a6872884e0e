import os
from .frame import PAGE


def sync(stream):
    stream.flush()
    os.fsync(stream.fileno())


def put(stream, frame, kind, probe):
    if probe is None:
        stream.write(frame)
    else:
        cut = PAGE // 2
        stream.write(frame[:cut])
        sync(stream)
        probe(kind, cut)
        stream.write(frame[cut:])
    sync(stream)
