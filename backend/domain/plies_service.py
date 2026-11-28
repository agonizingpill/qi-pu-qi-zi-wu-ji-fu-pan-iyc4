from sqlalchemy import select

from core.records import get, insert, need, scan, update
from domain.matches_model import matches
from domain.plies_model import plies


def game_rows(conn, game, lock=False):
    query = select(plies).where(plies.c.game == game).order_by(plies.c.number, plies.c.code)
    if lock:
        query = query.with_for_update()
    return [dict(row) for row in conn.execute(query).mappings()]


def rederive_gaps(conn, game):
    """按手次把累计棋钟秒数换算成相邻手的差秒，首手以开赛零点为基准。

    缺读数的手及其紧接的一手都无法确定差秒，gap 留空（待补）。
    返回值同时写回数据库，保证读数一旦补齐，相关两手一并恢复。
    """
    rows = game_rows(conn, game)
    previous_reading = 0.0
    previous_missing = False
    for row in rows:
        if row['clock_reading'] is None:
            # 缺读数的手本身没有差秒，并让紧接的一手也失去可减的前一读数。
            derived = None
            previous_missing = True
        elif previous_missing:
            derived = None
            previous_missing = False
            previous_reading = row['clock_reading']
        else:
            derived = round(float(row['clock_reading']) - float(previous_reading), 6)
            previous_reading = row['clock_reading']
        if row['gap'] != derived:
            update(conn, plies, row['code'], gap=derived)
            row['gap'] = derived
    return rows


def check_monotonic(rows, target_code, reading):
    """累计秒数只增不减：补读值不得越过前后手的读数。"""
    numbers = {row['code']: i for i, row in enumerate(rows)}
    index = numbers[target_code]
    predecessor = next((rows[i]['clock_reading'] for i in range(index - 1, -1, -1)
                        if rows[i]['clock_reading'] is not None), 0.0)
    successor = next((rows[i]['clock_reading'] for i in range(index + 1, len(rows))
                      if rows[i]['clock_reading'] is not None), None)
    need(reading >= predecessor, '棋钟累计秒数不得早于前一手读数')
    need(successor is None or reading <= successor, '棋钟累计秒数不得晚于后一手读数')


def is_pending(row):
    return row['clock_reading'] is None or row['gap'] is None


def list_plies(conn):
    return [{**row, 'clock_pending': is_pending(row)} for row in scan(conn, plies)]


def attach_ply(conn, user, data):
    g = get(conn, matches, data.game, lock=True)
    need(g['open'], '对局已封账')
    need(1 <= data.number <= 600 and 0 <= data.capture_claim <= 50, '棋钟或棋盘字段越界')
    rows = game_rows(conn, data.game, lock=True)
    need(not any(r['number'] == data.number for r in rows), '该对局已有此手次')
    reading = data.clock_reading
    if reading is None:
        stored_reading = None
    else:
        need(0 <= reading <= 86400, '棋钟累计秒数越界')
        prospective = sorted(rows + [{'code': data.code, 'number': data.number,
                                      'clock_reading': reading}],
                             key=lambda r: r['number'])
        check_monotonic(prospective, data.code, reading)
        stored_reading = float(reading)
    insert(conn, plies, code=data.code, game=data.game, number=data.number,
           clock_reading=stored_reading, gap=None,
           capture_claim=data.capture_claim, replayed=0,
           repeat_move=data.repeat_move, witness=False, adjudicated=False)
    return rederive_gaps(conn, data.game)


def correct_clock(conn, user, data):
    row = get(conn, plies, data.code, lock=True)
    need(get(conn, matches, row['game'])['open'], '对局已封账')
    need(not row['adjudicated'], '该手次已勘误封存，不能再改棋钟读数')
    need(0 <= data.clock_reading <= 86400, '棋钟累计秒数越界')
    rows = game_rows(conn, row['game'], lock=True)
    check_monotonic(rows, data.code, float(data.clock_reading))
    update(conn, plies, data.code, clock_reading=float(data.clock_reading))
    # 晚到的读数补齐后，按最新读数把整局差秒重算，涉及的两手一并出结果。
    return rederive_gaps(conn, row['game'])


def verify_replay(conn, user, data):
    r = get(conn, plies, data.ply, lock=True)
    need(get(conn, matches, r['game'])['open'] and not r['adjudicated'], '无法修改已勘误或冻结的手次')
    need(0 <= data.actual <= 50, '重放数量越界')
    return update(conn, plies, data.ply, replayed=data.actual, witness=True)
