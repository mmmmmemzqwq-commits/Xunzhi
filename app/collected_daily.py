"""Source-preserving adapter. No core approval or invented skill mapping."""
def snapshot(library,qid,*,demo_pending=None):
    q=library.raw(qid)
    if q.get('review_status')!='approved' and not (library.demo_pending and demo_pending is not False):raise ValueError('待审来源题仅限演示模式。')
    if not library.allowed(q) or library.content_notice(q):raise ValueError('来源题目前不满足日练条件。')
    if q.get('question_type') not in ('choice','written'):raise ValueError('该来源题型暂未接入日练。')
    return {'id':'collected:'+q['id'],'stem':q['stem'],'options':q.get('options',[]),
            'question_type':q['question_type'],'media':q.get('media',[]),
            'answer':{'kind':'choice' if q.get('options') else 'written','value':q['answer']},
            'explanation':[q['explanation']] if q.get('explanation') else ['来源未提供解析，请结合教材核对。'],
            'primary_skill':None,'skills':[],'family_id':'collected:'+q['content_hash'],
            'difficulty':1,'pool':'practice','purpose':'practice','knowledge':q.get('knowledge',[]),
            'source_ref':{'namespace':'collected','question_id':q['id'],'content_hash':q['content_hash']},
            'sources':q.get('sources',[]),'review_status':q['review_status'],'demo_only':q['review_status']!='approved'},q['content_hash']

def candidates(library,*,limit=400,exclude=(),demo_pending=None):
    from contextlib import closing
    excluded=set(exclude)
    with closing(library.connect()) as c:
        rows=c.execute('''SELECT id FROM questions WHERE eligible=1 AND stage='junior' AND grade=7
            AND status IN ('approved',?) ORDER BY id''',('pending' if library.demo_pending else 'approved',)).fetchall()
    out=[]
    for row in rows:
        if 'collected:'+row[0] in excluded:continue
        try:q,_=snapshot(library,row[0],demo_pending=demo_pending)
        except ValueError:continue
        out.append({k:v for k,v in q.items() if k not in ('answer','explanation','media')})
        if len(out)>=limit:break
    return out
