from fastapi import HTTPException

from core.queueing import submit, result
from core.records import get, insert, need
from domain.matches_model import matches
from domain.plies_model import plies
from domain.plies_service import is_pending
from domain.referee_flags_model import referee_flags


def triage(conn, user, data):
    row = get(conn, plies, data.ply)
    need(get(conn, matches, row['game'])['open'], '对局已封账')
    # 缺读数的手和紧接的一手都待补，读数补齐并重算出差秒前不进入模型筛查。
    need(not is_pending(row), '棋钟读数待补，相关两手补齐后再筛查')
    # 快照提交时的累计读数与派生差秒，用于在留存签条时识别晚到的旧计算。
    return submit(user, {'source': row, 'clock_reading': row['clock_reading'], 'gap': row['gap']})


def attach_flag(conn, user, data):
    outcome = result(user, data.token)
    snapshot = outcome['input']['source']
    metrics = outcome['result']
    current = get(conn, plies, snapshot['code'])
    need(not current['adjudicated'], '原件已经勘误')
    # 补读可能改变了差秒：旧计算晚回来也不能顶掉按最新读数作出的判断。
    if current['clock_reading'] != outcome['input']['clock_reading'] or \
            current['gap'] != outcome['input']['gap']:
        raise HTTPException(409, detail='棋钟读数已更正，请按最新读数重新筛查')
    return insert(conn, referee_flags, code=data.code, ply=current['code'], reason=metrics['label'],
                  holdout=metrics['held_accuracy'], token=data.token)
