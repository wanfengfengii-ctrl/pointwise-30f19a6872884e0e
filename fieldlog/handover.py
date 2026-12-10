"""交接导出的业务演示与可复跑核验入口。

运行：
    python3 -m fieldlog.handover            # 现场演示全部场景
    python3 -m fieldlog.handover --check    # 裁决失败时以非零退出

场景：
A. 指定测点冻结、升序分页、空点照交、同凭据同页长可重复；
B. 导出写到一半被 SIGKILL：重开只保留完整交接，旧凭据读回原页，
   错交接号凭据被拒，release 后该号不可用而其他交接照读；
C. 冻结半写期间并发收卷与整理，同一交接各页取自同一时点；
D. 4096 测点 × 4 曲线、12 次交接、相邻仅 64 点变化：
   交接目录增量 ≤ 8 MiB，一次 128 点取页新增峰值堆 ≤ 1 MiB。
"""

import argparse
import json
import multiprocessing as mp
import signal
import threading
import time
import tracemalloc
from pathlib import Path
from tempfile import TemporaryDirectory

from .station import Station

MIB = 1024 * 1024
DISK_BUDGET = 8 * MIB
HEAP_BUDGET = MIB
SCALE_POINTS = 4096
SCALE_CURVES = 4
SCALE_TICKETS = 12
SCALE_DIFF_POINTS = 64
PAGE_LIMIT = 128


def show(value):
    return json.dumps(value, separators=(',', ':'), default=tuple)


def dir_size(path):
    total = 0
    root = Path(path)
    if not root.exists():
        return 0
    for child in root.rglob('*'):
        try:
            if child.is_file():
                total += child.stat().st_size
        except FileNotFoundError:
            pass
    return total


def walk_pages(station, ticket, limit):
    """按凭据链取完一个交接的全部页，返回 (全部条目, 页数, 凭据轨迹)。"""
    items = []
    after = None
    pages = 0
    cursor_chain = []
    while True:
        page, credential = station.export_page(ticket, after, limit)
        pages += 1
        items.extend(page)
        if credential is None:
            break
        cursor_chain.append(credential)
        after = credential
    return items, pages, cursor_chain


# ---------------------------------------------------------------------------
# 强停半写夹具（与 fieldlog.crashlab 同一约定：spawn 子进程 + probe 阻塞）
# ---------------------------------------------------------------------------

def export_freeze_worker(directory, site, points, channel):
    with Station(directory, site) as station:
        stopped = threading.Event()

        def probe(kind, size):
            if kind == 'export':
                channel.send({'kind': kind, 'size': size})
                stopped.wait()

        station.probe = probe
        station.freeze_export(points)


def interrupt_freeze(directory, points, site=1):
    """启动子进程冻结，在 export 半写同步后观察到信号即 SIGKILL。"""
    ctx = mp.get_context('spawn')
    reader, sender = ctx.Pipe(duplex=False)
    child = ctx.Process(target=export_freeze_worker,
                        args=(str(directory), site, list(points), sender))
    child.start()
    sender.close()
    try:
        if not reader.poll(90):
            raise TimeoutError('export freeze produced no observation')
        sample = reader.recv()
        child.kill()
        child.join(10)
        if child.exitcode != -signal.SIGKILL:
            raise RuntimeError(f'unexpected export worker exit {child.exitcode}')
        return sample, -child.exitcode
    finally:
        reader.close()
        if child.is_alive():
            child.kill()
            child.join(10)
        child.close()


# ---------------------------------------------------------------------------
# 数据准备
# ---------------------------------------------------------------------------

def build_shift(directory, point_count=12, curves=4, site=1):
    """所有复判都以同一张空读单为基准，使每点保留 curves 条独立读单行。"""
    with Station(directory, site) as station:
        blank = station.sheet()
        for point in range(point_count):
            for curve in range(curves):
                first = (point * 37 + curve * 11) % 2001 - 1000
                second = (point * 53 + curve * 17) % 2001 - 1000
                station.revise(blank, point, (first, second))


def build_scale(directory):
    with Station(directory, 1) as station:
        blank = station.sheet()
        for point in range(SCALE_POINTS):
            for curve in range(SCALE_CURVES):
                station.revise(blank, point,
                              (point % 2000 - 1000, (point * 3 + curve) % 2000 - 1000))
        return blank


# ---------------------------------------------------------------------------
# 场景
# ---------------------------------------------------------------------------

