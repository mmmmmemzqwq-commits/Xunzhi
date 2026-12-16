"""Bounded, exact rule checks only. Unsupported answers are never marked wrong."""
from pathlib import Path
import sys

BANK_ROOT=Path(__file__).resolve().parent.parent/'题库基础包'
if str(BANK_ROOT) not in sys.path: sys.path.insert(0,str(BANK_ROOT))
from bank import expression, _is_collected_linear


def evaluate_answer(snapshot, answer):
    unsupported={'status':'unsupported','correct':None}
    try:
        rule=snapshot['grading']; kind=rule['kind']; expected=rule['value']
        ids={o['id'] for o in snapshot.get('options',[])}
        if kind=='choice':
            if not isinstance(answer,str) or answer not in ids or expected not in ids: return unsupported
            correct=answer==expected
        elif kind=='multiple_choice':
            for value in (answer,expected):
                if (not isinstance(value,list) or not value or not all(isinstance(v,str) for v in value)
                    or len(value)!=len(set(value)) or not set(value)<=ids): return unsupported
            correct=set(answer)==set(expected)
        elif kind in ('number','linear_expression'):
            if not isinstance(answer,str) or not isinstance(expected,str): return unsupported
            actual,target=expression(answer),expression(expected)
            if kind=='number' and (actual[0] or target[0]): return unsupported
            correct=actual==target
            if kind=='linear_expression' and rule.get('require_collected'):
                correct=correct and _is_collected_linear(answer)
        else:
            return unsupported
        return {'status':'graded','correct':bool(correct)}
    except (KeyError,TypeError,ValueError,SyntaxError,ZeroDivisionError,OverflowError,RecursionError):
        return unsupported
