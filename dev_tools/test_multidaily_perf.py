"""Offline tests; do not start game, emulator or OCR server."""
import ast
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from module.base import daily_perf as perf


@contextmanager
def observe(env=None, *, broken=False):
    logger = Mock()
    if broken:
        logger.info.side_effect = OSError('log unavailable')
    fake = types.ModuleType('module.logger')
    fake.logger = logger
    with patch.dict(os.environ, env or {}, clear=True), patch.dict(sys.modules, {'module.logger': fake}):
        yield logger


def report(logger):
    line = logger.info.call_args.args[0]
    assert line.startswith('[STAT] ')
    value = json.loads(line[7:])
    assert value['ev'] == 'multidaily_perf'
    return value['data']


class Terminal(Exception):
    pass


class Proc:
    @perf.measure_switch
    def switch(self):
        perf.event('switch_start', {})
        perf.capture(lambda: 'frame')
        perf.event('switch', {'ok': True})

    @perf.measure_ocr
    def ocr(self):
        perf.count('ocr_rpc_fallback_calls')
        return 'secret-ocr-text'

    @perf.measure_task
    def task(self, task_key, ok):
        perf.event('task_start', {'task': task_key})
        perf.capture(lambda: 'frame')
        self.ocr()
        perf.event('task_end', {'ok': ok, 'acc': 'secret-account',
                                'char': 'secret-role', 'svr': 'secret-server'})

    @perf.measure_run
    def run(self, terminal=False):
        perf.phase('morning')
        self.switch()
        self.task('mail', True)
        self.task('courtyard', False)
        perf.count('tasks_skipped_progress')
        perf.count('accounts_retried')
        perf.outcome('phase_finished')
        if terminal:
            raise Terminal('normal TaskEnd')
        return 'unchanged'


class TestMultiDailyPerf(unittest.TestCase):
    def test_default_on_counts_and_privacy(self):
        with observe({'OAS_MULTIDAILY_PERF_CLIENTS': '1'}) as logger:
            self.assertEqual(Proc().run(), 'unchanged')
            data = report(logger)
            self.assertEqual(data['clients_reported'], 1)
            self.assertEqual(data['phase'], 'morning')
            self.assertEqual(data['totals']['capture_attempts'], 3)
            self.assertEqual(data['totals']['tasks_attempted'], 2)
            self.assertEqual(data['totals']['tasks_completed'], 1)
            self.assertEqual(data['totals']['tasks_unsuccessful'], 1)
            self.assertEqual(data['totals']['accounts_retried'], 1)
            self.assertEqual(data['totals']['tasks_skipped_progress'], 1)
            self.assertEqual(data['totals']['ocr_rpc_fallback_calls'], 2)
            self.assertEqual(data['subtask_capture_attempts_per_completed'], 2)
            self.assertEqual(data['sections']['switch']['capture_attempts'], 1)
            self.assertEqual(data['sections']['task:mail']['ocr_calls'], 1)
            self.assertEqual(data['outcome'], 'phase_finished')
            self.assertNotIn('secret', json.dumps(data))
            self.assertIsNone(perf._active.get())

    def test_opt_out_avoids_sampler(self):
        with observe({'OAS_MULTIDAILY_PERF': '0'}) as logger:
            with patch.object(perf, '_Resources') as sampler:
                self.assertEqual(Proc().run(), 'unchanged')
                sampler.assert_not_called()
                logger.info.assert_not_called()

    def test_normal_terminal_and_unexpected_exception(self):
        with observe() as logger:
            with self.assertRaisesRegex(Terminal, 'normal TaskEnd'):
                Proc().run(terminal=True)
            self.assertEqual(report(logger)['outcome'], 'phase_finished')
            @perf.measure_run
            def fail():
                raise LookupError('real failure')
            with self.assertRaisesRegex(LookupError, 'real failure'):
                fail()
            data = report(logger)
            self.assertEqual(data['outcome'], 'interrupted')
            self.assertIsNone(data['subtask_capture_attempts_per_completed'])
            self.assertIsNone(perf._active.get())

    def test_logger_failure_does_not_change_return_or_error(self):
        with observe(broken=True):
            self.assertEqual(Proc().run(), 'unchanged')
            with self.assertRaises(Terminal):
                Proc().run(terminal=True)
            self.assertIsNone(perf._active.get())

    def test_no_extra_capture_and_existing_retry_is_counted(self):
        # Exercise the production screenshot method via a fake backend without OpenCV/ADB.
        path = Path(__file__).resolve().parents[1] / 'module/device/screenshot.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        screenshot_class = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Screenshot')
        node = next(n for n in screenshot_class.body if isinstance(n, ast.FunctionDef) and n.name == 'screenshot')
        ns = {'daily_perf': perf, 'datetime': datetime}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), ns)
        def device():
            method = Mock(side_effect=['bad', 'good'])
            obj = types.SimpleNamespace(
                _screenshot_interval=types.SimpleNamespace(wait=Mock(), reset=Mock()),
                screenshot_methods={'fake': method},
                screenshot_adb=Mock(),
                check_screen_size=Mock(side_effect=[False, True]),
                check_screen_black=Mock(return_value=True),
                config=types.SimpleNamespace(script=types.SimpleNamespace(
                    device=types.SimpleNamespace(screenshot_method='fake'),
                    error=types.SimpleNamespace(save_error=False))))
            return obj, method
        run = perf.measure_run(ns['screenshot'])
        for enabled in ('0', '1'):
            with self.subTest(enabled=enabled), observe({'OAS_MULTIDAILY_PERF': enabled}) as logger:
                obj, method = device()
                self.assertEqual(run(obj), 'good')
                self.assertEqual(method.call_count, 2)
                self.assertEqual(obj.check_screen_black.call_count, 1)
                obj._screenshot_interval.wait.assert_called_once()
                if enabled == '1':
                    data = report(logger)
                    self.assertEqual(data['totals']['capture_attempts'], 2)
                    self.assertEqual(data['totals']['capture_failed'], 1)
                else:
                    logger.info.assert_not_called()
        with observe() as logger:
            obj, method = device()
            method.side_effect = OSError('backend failed')
            with self.assertRaisesRegex(OSError, 'backend failed'):
                run(obj)
            self.assertEqual(report(logger)['totals']['capture_failed'], 1)
            method.assert_called_once()


if __name__ == '__main__':
    unittest.main()
