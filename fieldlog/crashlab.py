import multiprocessing
import signal
from threading import Event, Thread
from .station import Station


def run_station(directory, packets, cut, channel):
    one, _, relay = packets
    with Station(directory, 3) as camp:
        camp.receive(relay)
        old = camp.sheet()
        reached = Event()
        stopped = Event()
        sizes = []

        def observe(kind, size):
            if kind != cut:
                return
            sizes.append(size)
            reached.set()
            if cut == 'receipt':
                channel.send((size, old.rows(7), None))
            stopped.wait()

        camp.probe = observe
        if cut == 'receipt':
            camp.receive(one)
            raise RuntimeError('receipt pause returned')
        worker = Thread(target=camp.compact, daemon=True)
        worker.start()
        if not reached.wait(60):
            raise RuntimeError('compaction did not reach a media write')
        camp.receive(one)
        channel.send((sizes[0], old.rows(7), camp.sheet().rows(7)))
        stopped.wait()


def interrupt(directory, packets, cut):
    ctx = multiprocessing.get_context('spawn')
    reader, sender = ctx.Pipe(duplex=False)
    child = ctx.Process(target=run_station, args=(directory, packets, cut, sender))
    child.start()
    sender.close()
    try:
        if not reader.poll(90):
            raise TimeoutError('station produced no observation')
        sample = reader.recv()
        child.kill()
        child.join(10)
        if child.exitcode != -signal.SIGKILL:
            raise RuntimeError(f'unexpected station exit {child.exitcode}')
        return sample, -child.exitcode
    finally:
        reader.close()
        if child.is_alive():
            child.kill()
        child.join(10)
        child.close()
