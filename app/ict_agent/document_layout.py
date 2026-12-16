"""Offline layout for authorized document projections, never an authorization gate."""
from datetime import datetime,timezone
from html import escape
import math

from .models import ArtifactRef
from .printing import _assets,_rich,_points,PrintError


def _timestamp(value):
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=253402300799:
        raise PrintError('document_generation_time_invalid')
    return datetime.fromtimestamp(value,timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def _score(value):
    if value is None:return '待评价'
    if type(value) not in (int,float) or not math.isfinite(value) or value<0:
        raise PrintError('document_score_invalid')
    return _points(value)


def _answer(value,typ):
    if typ=='judgment' and isinstance(value,str) and value in ('true','false'):
        return '正确（√）' if value=='true' else '错误（×）'
    if isinstance(value,list) and all(isinstance(v,str) for v in value):return '、'.join(value)
    if not isinstance(value,str):raise PrintError('document_answer_invalid')
    return value


def build_document_html(document,*,generated_at,media,explanations):
    stamp=_timestamp(generated_at)
    if (not isinstance(document,dict) or document.get('type')!='pdf_document_snapshot_v1'
            or document.get('variant') not in ('student','teacher','feedback')):
        raise PrintError('document_projection_invalid')
    variant=document['variant']
    try:
        items=[q for s in document['sections'] for q in s['items']]
        numbers=[q['number'] for q in items]
        basis=[ArtifactRef.from_dict(r) for r in document['basis_refs']]
        limit=256 if document.get('source',{}).get('whole') is True else 64
        if not 1<=len(items)<=limit or len(numbers)!=len(set(numbers)) or not basis:
            raise PrintError('document_projection_invalid')
        if variant=='teacher':
            keys={r['number']:r for r in document['teacher_key']}
            if len(keys)!=len(document['teacher_key']) or set(keys)!=set(numbers):raise PrintError('document_key_incomplete')
        if variant=='feedback':
            feedback=document['feedback'];feedbacks={r['number']:r for r in feedback['items']}
            if feedback.get('correction_pending') is not False or len(feedbacks)!=len(feedback['items']) or set(feedbacks)!=set(numbers):
                raise PrintError('document_feedback_not_current')
    except (KeyError,TypeError,ValueError) as error:
        if isinstance(error,PrintError):raise
        raise PrintError('document_projection_invalid') from None
    css,js=_assets()

    def figures(rows):
        chunks=[]
        for fig in rows:
            if fig.get('role') not in ('question','figure'):raise PrintError('private_media_in_student_paper')
            ref=ArtifactRef.from_dict(fig['image_ref']);url=media.get(ref.token)
            if not isinstance(url,str) or not url.startswith(('data:image/png;base64,','data:image/jpeg;base64,')):
                raise PrintError('print_media_unavailable')
            chunks.append('<figure><img alt="题目图示" src="'+escape(url,quote=True)+'"></figure>')
        return ''.join(chunks)

    title=escape(document['title'])
    subtitles=dict(student='学生练习资料',teacher='教师答案与评分细则',feedback='已公开反馈')
    body=['<header><div class="brand">循知 · 个性化作业</div><h1>'+title+'</h1><h2>'+subtitles[variant]+'</h2>',
          '<div class="meta">生成时间 '+stamp+'</div>',
          '<div class="meta">来源版本 v'+str(basis[0].version)+' · '+basis[0].digest[:12]+'</div>',
          '<div class="notice">'+escape(document['banner'])+'。本地文档快照，成绩以最新发布记录为准。</div></header>']
    if variant=='student':
        body.append('<div class="identity">姓名：________________　班级：________________　日期：____________</div>')
    if variant=='feedback':
        body.append('<section class="feedback-summary"><h3>所选题目已公开反馈</h3><p>得分 '+_score(feedback['score'])+' / '+_score(feedback['max_score'])+' 分</p>')
        if feedback['score'] is None:body.append('<p>已评小计 '+_score(feedback['graded_subtotal'])+' 分，待评价不计为零分。</p>')
        fr=ArtifactRef.from_dict(feedback['grading_ref'])
        body.append('<div class="meta">反馈版本 v'+str(fr.version)+' · '+fr.digest[:12]+' · 第'+str(feedback['release_version'])+'次公开</div></section>')
    body.extend(_rich(t) for t in document['instructions'])
    for section in document['sections']:
        body.append('<section><h3>'+escape(section['title'])+'</h3>')
        for item in section['items']:
            number=item['number'];typ=item['question_type'];ref=ArtifactRef.from_dict(item['question_snapshot'])
            body.append('<article class="question"><div class="q-head">第'+escape(number)+'题 <span>（'+_score(item['points'])+'分）</span></div>')
            body.append('<div class="q-version">题面 v'+str(ref.version)+' · '+ref.digest[:12]+'</div>')
            body.append(_rich(item['stem']));body.append(figures(item['figure_refs']))
            for option in item['options']:
                label=({'true':'√','false':'×'}[option['id']] if typ=='judgment' else option['id']+'.')
                body.append('<div class="option"><b>'+escape(label)+'</b>'+_rich(option['text'])+'</div>')
            support=item.get('learning_support')
            if support is not None:
                body.append('<aside class="learning-support">')
                if support['state']=='withheld':body.append('<p class="knowledge">教师选择的学习提示尚未到开放条件，本份资料不显示提示。</p>')
                elif support['state']=='mapping_pending':body.append('<p class="knowledge">学习目标关联待教师核对，未附加未确认提示。</p>')
                else:
                    if 'knowledge_points' in support:body.append('<p class="knowledge">关联知识点：'+escape('、'.join(s['title'] for s in support['knowledge_points']) or '未记录')+'</p>')
                    if 'reasoning_goals' in support:
                        if not support['reasoning_goals']:body.append('<p class="knowledge">推理目标未记录</p>')
                        for goal in support['reasoning_goals']:body.append('<div class="knowledge">教师训练／推理目标（不是掌握判断）：</div>'+_rich(goal['text']))
                    if 'reference_minutes' in support:body.append('<p class="knowledge">'+('参考时长未设置' if support['reference_minutes'] is None else '参考时长 '+_points(support['reference_minutes'])+' 分钟')+'</p>')
                body.append('</aside>')
            if variant=='student':
                if item['answer_area']['kind']=='choice':body.append('<div class="choice-answer">作答：________________</div>')
                else:
                    body.append('<div class="answer-label">作答区</div><div class="answer-space">')
                    body.append('<div class="answer-line"></div>'*max(2,min(item['answer_area']['lines'],30)))
                    body.append('</div>')
            elif variant=='teacher':
                key=keys[number]
                body.append('<div class="teacher-key"><h4>参考答案</h4>'+_rich(_answer(key['answer'],typ))+'<h4>评分细则</h4><ul>')
                for criterion in key['criteria']:
                    body.append('<li>'+_rich(criterion['description'])+'<span class="criterion-points">'+_score(criterion['points'])+'分</span></li>')
                body.append('</ul>')
                if key.get('knowledge_skills'):
                    body.append('<p class="knowledge">版本内关联知识点：'+escape('、'.join(key['knowledge_skills']))+'</p>')
                for raw in key['explanation_refs']:
                    exref=ArtifactRef.from_dict(raw);entry=explanations.get(exref.token)
                    if not isinstance(entry,dict) or not isinstance(entry.get('text'),str):raise PrintError('print_explanation_unavailable')
                    body.append('<h4>解析</h4>'+_rich(entry['text'])+figures(entry.get('figures',[])))
                body.append('</div>')
            else:
                row=feedbacks[number]
                body.append('<div class="item-feedback"><h4>本题反馈</h4><p>得分 '+_score(row['score'])+' / '+_score(row['max_score'])+' 分</p>')
                if row['score'] is None:body.append('<p>待评价，不计为答错或零分。</p>')
                body.append(_rich(row['teacher_comment']))
                if 'answer' in row:body.append('<h4>参考答案</h4>'+_rich(_answer(row['answer'],typ)))
                if 'explanation' in row:body.append('<h4>已公开解析</h4>'+_rich(row['explanation']))
                body.append('</div>')
            body.append('</article>')
        body.append('</section>')
    styles='''@page{size:A4;margin:16mm 16mm 18mm}*{box-sizing:border-box}body{font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:11pt;line-height:1.65;color:#182723;margin:0}header{text-align:center;border-bottom:1px solid #4e6e62;padding-bottom:5mm;margin-bottom:5mm}.brand{font-size:10pt;letter-spacing:2px;color:#426456}h1{font-size:20pt;margin:2mm 0;overflow-wrap:anywhere}h2{font-size:14pt;margin:2mm 0}h3{font-size:12pt;margin:5mm 0 3mm}h4{font-size:11pt;margin:3mm 0 1mm}h2,h3,h4{break-after:avoid-page;page-break-after:avoid}.meta,.notice{font-size:8.5pt;color:#52625b;overflow-wrap:anywhere}.identity{padding:3mm 0 5mm}.rich{white-space:pre-wrap;overflow-wrap:anywhere}.question{break-inside:avoid;margin:4mm 0 7mm}.q-head{font-weight:700;margin-bottom:1mm}.q-head span{font-weight:400}.q-version{font-size:8pt;color:#647069;margin-bottom:2mm}.option{display:flex;gap:3mm;margin:1mm 0}.option .rich{flex:1}.answer-label{font-size:9pt;color:#586760;margin-top:3mm}.answer-line{height:8mm;border-bottom:1px solid #bdc7c1}.choice-answer{padding:4mm 0}figure{margin:3mm 0;text-align:center;break-inside:avoid}figure img{max-width:100%;max-height:80mm;object-fit:contain}.teacher-key,.item-feedback{border-top:1px solid #d7dfda;margin-top:4mm;padding-top:1mm}.feedback-summary{border:1px solid #bdc7c1;padding:2mm 4mm;margin:5mm 0}.feedback-summary h3{margin:1mm 0}.feedback-summary p,.item-feedback p{margin:1mm 0}ul{padding-left:5mm}li .rich{display:inline}.criterion-points{font-weight:700;margin-left:3mm}.knowledge{font-size:9pt;color:#52625b}.katex{font-size:1.08em}'''
    script=r'''(async()=>{let errors=0;try{document.querySelectorAll('.rich').forEach(el=>renderMathInElement(el,{delimiters:[{left:'$$',right:'$$',display:true},{left:'\\[',right:'\\]',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false}],throwOnError:true,trust:false,strict:'error',maxSize:25,maxExpand:500,errorCallback:()=>{errors++}}));}catch(e){errors++;}await document.fonts.ready;let bad=0;await Promise.all(Array.from(document.images).map(async i=>{try{await i.decode();if(!i.naturalWidth)bad++;}catch(e){bad++;}}));window.__ictPrint={ready:true,math_errors:errors,image_errors:bad,math_count:document.querySelectorAll('.katex').length};})()'''
    csp="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'"
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(csp,quote=True)+'"><title>'+title+'</title><style>'+css+styles+'</style></head><body>'+''.join(body)+'<script>'+js+'</script><script>'+script+'</script></body></html>'
