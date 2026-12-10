import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from fieldlog import Station
from fieldlog import frame


class MediumTests(unittest.TestCase):
    def test_short_tail_then_append(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with Station(root, 5) as station:
                station.revise(station.sheet(), 1, (-1, 1))
            wal = root / 'receipts.wal'
            with wal.open('ab') as stream:
                stream.write(frame.encode(b'FR01', b'unfinished')[:2048])
            with Station(root, 5) as station:
                self.assertEqual(station.sheet().rows(1), [(5, 1, -1, 1, 2)])
                station.revise(station.sheet(), 2, (2, 6))
            with Station(root, 5) as station:
                self.assertEqual(station.sheet().rows(2), [(5, 2, 2, 6, 4)])

    def test_completed_compaction_keeps_concurrent_receipt(self):
        with TemporaryDirectory() as temp, Station(temp, 5) as station:
            station.revise(station.sheet(), 1, (3, 4))
            old = station.sheet()
            entered = threading.Event()
            release = threading.Event()
            errors = []

            def probe(kind, size):
                if kind == 'compact':
                    entered.set()
                    if not release.wait(30):
                        raise TimeoutError('checkpoint release')

            def compact():
                try:
                    station.compact()
                except Exception as error:
                    errors.append(error)

            station.probe = probe
            worker = threading.Thread(target=compact)
            worker.start()
            try:
                self.assertTrue(entered.wait(30))
                station.revise(old, 1, (-5, 5))
                self.assertEqual(station.sheet().rows(1), [(5, 2, -5, 5, 10)])
            finally:
                release.set()
                worker.join(30)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(old.rows(1), [(5, 1, 3, 4, 1)])
            with (Path(temp) / 'receipts.wal').open('rb') as stream:
                self.assertIsNotNone(frame.read(stream, b'FR01'))
        
    def test_station_binding_and_serial_after_compaction(self):
        with TemporaryDirectory() as temp:
            with Station(temp, 8) as station:
                station.revise(station.sheet(), 0, (0, 0))
                station.compact()
            with self.assertRaises(ValueError):
                Station(temp, 9)
            with Station(temp, 8) as station:
                station.revise(station.sheet(), 0, (0, -2))
                self.assertEqual(station.sheet().rows(0), [(8, 2, 0, -2, 2)])
