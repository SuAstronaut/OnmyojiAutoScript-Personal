"""跨进程共享的任务运行状态，与每个账号的续做断点分开保存。"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import math
import os
from pathlib import Path
import sys
from uuid import uuid4

from filelock import FileLock
import psutil

from module.config.atomicwrites import atomic_write
from module.exception import RequestHumanTakeover


class RuntimeRegistryError(RequestHumanTakeover):
    """无法安全判断或更新运行状态，保留现场。"""


def _read(path: Path) -> dict:
    try:
        with path.open(encoding='utf-8-sig') as stream:
            entries = json.load(stream)
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise RuntimeRegistryError(f'运行记录损坏，已保留原文件：{path}') from exc
    if not isinstance(entries, dict) or not all(_valid_row(row) for row in entries.values()):
        raise RuntimeRegistryError(f'运行记录格式异常，已保留原文件：{path}')
    return entries


def _valid_row(row) -> bool:
    if not isinstance(row, dict) or row.get('status') not in ('running', 'completed'):
        return False
    completed = row['status'] == 'completed'
    return (row.get('completed', completed) is completed
            and isinstance(row.get('returngift_enable', False), bool))


def _exited(row: dict) -> bool:
    """只在能够证明原进程已经退出时返回 True。旧记录可能仅有 PID。"""
    pid = row.get('pid')
    if type(pid) is not int or pid <= 0:
        return False
    try:
        process = psutil.Process(pid)
        if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
            return True
        started = row.get('create_time')
        if type(started) not in (int, float) or not math.isfinite(started) or started <= 0:
            return False
        # 相同 PID 可能已分配给新进程。时间戳比较不能使用相对误差。
        return not math.isclose(process.create_time(), started, abs_tol=0.01, rel_tol=0)
    except psutil.NoSuchProcess:
        return True
    except (psutil.Error, OSError, ValueError, OverflowError):
        return False


@contextmanager
def _edit(path: Path, *, prune: bool = False):
    # 锁文件单独保留，原子替换 JSON 不改变互斥对象。只在锁内检查和修改当前版本。
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + '.registry.lock', timeout=10):
            rows = _read(path)
            original = deepcopy(rows)
            if prune:
                for key, row in original.items():
                    if row['status'] == 'running' and _exited(row):
                        del rows[key]
            yield rows
            if rows != original:
                with atomic_write(path, mode='w', encoding='utf-8', overwrite=True) as stream:
                    json.dump(rows, stream, ensure_ascii=False, indent=2, allow_nan=False)
    except (OSError, ValueError) as exc:
        raise RuntimeRegistryError(f'无法安全更新运行记录：{path} ({exc})') from exc


def _path(config_root, task_name: str) -> Path:
    name = 'daily' if task_name == 'MultiDailyAltAcc' else task_name.lower()
    return Path(config_root) / 'tasks_config' / f'{name}_progress.json'


def daily_returngift_running(config_root) -> bool:
    with _edit(_path(config_root, 'MultiDailyAltAcc'), prune=True) as rows:
        return any(row['status'] == 'running' and row.get('returngift_enable', False)
                   for row in rows.values())


@dataclass(frozen=True)
class RuntimeRun:
    """一轮执行持有一个不可变的登记凭据，旧轮的 finally 无权结束后续任务。"""

    path: Path
    key: str
    pid: int
    create_time: float
    generation: str
    run_id: str

    def _owns(self, row: dict) -> bool:
        return (os.getpid() == self.pid and row.get('run_id') == self.run_id
                and row.get('generation') == self.generation and row.get('pid') == self.pid
                and row.get('create_time') == self.create_time)

    def set_returngift(self, enabled: bool) -> None:
        with _edit(self.path) as rows:
            row = rows.get(self.key, {})
            if not self._owns(row) or row['status'] != 'running':
                raise RuntimeRegistryError('当前日常任务已失去运行登记，停止更新回礼状态')
            row['returngift_enable'] = enabled

    def finish(self) -> None:
        # 在 finally 中写盘失败时保留原异常，让设备重启或人工接管逻辑照常处理。
        pending_error = sys.exc_info()[0]
        try:
            with _edit(self.path) as rows:
                row = rows.get(self.key, {})
                if self._owns(row) and row['status'] == 'running':
                    row.update(status='completed', completed=True, completed_time=datetime.now().isoformat())
        except RuntimeRegistryError:
            if pending_error is None:
                raise
            logging.getLogger(__name__).exception('任务异常退出时无法保存完成状态')

    def claim_completed_batch(self) -> bool:
        """原有关机检查只消费一次已全部完成的批次，禁止旧任务清掉新登记。"""
        with _edit(self.path) as rows:
            if not self._owns(rows.get(self.key, {})):
                return False
            if not all(r['status'] == 'completed' and r.get('completed') is True for r in rows.values()):
                return False
            rows.clear()
            return True


def start_run(config, task_name: str) -> RuntimeRun:
    name = config.config_name
    store = config.store
    pid = os.getpid()
    run = RuntimeRun(_path(store.config_root, task_name), f'config_{name}', pid,
                     psutil.Process(pid).create_time(), config.generation, uuid4().hex)
    # 配置重建后拒绝旧会话重新登记。固定锁序为配置身份锁 → 运行表锁。
    manager = store.generation
    with manager._validation_lock():
        record = manager.read_active_generation(name)
        if (not record or record.state != 'active' or record.generation != run.generation
                or not manager._config_path(name).is_file()):
            raise RuntimeRegistryError(f'{name} 配置身份已变化，无法登记任务')
        with _edit(run.path, prune=True) as rows:
            other = rows.get(run.key)
            if other and other['status'] == 'running' and (
                other.get('pid') != run.pid or other.get('create_time') != run.create_time
            ):
                raise RuntimeRegistryError(f'{name} 仍有其他任务未确认退出，保留原运行记录')
            rows[run.key] = dict(status='running', completed=False, task_name=task_name,
                                 start_time=datetime.now().isoformat(), pid=run.pid,
                                 create_time=run.create_time, generation=run.generation,
                                 run_id=run.run_id, returngift_enable=False)
    return run