def scene_basic(root, report):
    directory = root / 'shift'
    build_shift(directory)
    with Station(directory, 1) as station:
        ticket = station.freeze_export(list(range(12)))
        report('basic.ticket_number', ticket == 1, f'ticket={ticket}')

        page0, cred1 = station.export_page(ticket, None, 4)
        points0 = [point for point, _ in page0]
        report('basic.first_page_order', points0 == [0, 1, 2, 3], show(points0))
        report('basic.page_size', len(page0) == 4 and all(len(rows) == 4 for _, rows in page0),
               f'rows_per_point={[len(rows) for _, rows in page0]}')

        live = station.sheet()
        content_ok = all(rows == live.rows(point) for point, rows in page0)
        report('basic.rows_match_sheet', content_ok, show(page0[0]))

        repeated, _ = station.export_page(ticket, None, 4)
        report('basic.repeat_first_page', repeated == page0, 'same after=None limit=4')

        page1, cred_next = station.export_page(ticket, cred1, 4)
        again_page1, _ = station.export_page(ticket, cred1, 4)
        report('basic.repeat_credential_page', again_page1 == page1,
               f'points={[p for p, _ in page1]}')
        report('basic.credential_chain', cred_next is not None and cred_next != cred1,
               f'next={cred_next[:24]}...')

        all_items, page_count, chain = walk_pages(station, ticket, 4)
        all_points = [point for point, _ in all_items]
        report('basic.walk_all', all_points == list(range(12)) and page_count == 3
               and len(chain) == 2, f'pages={page_count} points={len(all_items)}')

        # chain[-1] 指向前一页返回的末段起点（第 8 点），再取即末页且凭据为 None
        tail, tail_cred = station.export_page(ticket, chain[-1], 4)
        report('basic.final_credential_none', tail_cred is None
               and [p for p, _ in tail] == [8, 9, 10, 11], show([p for p, _ in tail]))

        empty_ticket = station.freeze_export([0, 99])
        empty_page, empty_cred = station.export_page(empty_ticket, None, 128)
        empty_map = dict(empty_page)
        report('basic.empty_point_handed',
               [p for p, _ in empty_page] == [0, 99] and empty_map[99] == []
               and empty_cred is None, show(empty_page))

        # 参数与凭据错误
        for label, kwargs in (
            ('limit_zero', {'ticket': ticket, 'after': None, 'limit': 0}),
            ('limit_too_big', {'ticket': ticket, 'after': None, 'limit': 129}),
            ('limit_float', {'ticket': ticket, 'after': None, 'limit': 4.0}),
            ('limit_bool', {'ticket': ticket, 'after': None, 'limit': True}),
        ):
            try:
                station.export_page(**kwargs)
                report(f'basic.{label}', False, 'no error')
            except ValueError:
                report(f'basic.{label}', True, 'ValueError')
        try:
            station.export_page(ticket, 'not-a-credential', 4)
            report('basic.garbage_credential', False, 'no error')
        except ValueError:
            report('basic.garbage_credential', True, 'ValueError')
        try:
            station.export_page(999, None, 4)
            report('basic.unknown_ticket', False, 'no error')
        except KeyError:
            report('basic.unknown_ticket', True, 'KeyError')

        # 保存旧凭据与原页，供强停重开场景使用
        return directory, ticket, empty_ticket, cred1, page1

    return directory, ticket, empty_ticket, cred1, page1


