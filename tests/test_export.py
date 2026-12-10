import threading
import tracemalloc
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fieldlog import Station
from fieldlog.handover import interrupt_freeze, walk_pages


def build_points(station, point_count, curves=4, base=None):
    blank = base if base is not None else station.sheet()
    for point in range(point_count):
        for curve in range(curves):
            station.revise(blank, point,
                           (point * 13 + curve * 7 - point_count,
                            point * 17 + curve * 3 - point_count))
    return blank


class ExportPagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_ordered_pages_empty_points_and_row_shape(self):
        with Station(self.root, 1) as station:
            build_points(station, 10, curves=4)
            ticket = station.freeze_export([9, 0, 5, 2, 77])
            page, credential = station.export_page(ticket, None, 3)
            self.assertEqual([point for point, _ in page], [0, 2, 5])
            self.assertIsInstance(credential, str)
            first_point, first_rows = page[0]
            self.assertEqual(first_point, 0)
            self.assertEqual(len(first_rows), 4)
            self.assertEqual(len(first_rows[0]), 5)
            live = station.sheet()
            for point, rows in page:
                self.assertEqual(rows, live.rows(point))

            page2, credential2 = station.export_page(ticket, credential, 3)
            self.assertEqual([point for point, _ in page2], [9, 77])
            self.assertIsNone(credential2)
            empty = dict(page2)[77]
            self.assertEqual(empty, [])

            # 同一凭据 + 同一页长反复取回同一页
            again, _ = station.export_page(ticket, credential, 3)
            self.assertEqual(again, page2)
            again2, _ = station.export_page(ticket, credential, 3)
            self.assertEqual(again2, page2)

    def test_walk_all_pages_with_credentials(self):
        with Station(self.root, 2) as station:
            build_points(station, 20, curves=3)
            ticket = station.freeze_export(list(range(20)))
            items, pages, chain = walk_pages(station, ticket, 5)
            self.assertEqual([p for p, _ in items], list(range(20)))
            self.assertEqual(pages, 4)
            self.assertEqual(len(chain), 3)
            live = station.sheet()
            for point, rows in items:
                self.assertEqual(rows, live.rows(point))
            # 最后一个凭据指向末页起点，取完后凭据为 None
            tail, next_cred = station.export_page(ticket, chain[-1], 5)
            self.assertEqual([p for p, _ in tail], [15, 16, 17, 18, 19])
            self.assertIsNone(next_cred)

    def test_accepts_tuple_set_and_generator(self):
        with Station(self.root, 1) as station:
            build_points(station, 3, curves=1)
            cases = [((0, 1), [0, 1]), ({0, 2}, [0, 2]),
                     ((p for p in (1, 2)), [1, 2])]
            for points, expected in cases:
                ticket = station.freeze_export(points)
                page, cred = station.export_page(ticket, None, 128)
                self.assertEqual([p for p, _ in page], expected)
                self.assertIsNone(cred)

    def test_probe_marks_export_half_write(self):
        with Station(self.root, 1) as station:
            build_points(station, 1, curves=1)
            events = []

            def probe(kind, size):
                events.append((kind, size))

            station.probe = probe
            ticket = station.freeze_export([0])
            station.probe = None
            self.assertEqual(ticket, 1)
            self.assertIn(('export', 2048), events)


class ExportValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        with Station(self.root, 1) as station:
            build_points(station, 4, curves=2)
            self.ticket = station.freeze_export([0, 1, 2, 3])
            self.other = station.freeze_export([0])

    def test_bad_points(self):
        with Station(self.root, 1) as station:
            bad_inputs = [
                [0, 0],                 # 互异要求
                [1, 1, 2],              # 重复
                list(range(4097)),      # 超过 4096
                [-1],                   # 非法测点号
                [1.0],                  # 非严格 int
                [True],                 # bool 不算 int
                ['7'],                  # 字符串
                None,                   # 不可迭代
                123,                    # 不可迭代
            ]
            for points in bad_inputs:
                with self.assertRaises(ValueError, msg=f'points={points!r}'):
                    station.freeze_export(points)

    def test_point_limit_boundary_4096(self):
        with Station(self.root, 1) as station:
            points = list(range(4096))
            ticket = station.freeze_export(points)
            page, cred = station.export_page(ticket, None, 128)
            self.assertEqual(len(page), 128)
            self.assertIsInstance(cred, str)

    def test_bad_limit(self):
        with Station(self.root, 1) as station:
            for limit in (0, -1, 129, 1000, 1.0, 4.0, True, False, '8', None):
                with self.assertRaises(ValueError, msg=f'limit={limit!r}'):
                    station.export_page(self.ticket, None, limit)

    def test_bad_credentials(self):
        with Station(self.root, 1) as station:
            good_page, good_cred = station.export_page(self.other, None, 1)
            self.assertEqual(len(good_page), 1)
            self.assertIsNone(good_cred)  # 单点首页即末页，没有可跨票使用的凭据
            _, cross_cred = station.export_page(self.ticket, None, 1)
            self.assertIsNotNone(cross_cred)
            for after in ('garbage', 'XE1-abc', 123, 1.5, b'XE1-x', [], {}):
                with self.assertRaises(ValueError, msg=f'after={after!r}'):
                    station.export_page(self.ticket, after, 4)
            # 另一交接号的凭据必须拒绝
            with self.assertRaises(ValueError):
                station.export_page(self.other, cross_cred, 4)
            # 篡改签名
            tampered = cross_cred[:-2] + ('AA' if not cross_cred.endswith('AA') else 'BB')
            with self.assertRaises(ValueError):
                station.export_page(self.ticket, tampered, 4)

    def test_unknown_ticket_is_keyerror(self):
        with Station(self.root, 1) as station:
            with self.assertRaises(KeyError):
                station.export_page(404, None, 8)
            with self.assertRaises(KeyError):
                station.release_export(404)


class ExportPersistenceAndReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_old_credentials_work_after_reopen(self):
        with Station(self.root, 1) as station:
            build_points(station, 12, curves=4)
            ticket = station.freeze_export(list(range(12)))
            page0, cred = station.export_page(ticket, None, 4)
            page1, _ = station.export_page(ticket, cred, 4)
            # cred2 指向末段（第 8 点）起点
            _, cred2 = station.export_page(ticket, cred, 4)
            tail, tail_cred = station.export_page(ticket, cred2, 4)
            self.assertIsNone(tail_cred)
        with Station(self.root, 1) as reopened:
            self.assertEqual(reopened.export_page(ticket, None, 4)[0], page0)
            self.assertEqual(reopened.export_page(ticket, cred, 4)[0], page1)
            self.assertEqual(reopened.export_page(ticket, cred2, 4)[0], tail)
            # 重开后凭据仍可重复
            again, _ = reopened.export_page(ticket, cred2, 4)
            self.assertEqual(again, tail)

    def test_release_is_durable_and_isolates_other_tickets(self):
        with Station(self.root, 1) as station:
            build_points(station, 6, curves=2)
            first = station.freeze_export([0, 1])
            second = station.freeze_export([0, 1, 2])
            _, cred_second = station.export_page(second, None, 2)
            station.release_export(first)
            with self.assertRaises(KeyError):
                station.export_page(first, None, 4)
            with self.assertRaises(KeyError):
                station.release_export(first)
            page, credential = station.export_page(second, cred_second, 2)
            self.assertEqual([p for p, _ in page], [2])
            self.assertIsNone(credential)
        with Station(self.root, 1) as reopened:
            with self.assertRaises(KeyError):
                reopened.export_page(first, None, 4)
            page, _ = reopened.export_page(second, cred_second, 2)
            self.assertEqual([p for p, _ in page], [2])
            # 目录里只剩 second 的交接件
            names = sorted(p.name for p in (self.root / 'exports' / 'tickets').iterdir())
            self.assertEqual(names, ['2.xhe'])

    def test_crash_mid_export_keeps_only_complete(self):
        with Station(self.root, 1) as station:
            build_points(station, 8, curves=4)
            good = station.freeze_export(list(range(8)))
            page0, old_cred = station.export_page(good, None, 3)
            old_page, _ = station.export_page(good, old_cred, 3)
            expected_rows = station.sheet().rows(0)
        # 子进程在 export 第一页半写同步后被强停
        sample, sig = interrupt_freeze(self.root, list(range(20)), site=1)
        self.assertEqual(sample, {'kind': 'export', 'size': 2048})
        self.assertEqual(sig, 9)
        with Station(self.root, 1) as reopened:
            # 已返回交接号的旧凭据读回原页
            self.assertEqual(reopened.export_page(good, None, 3)[0], page0)
            self.assertEqual(reopened.export_page(good, old_cred, 3)[0], old_page)
            # 原收卷结果照旧
            self.assertEqual(reopened.sheet().rows(0), expected_rows)
            # 半写件被清扫，只留完整交接
            names = sorted(p.name for p in (self.root / 'exports' / 'tickets').iterdir())
            self.assertEqual(names, ['1.xhe'])
            self.assertEqual(list((self.root / 'exports').rglob('*.part')), [])
            # 被丢弃的半写号可重新分配，新交接完整可读
            new_ticket = reopened.freeze_export([0, 1])
            self.assertEqual(new_ticket, 2)
            page, cred = reopened.export_page(new_ticket, None, 128)
            self.assertEqual([p for p, _ in page], [0, 1])
            self.assertIsNone(cred)


class ExportSnapshotConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_pages_come_from_one_timepoint_while_collecting(self):
        with Station(self.root, 1) as station:
            build_points(station, 6, curves=2)
            before = station.sheet()
            expected = {p: before.rows(p) for p in range(1, 7)}

            entered = threading.Event()
            release = threading.Event()

            def probe(kind, size):
                if kind == 'export':
                    entered.set()
                    release.wait(30)

            station.probe = probe
            outcome = {}

            def freeze():
                try:
                    outcome['ticket'] = station.freeze_export([1, 2, 3, 4, 5, 6])
                except BaseException as exc:  # noqa: BLE001
                    outcome['error'] = exc

            worker = threading.Thread(target=freeze)
            worker.start()
            self.assertTrue(entered.wait(30))
            # 半写期间继续收卷与整理
            station.revise(station.sheet(), 1, (7, -7))
            station.compact()
            self.assertNotEqual(station.sheet().rows(1), expected[1])
            release.set()
            worker.join(30)
            self.assertFalse(worker.is_alive())
            self.assertNotIn('error', outcome)
            station.probe = None

            items, _, _ = walk_pages(station, outcome['ticket'], 2)
            by_point = dict(items)
            self.assertEqual([p for p, _ in items], [1, 2, 3, 4, 5, 6])
            for point in range(1, 7):
                self.assertEqual(by_point[point], expected[point])

    def test_concurrent_page_reads_are_stable(self):
        with Station(self.root, 1) as station:
            build_points(station, 40, curves=4)
            ticket = station.freeze_export(list(range(40)))
            expected, _, _ = walk_pages(station, ticket, 7)
            errors = []

            def reader():
                try:
                    for _ in range(5):
                        items, _, _ = walk_pages(station, ticket, 7)
                        if items != expected:
                            errors.append('page mismatch')
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=reader) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            self.assertEqual(errors, [])
            self.assertFalse(any(thread.is_alive() for thread in threads))


class ExportHeapTests(unittest.TestCase):
    def test_one_128_point_page_peak_under_one_mib(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with Station(root, 1) as station:
                build_points(station, 130, curves=4)
                ticket = station.freeze_export(list(range(130)))
                tracemalloc.start(25)
                try:
                    if hasattr(tracemalloc, 'reset_peak'):
                        tracemalloc.reset_peak()
                    page, credential = station.export_page(ticket, None, 128)
                    _current, peak = tracemalloc.get_traced_memory()
                finally:
                    tracemalloc.stop()
                self.assertEqual(len(page), 128)
                self.assertIsInstance(credential, str)
                self.assertLessEqual(peak, 1024 * 1024, f'peak={peak}')


if __name__ == '__main__':
    unittest.main()
