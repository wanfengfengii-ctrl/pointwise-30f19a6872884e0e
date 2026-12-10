import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from .crashlab import interrupt
from .fieldwork import survey
from .station import Station

ONE = (1, 1, 10, 16, 6)
RELAY = (2, 1, 30, 41, 11)


def show(value):
    return json.dumps(value, separators=(',', ':'))


def scenario(root, chained, cut):
    name = 'chain' if chained else 'fork'
    packets = survey(root, chained)
    one, two, relay = packets
    directory = root / 'camp'
    (size, old, live), sig = interrupt(directory, packets, cut)
    label = f'case={name} cut={cut}'
    print(f'{label} synced={size} signal={sig}', flush=True)
    print(f'{label} old={show(old)} live={show(live)}')
    with Station(directory, 3) as camp:
        reopened = camp.sheet().rows(7)
        print(f'{label} reopened={show(reopened)}')
        camp.receive(two)
        camp.receive(relay)
        after_late = camp.sheet().rows(7)
        camp.receive(one)
        camp.compact()
    with Station(directory, 3) as camp:
        continued = camp.sheet().rows(7)
    print(f'{label} after_late={show(after_late)} continued={show(continued)}')
    final = [RELAY] if chained else [ONE, RELAY]
    at_cut = [RELAY] if cut == 'receipt' else final
    expected_live = None if cut == 'receipt' else at_cut
    ok = (size == 2048 and old == [RELAY] and live == expected_live
          and reopened == at_cut and after_late == at_cut and continued == final)
    missing = not chained and cut == 'compact' and reopened == [RELAY]
    return ok, missing


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        results = []
        for index, (chained, cut) in enumerate(((False, 'receipt'), (False, 'compact'), (True, 'compact'))):
            results.append(scenario(Path(temp) / str(index), chained, cut))
    if args.check and any(missing for _, missing in results):
        print('MISSING_INDEPENDENT_REVISION')
        return 1
    if args.check and not all(ok for ok, _ in results):
        print('REVISION_READBACK_MISMATCH')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
