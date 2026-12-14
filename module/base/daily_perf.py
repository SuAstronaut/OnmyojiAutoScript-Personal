"""In-memory performance counters for a MultiDailyAltAcc run."""
from collections import Counter, defaultdict
from contextvars import ContextVar
from functools import wraps
import json
import os
import re
import threading
import time

_active = ContextVar('oas_daily_perf', default=None)
_scope = ContextVar('oas_daily_perf_scope', default='other')
_SAFE = re.compile(r'[A-Za-z0-9_]{1,48}\Z')


def _task_name(name):
    return name if isinstance(name, str) and _SAFE.fullmatch(name) else 'unknown'


class _Resources:
    """Mean CPU over the interval; sampled memory peaks (not lifetime peaks)."""

    def __init__(self):
        self.stop_event = threading.Event()
        self.samples = 0
        self.rss = self.host_used = None
        self.thread = None
        self.start_cpu = None
        try:
            import psutil
            self.ps = psutil
            self.process = psutil.Process()
            self.start_cpu = self.cpu_times()
            self.sample()
            self.thread = threading.Thread(target=self.loop, name='oas-perf-sample', daemon=True)
            self.thread.start()
        except Exception:
            self.thread = None

    def cpu_times(self):
        times = self.ps.cpu_times()._asdict()
        total = sum(value for key, value in times.items() if key not in ('guest', 'guest_nice'))
        idle = times.get('idle', 0) + times.get('iowait', 0)
        return total, idle

    def sample(self):
        try:
            rss = self.process.memory_info().rss
            memory = self.ps.virtual_memory()
            host = memory.total - memory.available
            self.rss = max(self.rss or 0, rss)
            self.host_used = max(self.host_used or 0, host)
            self.samples += 1
        except Exception:
            pass

    def loop(self):
        while not self.stop_event.wait(1):
            self.sample()

    def finish(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=0.25)
        if self.thread is None or not self.thread.is_alive():
            self.sample()
        host_cpu = None
        if self.start_cpu is not None:
            try:
                total, idle = self.cpu_times()
                elapsed = total - self.start_cpu[0]
                if elapsed > 0:
                    host_cpu = round(min(100, max(0, 100 * (1 - (idle - self.start_cpu[1]) / elapsed))), 2)
            except Exception:
                pass
        return dict(host_cpu_avg_pct=host_cpu, memory_samples=self.samples,
                    host_sampled_used_peak_mib=_mib(self.host_used),
                    script_sampled_rss_peak_mib=_mib(self.rss))


def _mib(value):
    return None if value is None else round(value / 1048576, 2)


class _Run:
    def __init__(self, phase):
        self.phase = phase
        self.started = time.perf_counter()
        self.cpu_started = time.process_time()
        self.resources = _Resources()
        self.totals = Counter()
        self.sections = defaultdict(Counter)
        self.result = 'unknown'

    def add(self, name, value=1):
        self.totals[name] += value
        self.sections[_scope.get()][name] += value

    def finish(self, interrupted):
        elapsed = max(time.perf_counter() - self.started, 1e-9)
        cpu = time.process_time() - self.cpu_started
        # Client count describes the tester's setup; do not guess from processes.
        raw = os.environ.get('OAS_MULTIDAILY_PERF_CLIENTS', '')
        clients = int(raw) if raw.isascii() and raw.isdecimal() and len(raw) <= 3 else 0
        known = ('capture_attempts', 'capture_failed', 'capture_ms', 'capture_wait_ms',
                 'ocr_calls', 'ocr_ms', 'ocr_exceptions', 'ocr_rpc_fallback_calls',
                 'tasks_attempted', 'tasks_completed', 'tasks_unsuccessful',
                 'tasks_skipped_progress', 'tasks_disabled', 'tasks_uncovered', 'accounts_retried',
                 'accounts_excluded', 'login_reused', 'switch_ok', 'switch_failed', 'switch_attempts')
        totals = {key: round(self.totals[key], 3) for key in known}
        completed = totals['tasks_completed']
        subtask_captures = sum(v['capture_attempts'] for k, v in self.sections.items()
                               if k.startswith('task:'))
        return {
            'v': 1, 'phase': self.phase,
            'outcome': 'interrupted' if interrupted and self.result == 'unknown' else self.result,
            'clients_reported': clients or None,
            'wall_s': round(elapsed, 3),
            'script_cpu_avg_pct_one_core': round(cpu / elapsed * 100, 2),
            'resources': self.resources.finish(),
            'totals': totals,
            'subtask_capture_attempts_per_completed':
                round(subtask_captures / completed, 3) if completed else None,
            'sections': {k: {key: round(v, 3) for key, v in vals.items()}
                         for k, vals in sorted(self.sections.items())},
        }


