from .station import Station


def survey(root, chained):
    with Station(root / 'ridge', 1) as ridge:
        opening = ridge.sheet()
        one = ridge.revise(opening, 7, (10, 16))
        basis = ridge.sheet() if chained else opening
        two = ridge.revise(basis, 7, (20, 29))
    with Station(root / 'valley', 2) as valley:
        valley.receive(two)
        relay = valley.revise(valley.sheet(), 7, (30, 41))
    return one, two, relay
