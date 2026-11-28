"""棋钟累计读数 → 相邻差秒、待补、补读、旧计算防顶、中断恢复的端到端测试。

用 SQLite 内存库和假 broker 跑，不依赖外部 Postgres/Redis：
    cd backend && python -m unittest discover -s tests -v
"""
import json
import os
import tempfile
import unittest

_DB_FD, _DB_PATH = tempfile.mkstemp(prefix='kifu-test-', suffix='.sqlite')
os.environ.setdefault('DATABASE_URL', f'sqlite+pysqlite:///{_DB_PATH}')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')
os.environ.setdefault('SEED_DEMO', 'false')

from fastapi import HTTPException
from sqlalchemy import select

from core.db import engine, metadata, transaction
from core import queueing
from core import worker as worker_module
from domain import plies_service, referee_flags_service
from domain.plies_model import plies
from domain.matches_model import matches
from domain.referee_flags_model import referee_flags
from domain.plies_schemas import AttachPly, CorrectClock


OPERATOR = {'sub': 'operator@demo.test', 'role': 'operator'}
REVIEWER = {'sub': 'reviewer@demo.test', 'role': 'reviewer'}


class FakeBroker:
    def __init__(self):
        self.keys = {}
        self.queues = {}

    def ping(self):
        return True

    def set(self, key, value, ex=None):
        self.keys[key] = value

    def get(self, key):
        return self.keys.get(key)

    def rpush(self, queue, item):
        self.queues.setdefault(queue, []).append(item)
        return len(self.queues[queue])

    def lpush(self, queue, item):
        self.queues.setdefault(queue, []).insert(0, item)
        return len(self.queues[queue])

    def lrange(self, queue, start, end):
        values = self.queues.get(queue, [])
        return values[start:] if end == -1 else values[start:end + 1]

    def lrem(self, queue, count, item):
        values = self.queues.setdefault(queue, [])
        try:
            values.remove(item)
            return 1
        except ValueError:
            return 0

    def blmove(self, source, destination, timeout, src, dest):
        values = self.queues.get(source, [])
        if not values:
            return None
        item = values.pop(0)
        self.queues.setdefault(destination, []).append(item)
        return item

    def pipeline(self):
        outer = self

        class Pipe:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *exc):
                return False

            def set(self_inner, key, value, ex=None):
                outer.set(key, value)

            def rpush(self_inner, queue, item):
                outer.rpush(queue, item)

            def lpush(self_inner, queue, item):
                outer.lpush(queue, item)

            def lrem(self_inner, queue, count, item):
                outer.lrem(queue, count, item)

            def execute(self_inner):
                return []

        return Pipe()