def measure_run(func):
    @wraps(func)
    def run(*args, **kwargs):
        if os.environ.get('OAS_MULTIDAILY_PERF', '1') != '1' or _active.get() is not None:
            return func(*args, **kwargs)
        try:
            stats = _Run('multi_daily')
        except Exception:
            return func(*args, **kwargs)
        token = _active.set(stats)
        scope_token = _scope.set('other')
        interrupted = True
        try:
            result = func(*args, **kwargs)
            interrupted = False
            return result
        finally:
            _scope.reset(scope_token)
            _active.reset(token)
            try:
                from module.logger import logger
                logger.info('[STAT] ' + json.dumps(
                    {'ev': 'multidaily_perf', 'data': stats.finish(interrupted)},
                    ensure_ascii=True, separators=(',', ':')))
            except Exception:
                # Diagnostic failures must not hide the real task outcome.
                stats.resources.stop_event.set()
    return run


def phase(value):
    stats = _active.get()
    if stats is not None:
        stats.phase = _task_name(value)


def outcome(value):
    stats = _active.get()
    if stats is not None:
        stats.result = value


def count(name):
    stats = _active.get()
    if stats is not None:
        stats.add(name)


def event(ev, fields):
    stats = _active.get()
    if stats is None:
        return
    if ev == 'switch_start':
        stats.add('switch_attempts')
    elif ev == 'switch':
        stats.add('switch_ok' if fields.get('ok') is True else 'switch_failed')
    elif ev == 'task_start':
        stats.add('tasks_attempted')
    elif ev == 'task_end':
        stats.add('tasks_completed' if fields.get('ok') is True else 'tasks_unsuccessful')


def _measured_scope(func, label):
    @wraps(func)
    def wrapped(*args, **kwargs):
        stats = _active.get()
        if stats is None:
            return func(*args, **kwargs)
        section = label(*args, **kwargs)
        token = _scope.set(section)
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            stats.add('wall_ms', (time.perf_counter() - start) * 1000)
            _scope.reset(token)
    return wrapped


def measure_switch(func):
    return _measured_scope(func, lambda *args, **kwargs: 'switch')


def measure_task(func):
    return _measured_scope(func, lambda self, task_key, *args, **kwargs: 'task:' + _task_name(task_key))


def capture(method):
    stats = _active.get()
    if stats is None:
        return method()
    stats.add('capture_attempts')
    start = time.perf_counter()
    try:
        return method()
    except Exception:
        stats.add('capture_failed')
        raise
    finally:
        stats.add('capture_ms', (time.perf_counter() - start) * 1000)


def capture_wait(wait):
    stats = _active.get()
    if stats is None:
        return wait()
    start = time.perf_counter()
    try:
        return wait()
    finally:
        stats.add('capture_wait_ms', (time.perf_counter() - start) * 1000)


def measure_ocr(func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        stats = _active.get()
        if stats is None:
            return func(*args, **kwargs)
        stats.add('ocr_calls')
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        except Exception:
            stats.add('ocr_exceptions')
            raise
        finally:
            stats.add('ocr_ms', (time.perf_counter() - start) * 1000)
    return wrapped