def scene_crash(root, report, saved):
    directory, ticket, empty_ticket, old_cred, old_page = saved
    sample, sig = interrupt_freeze(directory, list(range(20)), site=1)
    report('crash.export_half_observed', sample == {'kind': 'export', 'size': 2048}, show(sample))
    report('crash.killed_sigkill', sig == signal.SIGKILL, f'signal={sig}')

    with Station(directory, 1) as station:
        # 重开构造即执行交接目录恢复：半写暂存件与孤儿件被清扫
        leftover = sorted(p.name for p in (directory / 'exports' / 'tickets').iterdir())
        report('crash.only_complete_artifacts',
               leftover == ['1.xhe', '2.xhe'], show(leftover))
        parts = list((directory / 'exports').rglob('*.part'))
        report('crash.no_half_write_left', parts == [], show([p.name for p in parts]))

        reopened_page, _ = station.export_page(ticket, old_cred, 4)
        report('crash.old_credential_original_page', reopened_page == old_page,
               f'points={[p for p, _ in reopened_page]}')
        first_page, _ = station.export_page(ticket, None, 4)
        report('crash.first_page_readable', len(first_page) == 4
               and [p for p, _ in first_page] == [0, 1, 2, 3],
               show([p for p, _ in first_page]))

        live_rows = station.sheet().rows(0)
        report('crash.collection_intact', len(live_rows) == 4
               and [row[:2] for row in live_rows] == [(1, 1), (1, 2), (1, 3), (1, 4)],
               show(live_rows))

        reused = station.freeze_export([0, 1])
        report('crash.discarded_number_reused', reused == 3, f'new_ticket={reused}')
        new_page, new_cred = station.export_page(reused, None, 128)
        report('crash.new_ticket_readable', len(new_page) == 2 and new_cred is None,
               show([p for p, _ in new_page]))

        _, cross_cred = station.export_page(reused, None, 1)
        try:
            station.export_page(ticket, cross_cred, 4)
            report('crash.cross_ticket_credential_rejected', False, 'accepted')
        except ValueError:
            report('crash.cross_ticket_credential_rejected', True, 'ValueError')

        station.release_export(ticket)
        try:
            station.export_page(ticket, None, 4)
            report('crash.released_unavailable', False, 'still readable')
        except KeyError:
            report('crash.released_unavailable', True, 'KeyError')
        try:
            station.release_export(ticket)
            report('crash.release_unknown', False, 'second release succeeded')
        except KeyError:
            report('crash.release_unknown', True, 'KeyError')

        empty_page, empty_cred = station.export_page(empty_ticket, None, 128)
        report('crash.other_ticket_after_release',
               [p for p, _ in empty_page] == [0, 99] and empty_cred is None,
               show([p for p, _ in empty_page]))
        reused_again, reused_cred = station.export_page(reused, None, 2)
        report('crash.other_new_ticket_readable', len(reused_again) == 2
               and reused_cred is None, show([p for p, _ in reused_again]))

    after_release = sorted(p.name for p in (directory / 'exports' / 'tickets').iterdir())
    report('crash.released_artifact_removed', '1.xhe' not in after_release
           and '2.xhe' in after_release and '3.xhe' in after_release, show(after_release))


def scene_overlap(root, report):
    directory = root / 'overlap'
    build_shift(directory, point_count=6, curves=2)
    with Station(directory, 1) as station:
        before = station.sheet()
        expected = {point: before.rows(point) for point in range(1, 7)}

        entered = threading.Event()
        release_probe = threading.Event()
        compact_observed = []

        def probe(kind, size):
            if kind == 'export':
                entered.set()
                release_probe.wait(30)
            elif kind == 'compact':
                compact_observed.append(size)

        station.probe = probe
        outcome = {}

        def freeze():
            try:
                outcome['ticket'] = station.freeze_export([1, 2, 3, 4, 5, 6])
            except BaseException as exc:  # noqa: BLE001 - 带回主线程裁决
                outcome['error'] = exc

        worker = threading.Thread(target=freeze)
        worker.start()
        if not entered.wait(30):
            raise TimeoutError('overlap export probe never reached')

        # 半写期间收卷：改点 1，并整理一次
        changed = station.revise(station.sheet(), 1, (1234, -4321))
        station.compact()
        after_change = station.sheet().rows(1)
        report('overlap.collection_during_freeze',
               after_change != expected[1] and len(compact_observed) >= 1,
               f'rows_after_revise={show(after_change)} compact_probes={len(compact_observed)}')

        release_probe.set()
        worker.join(30)
        report('overlap.freeze_thread_finished', not worker.is_alive() and 'error' not in outcome,
               show(outcome.get('error')))
        ticket = outcome.get('ticket')

        items, pages, _ = walk_pages(station, ticket, 2)
        snapshot_ok = all(dict(items)[point] == expected[point] for point in range(1, 7))
        report('overlap.pages_single_timepoint', snapshot_ok and [p for p, _ in items] == [1, 2, 3, 4, 5, 6],
               f'ticket={ticket} pages={pages}')
        station.probe = None

    with Station(directory, 1) as reopened:
        items, _, _ = walk_pages(reopened, ticket, 2)
        report('overlap.pages_survive_reopen',
               all(dict(items)[point] == expected[point] for point in range(1, 7)),
               'old snapshot still served after reopen')


