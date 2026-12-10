import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from fieldlog import Station
from fieldlog.fieldwork import survey


class SurveyTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)

    def test_samples_and_retained_sheet(self):
        with Station(self.root, 4) as station:
            empty = station.sheet()
            self.assertEqual(empty.rows(7), [])
            station.revise(empty, 7, (-32768, 32767))
            first = station.sheet()
            station.revise(first, 7, (6, 6))
            station.compact()
            self.assertEqual(first.rows(7), [(4, 1, -32768, 32767, 65535)])
            self.assertEqual(station.sheet().rows(7), [(4, 2, 6, 6, 0)])
            self.assertEqual(empty.rows(7), [])

    def test_relay_with_all_predecessors(self):
        one, two, relay = survey(self.root, True)
        with Station(self.root / 'camp', 3) as camp:
            for packet in (one, two, relay, relay):
                camp.receive(packet)
            self.assertEqual(camp.sheet().rows(7), [(2, 1, 30, 41, 11)])
            camp.compact()
        with Station(self.root / 'camp', 3) as camp:
            camp.receive(two)
            self.assertEqual(camp.sheet().rows(7), [(2, 1, 30, 41, 11)])

    def test_old_basis_at_owner(self):
        with Station(self.root, 1) as station:
            opening = station.sheet()
            station.revise(opening, 7, (1, 9))
            station.revise(opening, 8, (4, 4))
            station.revise(opening, 7, (3, -3))
            self.assertEqual(station.sheet().rows(7), [(1, 1, 1, 9, 8), (1, 3, 3, -3, 6)])
            station.revise(station.sheet(), 7, (1, 1))
            self.assertEqual(station.sheet().rows(7), [(1, 4, 1, 1, 0)])
            self.assertEqual(station.sheet().rows(8), [(1, 2, 4, 4, 0)])
