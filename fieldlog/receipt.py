import struct
from .parcel import Parcel

POSITION = struct.Struct('>Q')


def pack(position, parcel):
    return POSITION.pack(position) + parcel.wire()


def unpack(body):
    position, = POSITION.unpack_from(body)
    return position, Parcel.read(body[POSITION.size:])