def scene_scale(root, report):
    directory = root / 'scale'
    blank = build_scale(directory)
    with Station(directory, 1) as station:
        exports_dir = directory / 'exports'
        # 先整理基线读单（16384 条收卷帧在既有 WAL 帧格式下约 64 MiB，
        # compact 后落为约 1 MiB 检查点），得到“已整理目录”的计量基线。
        station.compact()
        base_bytes = dir_size(directory)
        base_exports = dir_size(exports_dir)
        tickets = []
        started = time.monotonic()
        for handover in range(SCALE_TICKETS):
            # 相邻交接只让 64 个测点产生新读单行（12 轮覆盖互不重叠的 64 点块）；
            # 变化复判统一以建库时的空读单为基准，不折叠既有 4 条曲线。
            for j in range(SCALE_DIFF_POINTS):
                point = (handover * SCALE_DIFF_POINTS + j) % SCALE_POINTS
                station.revise(blank, point, (handover * 100 + j, -(handover * 100 + j)))
            tickets.append(station.freeze_export(list(range(SCALE_POINTS))))
        # 交接期内的变化收卷同样整理一次，计量“整理后的目录增量”
        station.compact()
        elapsed = time.monotonic() - started
        final_bytes = dir_size(directory)
        exports_bytes = dir_size(exports_dir)
        increment = final_bytes - base_bytes
        exports_increment = exports_bytes - base_exports
        report('scale.organized_dir_increment_within_8mib', increment <= DISK_BUDGET,
               f'organized_dir_delta={increment / MIB:.3f} MiB budget=8 MiB '
               f'exports={exports_increment / MIB:.3f} MiB tickets={len(tickets)} '
               f'cycles={elapsed:.1f}s')
        report('scale.exports_footprint_within_8mib', exports_increment <= DISK_BUDGET,
               f'export_catalog_delta={exports_increment / MIB:.3f} MiB')

        last_ticket = tickets[-1]
        tracemalloc.start(25)
        try:
            if hasattr(tracemalloc, 'reset_peak'):
                tracemalloc.reset_peak()
            page, _credential = station.export_page(last_ticket, None, PAGE_LIMIT)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        report('scale.page128_peak_heap_within_1mib',
               len(page) == PAGE_LIMIT and peak <= HEAP_BUDGET,
               f'page_points={len(page)} peak={peak / 1024:.1f} KiB budget=1024 KiB')

        items, pages, _ = walk_pages(station, last_ticket, PAGE_LIMIT)
        points = [point for point, _ in items]
        current = station.sheet()
        content_ok = (points == list(range(SCALE_POINTS)) and pages == SCALE_POINTS // PAGE_LIMIT
                      and all(rows == current.rows(point) for point, rows in items))
        report('scale.full_walk_matches_sheet', content_ok,
               f'points={len(points)} pages={pages} first={points[:3]} last={points[-3:]}')
        return increment, peak


def run(check=False):
    results = []

    def report(name, ok, detail=''):
        results.append((name, bool(ok), detail))
        print(f'[{"PASS" if ok else "FAIL"}] {name} {detail}', flush=True)

    with TemporaryDirectory(prefix='fieldlog-handover-') as temp:
        root = Path(temp)
        saved = scene_basic(root, report)
        scene_crash(root, report, saved)
        scene_overlap(root, report)
        scene_scale(root, report)

    failed = [name for name, ok, _ in results if not ok]
    print(f'HANDOVER_CHECKS total={len(results)} passed={len(results) - len(failed)} '
          f'failed={len(failed)}', flush=True)
    if failed:
        print('HANDOVER_CHECK_FAILED: ' + ', '.join(failed), flush=True)
        return 1
    print('HANDOVER_DEMO_OK', flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='fieldlog 交接导出业务演示与核验')
    parser.add_argument('--check', action='store_true',
                        help='有裁决失败时以非零退出')
    parser.add_argument('--quick', action='store_true',
                        help='跳过 4096 点规模场景（开发用）')
    args = parser.parse_args(argv)
    if args.quick:
        # 快速路径只跑 A-C，供本地迭代
        results = []

        def report(name, ok, detail=''):
            results.append((name, bool(ok), detail))
            print(f'[{"PASS" if ok else "FAIL"}] {name} {detail}', flush=True)

        with TemporaryDirectory(prefix='fieldlog-handover-quick-') as temp:
            root = Path(temp)
            saved = scene_basic(root, report)
            scene_crash(root, report, saved)
            scene_overlap(root, report)
        failed = [name for name, ok, _ in results if not ok]
        print(f'HANDOVER_QUICK total={len(results)} failed={len(failed)}', flush=True)
        return 1 if failed else 0
    code = run()
    if args.check:
        return code
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
