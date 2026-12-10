from pathlib import Path
from tempfile import TemporaryDirectory
from .radio import Transmission
from .station import Station


def measure(root):
    with Station(root / 'ridge', 1) as ridge:
        opening = ridge.sheet()
        separate = ridge.revise(opening, 7, (10, 16))
        start = ridge.revise(opening, 7, (20, 29))
    with Station(root / 'valley', 2) as valley:
        valley.receive(start)
        for number in range(1, 8193):
            last = valley.revise(valley.sheet(), 7, (-number, number))
            if number % 512 == 0:
                valley.compact()
    transmission = Transmission(last)
    print(f'revisions=8192 bytes={len(last)} radio_seconds={transmission.seconds}', flush=True)
    if transmission.seconds > 4:
        return False
    with Station(root / 'first-contact', 3) as camp:
        transmission.deliver(camp, 4)
        camp.receive(separate)
        camp.compact()
    with Station(root / 'first-contact', 3) as camp:
        camp.receive(start)
        camp.receive(last)
        rows = camp.sheet().rows(7)
        print(f'first_contact={rows}')
    return rows == [(1, 1, 10, 16, 6), (2, 8192, -8192, 8192, 16384)]


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        raise SystemExit(0 if measure(Path(temp)) else 1)
