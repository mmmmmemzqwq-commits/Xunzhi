"""Strict human-confirmed course mapping and rubric; no source-label inference."""
from copy import deepcopy
from fractions import Fraction
from .identity import AccessError
from .models import identifier
from .questions import _text,_number


def validate_mapping(mapping,catalog,taxonomy):
    if not isinstance(mapping,dict) or set(mapping)!={'skills','primary_skill','question_type_id','family_id'}:
        raise AccessError('practice_mapping_required')
    skills=mapping['skills'];known={s['id'] for s in catalog['skills']}
    if (not isinstance(skills,list) or not 1<=len(skills)<=64 or not all(isinstance(s,str) for s in skills)
            or len(set(skills))!=len(skills) or not set(skills)<=known or mapping['primary_skill'] not in skills):
        raise AccessError('practice_mapping_unconfirmed')
    for field in ('question_type_id','family_id'):
        if mapping[field] is not None:
            try:identifier(mapping[field])
            except ValueError:raise AccessError('practice_mapping_unconfirmed') from None
    typ=mapping['question_type_id']
    if typ is not None and not any(t['id']==typ and mapping['primary_skill'] in t['skill_ids'] for t in taxonomy['types']):
        raise AccessError('practice_type_unconfirmed')
    return deepcopy(mapping)


def validate_rubric(rubric,scores):
    if (not isinstance(rubric,dict) or set(rubric)!={'max_score','criteria'} or not _number(rubric['max_score'],positive=True)
            or rubric['max_score']>10000 or not isinstance(rubric['criteria'],list) or not 1<=len(rubric['criteria'])<=32):
        raise AccessError('invalid_practice_rubric')
    ids={};total=Fraction(0)
    for r in rubric['criteria']:
        if not isinstance(r,dict) or set(r)!={'criterion_id','points','description'}:raise AccessError('invalid_practice_rubric')
        try:identifier(r['criterion_id'])
        except ValueError:raise AccessError('invalid_practice_rubric') from None
        if r['criterion_id'] in ids or not _number(r['points'],positive=True) or not _text(r['description'],2000):
            raise AccessError('invalid_practice_rubric')
        ids[r['criterion_id']]=r['points'];total+=Fraction(str(r['points']))
    if total!=Fraction(str(rubric['max_score'])):raise AccessError('practice_rubric_total_mismatch')
    if scores is None:return deepcopy(rubric),None,None,'pending'
    if not isinstance(scores,list) or len(scores)!=len(ids):raise AccessError('invalid_practice_scores')
    seen=set();score=Fraction(0)
    for s in scores:
        if (not isinstance(s,dict) or set(s)!={'criterion_id','score'} or not isinstance(s['criterion_id'],str)
                or s['criterion_id'] not in ids or s['criterion_id'] in seen or not _number(s['score'])
                or s['score']>ids[s['criterion_id']]):raise AccessError('invalid_practice_scores')
        seen.add(s['criterion_id']);score+=Fraction(str(s['score']))
    value=float(score)
    return deepcopy(rubric),deepcopy(scores),value,'correct' if score==total else 'incorrect' if not score else 'partial'
