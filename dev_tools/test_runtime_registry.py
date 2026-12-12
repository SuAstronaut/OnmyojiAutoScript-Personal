"""Offline registry tests. All runtime state and spawned writers use temporary directories."""
import ast
from contextlib import nullcontext
from dataclasses import replace
import json
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Callable
import unittest
from unittest.mock import Mock, patch

import psutil

from module.config.runtime_registry import RuntimeRegistryError, RuntimeRun, daily_returngift_running, start_run


ROOT = Path(__file__).resolve().parents[1]
DAILY = 'MultiDailyAltAcc'


def config(root, name='one'):
    root = Path(root)
    (root / f'{name}.json').touch()
    # No shared config lock here. Concurrent writers must rely on the registry lock.
    manager = SimpleNamespace(
        _validation_lock=nullcontext,
        _config_path=lambda key: root / f'{key}.json',
        read_active_generation=lambda key: SimpleNamespace(state='active', generation='g1'),
    )
    return SimpleNamespace(config_name=name, generation='g1',
                           store=SimpleNamespace(config_root=root, generation=manager))


def writer(root, index, barrier):
    cfg = config(root, f'worker{index}')
    barrier.wait(30)
    run = start_run(cfg, DAILY)
    run.set_returngift(True)
    barrier.wait(30)
    barrier.wait(30)
    # Leave one unfinished row behind, as on an unexpected worker exit.
    if index:
        run.finish()


def method(path, name, **namespace):
    # Load only the task method so importing a test never starts a device or a notifier.
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8-sig'))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), namespace)
    return namespace[name]


class RegistryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = config(self.root)
        self.path = self.root / 'tasks_config' / 'daily_progress.json'

    def read(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def test_returngift_uses_daily_config_root_and_lifecycle(self):
        check = method('tasks/ReturnGift/script_task.py', '_check_daily_running_with_returngift',
                       daily_returngift_running=daily_returngift_running)
        task = SimpleNamespace(config=self.cfg)
        self.assertFalse(check(task))
        self.assertFalse(self.path.exists())
        a = start_run(self.cfg, DAILY)
        b = start_run(config(self.root, '二'), DAILY)
        self.assertFalse(check(task))
        b.set_returngift(True)
        self.assertTrue(check(task))
        a.finish()
        self.assertTrue(check(task))
        b.finish()
        self.assertFalse(check(task))
        self.assertEqual(set(self.read()), {'config_one', 'config_二'})

    def test_wait_skips_dead_owner_and_detects_later_start(self):
        path = 'tasks/ReturnGift/script_task.py'
        check = method(path, '_check_daily_running_with_returngift',
                       daily_returngift_running=daily_returngift_running)
        task = SimpleNamespace(config=self.cfg)
        task._check_daily_running_with_returngift = lambda: check(task)
        clock = Mock()
        wait = method(path, '_wait_and_monitor_daily_start', time=clock, logger=Mock())
        stale = start_run(self.cfg, DAILY)
        stale.set_returngift(True)
        with patch('psutil.Process', side_effect=psutil.NoSuchProcess(stale.pid)):
            self.assertFalse(wait(task, max_seconds=20, interval=10))
        self.assertEqual(clock.sleep.call_count, 2)
        clock.reset_mock()
        clock.sleep.side_effect = lambda seconds: start_run(self.cfg, DAILY).set_returngift(True)
        self.assertTrue(wait(task, max_seconds=20, interval=10))
        clock.sleep.assert_called_once_with(10)

    def test_late_updates_cannot_close_or_restore_a_newer_run(self):
        old = start_run(self.cfg, DAILY)
        new = start_run(self.cfg, DAILY)
        self.assertNotEqual(old.run_id, new.run_id)
        new.set_returngift(True)
        before = self.path.read_bytes()
        for stale in (old, replace(new, generation='g0'), replace(new, pid=new.pid + 1),
                      replace(new, create_time=new.create_time - 1)):
            stale.finish()
            with self.assertRaises(RuntimeRegistryError):
                stale.set_returngift(False)
            self.assertEqual(self.path.read_bytes(), before)
        self.path.unlink()
        new.finish()
        self.assertFalse(self.path.exists())

    def test_stale_or_missing_config_cannot_register(self):
        self.cfg.generation = 'old'
        with self.assertRaises(RuntimeRegistryError):
            start_run(self.cfg, DAILY)
        self.cfg.generation = 'g1'
        (self.root / 'one.json').unlink()
        with self.assertRaises(RuntimeRegistryError):
            start_run(self.cfg, DAILY)
        self.assertFalse(self.path.exists())

    def test_legacy_and_unknown_owners_are_conservative(self):
        self.path.parent.mkdir()
        row = dict(status='running', completed=False, returngift_enable=True, pid=os.getpid())
        self.path.write_text(json.dumps({'config_one': row}), encoding='utf-8')
        self.assertTrue(daily_returngift_running(self.root))
        with self.assertRaises(RuntimeRegistryError):
            start_run(self.cfg, DAILY)
        with patch('psutil.Process', side_effect=psutil.AccessDenied()):
            self.assertTrue(daily_returngift_running(self.root))
        self.assertEqual(self.read(), {'config_one': row})
        with patch('psutil.Process', side_effect=psutil.NoSuchProcess(123)):
            self.assertFalse(daily_returngift_running(self.root))
        self.assertEqual(self.read(), {})

    def test_reused_pid_is_not_a_live_owner(self):
        run = start_run(self.cfg, DAILY)
        run.set_returngift(True)
        data = self.read()
        data[run.key]['create_time'] -= 10
        self.path.write_text(json.dumps(data), encoding='utf-8')
        self.assertFalse(daily_returngift_running(self.root))
        self.assertEqual(self.read(), {})
        start_run(self.cfg, DAILY)

    def test_unreadable_or_malformed_state_is_never_replaced(self):
        self.path.parent.mkdir()
        for bad in (b'{', b'[]', b'{"config_one":null}', b'{"config_one":{}}', b'\xff',
                    b'{"config_one":{"status":"running","completed":true}}'):
            with self.subTest(bad=bad):
                self.path.write_bytes(bad)
                with self.assertRaises(RuntimeRegistryError):
                    daily_returngift_running(self.root)
                with self.assertRaises(RuntimeRegistryError):
                    start_run(self.cfg, DAILY)
                self.assertEqual(self.path.read_bytes(), bad)

    def test_atomic_replace_failure_preserves_previous_file(self):
        run = start_run(self.cfg, DAILY)
        original = self.path.read_bytes()
        with patch('module.config.atomicwrites.replace_atomic', side_effect=OSError('disk error')):
            with self.assertRaises(RuntimeRegistryError):
                run.set_returngift(True)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(daily_returngift_running(self.root))

    def test_finish_preserves_the_original_task_failure(self):
        run = start_run(self.cfg, DAILY)
        self.path.write_bytes(b'{')
        with self.assertLogs('module.config.runtime_registry', level='ERROR'):
            with self.assertRaisesRegex(LookupError, 'device'):
                try:
                    raise LookupError('device')
                finally:
                    run.finish()
        with self.assertRaises(RuntimeRegistryError):
            run.finish()
        self.assertEqual(self.path.read_bytes(), b'{')

    def test_daily_batch_check_cannot_erase_a_later_start(self):
        old = start_run(self.cfg, DAILY)
        clock = Mock()
        clock.sleep.side_effect = lambda seconds: start_run(self.cfg, DAILY)
        check = method('tasks/MultiDailyAltAcc/script_task.py', '_coordinated_shutdown_system',
                       logger=Mock(), time=clock, RuntimeRun=RuntimeRun)
        task = SimpleNamespace(_execute_shutdown=Mock())
        check(task, old)
        old.finish()
        task._execute_shutdown.assert_not_called()
        self.assertEqual(self.read()[old.key]['status'], 'running')

    def test_only_current_owner_can_claim_final_batch_once(self):
        a = start_run(self.cfg, DAILY)
        b = start_run(config(self.root, 'two'), DAILY)
        a.finish()
        self.assertFalse(a.claim_completed_batch())
        c = start_run(self.cfg, DAILY)
        c.finish()
        b.finish()
        self.assertFalse(a.claim_completed_batch())
        self.assertTrue(b.claim_completed_batch())
        self.assertFalse(c.claim_completed_batch())
        b.finish()
        self.assertEqual(self.read(), {})

    def test_concurrent_writers_and_abandoned_run(self):
        ctx = multiprocessing.get_context('spawn')
        barrier = ctx.Barrier(5)
        workers = [ctx.Process(target=writer, args=(self.root, i, barrier)) for i in range(4)]
        for child in workers:
            child.start()
        try:
            barrier.wait(30)
            barrier.wait(30)
            self.assertEqual(len(self.read()), 4)
            self.assertTrue(all(row['returngift_enable'] for row in self.read().values()))
            self.assertTrue(daily_returngift_running(self.root))
            with self.assertRaises(RuntimeRegistryError):
                start_run(config(self.root, 'worker0'), DAILY)
            barrier.wait(30)
            for child in workers:
                child.join(30)
                self.assertEqual(child.exitcode, 0)
            self.assertFalse(daily_returngift_running(self.root))
            self.assertEqual(set(self.read()), {f'config_worker{i}' for i in (1, 2, 3)})
            self.assertTrue(all(row['completed'] for row in self.read().values()))
        finally:
            for child in workers:
                if child.is_alive():
                    child.terminate()
                child.join(5)

    def test_runner_finishes_on_error_without_touching_daily(self):
        run = method('tasks/Component/MultiAccountRunner/multi_account_runner.py', 'run',
                     start_run=start_run, logger=Mock(), Callable=Callable,
                     AccountInfo=object)
        runner = SimpleNamespace(config=self.cfg, task_name='MultiTasks',
                                 get_sorted_accounts=Mock(side_effect=LookupError('interrupted')))
        with self.assertRaises(LookupError):
            run(runner, Mock())
        self.assertFalse(self.path.exists())
        path = self.path.with_name('multitasks_progress.json')
        self.assertTrue(json.loads(path.read_text(encoding='utf-8'))['config_one']['completed'])

    def test_daily_failure_finishes_after_applying_gift_setting(self):
        run = method('tasks/MultiDailyAltAcc/script_task.py', 'run', start_run=start_run,
                     logger=Mock(), StatEvent=Mock(), page_theme=SimpleNamespace(navigation_only=True),
                     load_task_plan=Mock(), ProgressStore=Mock(side_effect=LookupError('interrupted')))
        self.cfg.multi_daily_alt_acc = SimpleNamespace(
            multi_daily_alt_acc_config=SimpleNamespace(total_returngift_enable=True))
        task = SimpleNamespace(config=self.cfg, ui_return_to_main=Mock(), emit_stat=Mock(),
                               _is_automatic_midnight_phase=Mock(), _task_rotation_disabled=Mock(),
                               _current_normal_plan_phase=Mock(), _apply_single_purpose_filter=Mock())
        with self.assertRaises(LookupError):
            run(task)
        row = self.read()['config_one']
        self.assertTrue(row['returngift_enable'])
        self.assertTrue(row['completed'])
        self.assertFalse(daily_returngift_running(self.root))


if __name__ == '__main__':
    unittest.main()