class ClockWorkflowTest(unittest.TestCase):
    def setUp(self):
        metadata.drop_all(engine)
        metadata.create_all(engine)
        self.broker = FakeBroker()
        queueing.broker = self.broker
        worker_module.broker = self.broker
        self._patch_calculate()
        with transaction() as conn:
            conn.execute(matches.insert().values(
                code='G-1', white='白', black='黑', round_no=1, open=True))

    def _patch_calculate(self):
        def fake_calculate(payload):
            source = payload['source']
            return {'label': '正常', 'held_accuracy': 0.9,
                    'margin': [0.1, 0.2, 0.3], 'n_holdout': 27,
                    'seen_gap': source['gap']}
        worker_module.calculate = fake_calculate

    def attach(self, code, number, reading, claim=1, repeat=False, game='G-1'):
        return plies_service.attach_ply(
            self.conn, OPERATOR,
            AttachPly(code=code, game=game, number=number,
                      clock_reading=reading, capture_claim=claim, repeat_move=repeat))

    def row(self, code):
        with transaction() as conn:
            return dict(conn.execute(select(plies).where(plies.c.code == code)).mappings().one())

    def test_first_ply_gap_counts_from_zero_and_adjacent_differences(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, 25.0)
            self.attach('P3', 3, 25.0 + 7.5)
        self.assertEqual(self.row('P1')['gap'], 10.0)   # 首手从开赛零点算
        self.assertEqual(self.row('P2')['gap'], 15.0)
        self.assertEqual(self.row('P3')['gap'], 7.5)

    def test_missing_reading_marks_both_ply_and_next_pending(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, None)          # 棋钟读数缺抄
            self.attach('P3', 3, 40.0)          # 紧接的一手同样待补
            self.attach('P4', 4, 55.0)
            listing = {r['code']: r for r in plies_service.list_plies(conn)}
        self.assertIsNone(self.row('P2')['clock_reading'])
        self.assertIsNone(self.row('P2')['gap'])
        self.assertIsNone(self.row('P3')['gap'])        # 差秒无法确定
        self.assertTrue(listing['P2']['clock_pending'])
        self.assertTrue(listing['P3']['clock_pending'])
        self.assertFalse(listing['P1']['clock_pending'])
        self.assertFalse(listing['P4']['clock_pending'])
        self.assertEqual(self.row('P4')['gap'], 15.0)   # 用上一个有效读数 40 算

    def test_triage_rejects_pending_plies(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, None)
            self.attach('P3', 3, 40.0)
            for code in ('P2', 'P3'):
                with self.assertRaises(HTTPException) as ctx:
                    referee_flags_service.triage(conn, OPERATOR, type('D', (), {'ply': code})())
                self.assertEqual(ctx.exception.status_code, 409)
                self.assertIn('待补', ctx.exception.detail)

    def test_late_reading_repairs_both_plies_together(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, None)
            self.attach('P3', 3, 40.0)
            # 晚到的棋钟记录：补齐第 2 手，两手一并出判断
            plies_service.correct_clock(conn, OPERATOR,
                                        CorrectClock(code='P2', clock_reading=30.0))
        self.assertEqual(self.row('P2')['gap'], 20.0)
        self.assertEqual(self.row('P3')['gap'], 10.0)
        self.assertFalse(plies_service.is_pending(self.row('P2')))
        self.assertFalse(plies_service.is_pending(self.row('P3')))
        # 补齐后 triage 放行，并按最新差秒进模型
        with transaction() as conn:
            queued = referee_flags_service.triage(conn, OPERATOR, type('D', (), {'ply': 'P3'})())
        self.run_worker_once()
        raw = json.loads(self.broker.get('compute:' + queued['token']))
        self.assertEqual(raw['status'], 'ready')
        self.assertEqual(raw['input']['gap'], 10.0)
        self.assertEqual(raw['input']['clock_reading'], 40.0)
        self.assertEqual(raw['result']['seen_gap'], 10.0)

    def test_monotonic_cumulative_seconds_are_enforced(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, 30.0)
            self.attach('P3', 3, 40.0)
            with self.assertRaises(HTTPException) as ctx:
                plies_service.correct_clock(conn, OPERATOR,
                                            CorrectClock(code='P2', clock_reading=50.0))
            self.assertIn('后一手', ctx.exception.detail)
            with self.assertRaises(HTTPException) as ctx:
                plies_service.correct_clock(conn, OPERATOR,
                                            CorrectClock(code='P2', clock_reading=5.0))
            self.assertIn('前一手', ctx.exception.detail)

    def test_stale_computation_cannot_attach_after_correction(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, 30.0)
            queued = referee_flags_service.triage(conn, OPERATOR, type('D', (), {'ply': 'P2'})())
            token = queued['token']
            # worker 算出旧差秒 20
            self.run_worker_once()
            old = json.loads(self.broker.get('compute:' + token))
            self.assertEqual(old['status'], 'ready')
            # 与此同时补读把第 2 手改成累计 24 → 新差秒 14
            plies_service.correct_clock(conn, OPERATOR,
                                        CorrectClock(code='P2', clock_reading=24.0))
            with self.assertRaises(HTTPException) as ctx:
                referee_flags_service.attach_flag(
                    conn, OPERATOR, type('D', (), {'code': 'FLAG-1', 'token': token})())
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertIn('重新筛查', ctx.exception.detail)
            self.assertEqual(conn.execute(select(referee_flags)).all(), [])

    def test_fresh_computation_attaches_with_latest_reading(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, 30.0)
            plies_service.correct_clock(conn, OPERATOR,
                                        CorrectClock(code='P2', clock_reading=24.0))
            queued = referee_flags_service.triage(conn, OPERATOR, type('D', (), {'ply': 'P2'})())
            self.run_worker_once()
            notice = referee_flags_service.attach_flag(
                conn, OPERATOR, type('D', (), {'code': 'FLAG-2', 'token': queued['token']})())
            self.assertEqual(notice['ply'], 'P2')
            self.assertEqual(notice['reason'], '正常')

    def test_correction_refuses_adjudicated_and_closed_match(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            conn.execute(plies.update().where(plies.c.code == 'P1').values(adjudicated=True))
            with self.assertRaises(HTTPException) as ctx:
                plies_service.correct_clock(conn, OPERATOR,
                                            CorrectClock(code='P1', clock_reading=12.0))
            self.assertIn('勘误', ctx.exception.detail)
            conn.execute(plies.update().where(plies.c.code == 'P1').values(adjudicated=False))
            conn.execute(matches.update().values(open=False))
            with self.assertRaises(HTTPException) as ctx:
                plies_service.correct_clock(conn, OPERATOR,
                                            CorrectClock(code='P1', clock_reading=12.0))
            self.assertIn('封账', ctx.exception.detail)

    def test_consecutive_missing_readings_and_partial_repair(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            self.attach('P2', 2, None)
            self.attach('P3', 3, None)
            self.attach('P4', 4, 50.0)
            listing = {r['code']: r for r in plies_service.list_plies(conn)}
        self.assertTrue(all(listing[c]['clock_pending'] for c in ('P2', 'P3', 'P4')))
        # 只补 P2：P3 仍缺，P4 仍被 P3 拖住，只有 P2 恢复
        with transaction() as conn:
            plies_service.correct_clock(conn, OPERATOR,
                                        CorrectClock(code='P2', clock_reading=20.0))
        self.assertEqual(self.row('P2')['gap'], 10.0)
        self.assertIsNone(self.row('P3')['gap'])
        self.assertIsNone(self.row('P4')['gap'])
        # 两张更正单都补齐后，整链接通，全部按最新读数算齐
        with transaction() as conn:
            plies_service.correct_clock(conn, OPERATOR,
                                        CorrectClock(code='P3', clock_reading=35.0))
        self.assertEqual(self.row('P3')['gap'], 15.0)
        self.assertEqual(self.row('P4')['gap'], 15.0)
        with transaction() as conn:
            listing = {r['code']: r for r in plies_service.list_plies(conn)}
        self.assertFalse(any(r['clock_pending'] for r in listing.values()))

    def test_worker_interruption_requeues_and_finishes(self):
        with transaction() as conn:
            self.conn = conn
            self.attach('P1', 1, 10.0)
            queued = referee_flags_service.triage(conn, OPERATOR, type('D', (), {'ply': 'P1'})())
        token = queued['token']
        # 模拟任务已被取走到 processing 后 worker 崩溃
        self.broker.blmove(queueing.QUEUE, f'{queueing.QUEUE}:processing',
                           timeout=0, src='LEFT', dest='RIGHT')
        self.assertEqual(self.broker.lrange(queueing.QUEUE, 0, -1), [])
        recovered = worker_module.recover_interrupted()
        self.assertEqual(recovered, 1)
        self.assertEqual(len(self.broker.lrange(queueing.QUEUE, 0, -1)), 1)
        # 恢复后接着用已收的读数算完
        self.run_worker_once()
        done = json.loads(self.broker.get('compute:' + token))
        self.assertEqual(done['status'], 'ready')
        self.assertEqual(done['result']['seen_gap'], 10.0)

    def run_worker_once(self):
        item = self.broker.blmove(queueing.QUEUE, f'{queueing.QUEUE}:processing',
                                  timeout=0, src='LEFT', dest='RIGHT')
        if item is None:
            return
        job = json.loads(item)
        status = {'owner': job['owner'], 'input': job['input']}
        status.update(status='ready', result=worker_module.calculate(job['input']))
        self.broker.set('compute:' + job['token'], json.dumps(status, allow_nan=False))
        self.broker.lrem(f'{queueing.QUEUE}:processing', 1, item)


if __name__ == '__main__':
    unittest.main()
