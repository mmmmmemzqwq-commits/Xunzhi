"""Per-learner budgets, independent of a fixed in-progress assignment."""
from contextlib import nullcontext
MAX_DAILY=20

def get_settings(storage,learner,*,default=5,connection=None):
    with (nullcontext(connection) if connection is not None else storage.db()) as c:
        row=c.execute('SELECT value FROM d_control WHERE key=?',('daily_count:'+learner,)).fetchone()
    return {'daily_count':int(row[0]) if row else default,'minimum':1,'maximum':MAX_DAILY}

def save_settings(storage,learner,count):
    if type(count) is not int or not 1<=count<=MAX_DAILY:raise ValueError('每日题量须为1–20的整数。')
    with storage.db(True) as c:
        if not c.execute('SELECT 1 FROM d_learners WHERE id=?',(learner,)).fetchone():raise ValueError('学习会话不存在。')
        c.execute('INSERT OR REPLACE INTO d_control VALUES(?,?)',('daily_count:'+learner,str(count)))
    return get_settings(storage,learner)
