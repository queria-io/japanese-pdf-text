"""Run the reading of PDFs in one process per CPU."""

import math
import multiprocessing
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool

type Run = Callable[[Callable, Sequence[tuple]], list]


def run_here(function: Callable, jobs: Sequence[tuple]) -> list:
    return [function(*job) for job in jobs]


def memory_share() -> int:
    """Bytes one process may use: four fifths of the memory, divided by the number of CPUs."""
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") * 4 // 5 // (os.cpu_count() or 1)


def _start_reader(turn, memory: int) -> None:
    """Keep a process on one CPU and, on Linux, under a memory limit.

    OCR would otherwise use every CPU in each process and make them wait for each other. Without the
    limit, one PDF could take the whole machine down; with it, only that PDF raises MemoryError.
    """
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_DATA, (memory, memory))
    if hasattr(os, "sched_setaffinity"):
        with turn.get_lock():
            number, turn.value = turn.value, turn.value + 1
        cpus = sorted(os.sched_getaffinity(0))
        os.sched_setaffinity(0, {cpus[number % len(cpus)]})


class Readers:
    """Calls a function on many jobs in one process per CPU. PyMuPDF does not work across threads.

    When a process dies, the pool is started again and the jobs are tried once more. Jobs that are not
    done at deadline (a time.monotonic() value) raise TimeoutError.

        with Readers() as run:
            (pages,) = run(read_pages, [(path,)])
            texts = transcribe(path, pages, run)
    """

    def __init__(self, deadline: float = math.inf) -> None:
        self.deadline = deadline
        self.lock = threading.Lock()
        self.pool = self._start()

    @staticmethod
    def _start() -> ProcessPoolExecutor:
        context = multiprocessing.get_context("spawn")
        return ProcessPoolExecutor(os.cpu_count(), context, _start_reader, (context.Value("i", 0), memory_share()))

    def __call__(self, function: Callable, jobs: Sequence[tuple]) -> list:
        pool = self.pool
        try:
            return self._run(pool, function, jobs)
        except BrokenProcessPool:
            with self.lock:
                if self.pool is pool:
                    self.pool = self._start()
            return self._run(self.pool, function, jobs)

    def _run(self, pool: ProcessPoolExecutor, function: Callable, jobs: Sequence[tuple]) -> list:
        futures = [pool.submit(function, *job) for job in jobs]
        left = None if self.deadline == math.inf else max(0, self.deadline - time.monotonic())
        try:
            if wait(futures, timeout=left).not_done:
                raise TimeoutError("the PDF was not read before the deadline")
            return [future.result() for future in futures]
        finally:
            for future in futures:
                future.cancel()

    def close(self) -> None:
        self.pool.shutdown(cancel_futures=True)

    def __enter__(self) -> "Readers":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
