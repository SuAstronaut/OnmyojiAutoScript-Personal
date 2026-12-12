"""Durable, role-bound starter checkpoints; never reuse daily progress."""

import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from tasks.AccountStarter.purchase import affordable, spec


class StarterStateError(RuntimeError):
    pass


class StarterProgress:
    def __init__(self, directory, identity):
        if not isinstance(identity, str) or not identity.strip():
            raise StarterStateError('起号进度必须绑定明确的角色身份')
        self.identity = identity.strip()
        self.directory = Path(directory)
        key = hashlib.sha256(self.identity.encode('utf8')).hexdigest()
        self.path = self.directory / (key + '.json')
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding='utf8'))
            except (ValueError, OSError) as exc:
                raise StarterStateError('起号断点读取失败，保留原文件') from exc
            if not isinstance(self.data, dict):
                raise StarterStateError('起号断点不是有效对象，禁止重建')
            self._validate()
            if self.data.get('identity') != self.identity or self.data.get('version') != 1:
                raise StarterStateError('起号进度身份或版本不一致，禁止重建')
        else:
            self.data = {
                'version': 1,
                'identity': self.identity,
                'steps': {},
                'tutorial_experience': 0,
                'normal_experience': 0,
                'purchase': {'status': 'not_submitted'},
                'events': [],
            }

    def _validate(self):
        data = self.data
        if (
            not isinstance(data.get('steps'), dict)
            or not isinstance(data.get('events'), list)
            or any(
                not isinstance(step, dict) or step.get('status') not in ('done', 'started')
                for step in data['steps'].values()
            )
            or any(
                type(data.get(key)) is not int or not 0 <= data[key] <= cap
                for key, cap in (('tutorial_experience', 1), ('normal_experience', 2))
            )
            or (data['normal_experience'] and not data['tutorial_experience'])
            or not isinstance(data.get('purchase'), dict)
            or data['purchase'].get('status') not in ('not_submitted', 'opening', 'submitted', 'confirmed')
        ):
            raise StarterStateError('起号断点字段无效，未重建进度')

    def require_resolved_purchase(self):
        if self.data['purchase']['status'] in ('opening', 'submitted'):
            raise StarterStateError('上次礼包操作结果不明，请核对勾玉和库存，禁止再次提交')

    def save(self):
        self._validate()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.data['updated_at'] = datetime.now().astimezone().isoformat()
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                'w', encoding='utf8', dir=self.directory, suffix='.tmp', delete=False
            ) as f:
                temporary = Path(f.name)
                json.dump(self.data, f, ensure_ascii=False, indent=2, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def done(self, step):
        return self.data['steps'].get(step, {}).get('status') == 'done'

    def mark(self, step, **evidence):
        if self.done(step):
            return
        self.data['steps'][step] = {'status': 'done', 'evidence': evidence}
        self.save()

    def begin_step(self, step, **evidence):
        old = self.data['steps'].get(step, {})
        if old.get('status') in ('started', 'done'):
            raise StarterStateError(f'{step} 已开始或完成，不能重复提交')
        self.data['steps'][step] = {'status': 'started', 'evidence': evidence}
        self.save()

    def record_victory(self, kind, evidence):
        limits = {'tutorial_experience': 1, 'normal_experience': 2}
        if kind not in limits or not evidence:
            raise StarterStateError('经验妖怪必须有明确胜利证据')
        if kind == 'normal_experience' and not self.data['tutorial_experience']:
            raise StarterStateError('首次经验未确认胜利')
        if self.data[kind] >= limits[kind]:
            raise StarterStateError('经验妖怪已确认场次不得重复累计')
        self.data[kind] += 1
        self.data['events'].append({'kind': kind, 'victory': evidence})
        self.save()

    def can_collect_achievements(self, insufficient_ap_confirmed):
        return (
            bool(insufficient_ap_confirmed) and self.done('insufficient_ap') and not self.done('achievements')
        )

    def begin_achievement_batch(self, insufficient_ap_confirmed):
        if not self.can_collect_achievements(insufficient_ap_confirmed):
            raise StarterStateError('成就只能在确认体力不足后领取一次')
        old = self.data['steps'].get('achievements', {})
        if old.get('status') == 'started':
            raise StarterStateError('成就领取曾中断，需核对现场，不能重新开启一批')
        self.data['steps']['achievements'] = {'status': 'started', 'trigger': 'insufficient_ap'}
        self.save()

    def begin_event_open(self, jade, remaining_before, evidence):
        """Durable guard even if an unexpected first SKU tap spends directly."""
        if (
            not affordable('oni_30', jade)
            or type(remaining_before) is not int
            or remaining_before < 1
            or not evidence
        ):
            raise StarterStateError('限时礼包打开前余额/库存未确认')
        if not self.done('achievements'):
            raise StarterStateError('礼包购买须在成就收尾后')
        old = self.data['purchase']
        if old['status'] == 'confirmed' and old.get('pack') == 'oni_30':
            self.data.setdefault('purchase_history', []).append(dict(old))
        elif old['status'] != 'not_submitted':
            raise StarterStateError('礼包已有未确认提交，禁止再次打开消费')
        self.data['purchase'] = {
            'status': 'opening',
            'pack': 'oni_30',
            'jade_before': jade,
            'remaining_before': remaining_before,
            'opening_evidence': evidence,
        }
        self.save()

    def submit_purchase(self, jade, evidence, pack='newbie_498', remaining_before=1, quantity=1):
        old = self.data['purchase']
        opening = (
            old['status'] == 'opening'
            and pack == 'oni_30'
            and old.get('pack') == pack
            and old.get('jade_before') == jade
            and old.get('remaining_before') == remaining_before
        )
        if pack not in ('newbie_498', 'oni_30') or (pack == 'oni_30' and not opening):
            raise StarterStateError('商品未知或未登记限时礼包打开记录')
        if old['status'] != 'not_submitted' and not opening:
            raise StarterStateError('礼包已提交或已购买，禁止再次提交')
        item = spec(pack)
        if not affordable(pack, jade):
            raise StarterStateError('勾玉不足所选礼包的购买条件')
        if (
            type(remaining_before) is not int
            or remaining_before < 1
            or not evidence
            or type(quantity) is not int
            or not 1 <= quantity <= remaining_before
            or jade < item['price'] * quantity
        ):
            raise StarterStateError('购买前必须确认剩余次数及证据')
        if pack == 'newbie_498' and (remaining_before != 1 or quantity != 1):
            raise StarterStateError('常规礼包剩余次数必须为1')
        if not self.done('achievements'):
            raise StarterStateError('礼包购买须在成就收尾后')
        self.data['purchase'] = {
            'status': 'submitted',
            'jade_before': jade,
            'pack': str(getattr(pack, 'value', pack)),
            'title': item['title'],
            'price': item['price'],
            'quantity': quantity,
            'total_price': item['price'] * quantity,
            'remaining_before': remaining_before,
            'evidence': evidence,
        }
        self.save()  # Must precede the first input that could spend jade.

    def confirm_purchase(self, jade_after, remaining, evidence):
        p = self.data['purchase']
        expected_remaining = p.get('remaining_before', 1) - p.get('quantity', 1)
        if (
            type(jade_after) is not int
            or jade_after < 0
            or type(remaining) is not int
            or p['status'] != 'submitted'
            or p['jade_before'] - jade_after != p.get('total_price', p.get('price', 498))
            or remaining != expected_remaining
            or not evidence
        ):
            raise StarterStateError('礼包扣款和剩余次数未联合确认，不能报告购买成功')
        p.update(status='confirmed', jade_after=jade_after, result_evidence=evidence)
        self.save()
