"""Per-learner demo date, derived only from committed next-day commands."""


def current_day(c,learner,real_day):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='l_commands'").fetchone():return real_day
    row=c.execute("SELECT max(json_extract(response_json,'$.day')) FROM l_commands WHERE learner=? AND operation='advance_learning_day'",(learner,)).fetchone()
    return max(real_day,row[0]) if row and row[0] else real_day
