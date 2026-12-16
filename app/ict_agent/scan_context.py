"""Version semantics for paper work. Callers must separately authorize actual tasks."""
from copy import deepcopy
from .models import ArtifactRef
from .identity import AccessError
from .store import _hash
import json,unicodedata


def online_independence_context(c,store,task,recipient,snapshot):
 """Capture known same-question photo contact at the answer event, not later.

 Only the actual teacher/class/current membership and verified curated
 namespace are considered. Exact normalized display content is a fallback
 for duplicate curated IDs, never fuzzy cross-library/knowledge mapping.
 One verified matching source suffices; this does NOT claim help was used.
 """
 q=store._load(c,snapshot)
 def fingerprint(v):
  def normalize(s):return ' '.join(unicodedata.normalize('NFKC',s).split())
  return _hash([v['question_type'],normalize(v['stem']),[dict(id=x['id'],text=normalize(x['text'])) for x in v['options']]])
 result=dict(version='photo-exposure-v1',captured=True,sources=[])
 rows=c.execute("""SELECT r.payload_json,r.version,r.digest,o.object_id FROM ict_objects o JOIN ict_revisions r
  ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='scan'
  AND json_extract(r.payload_json,'$.type')='paper_scan' AND json_extract(r.payload_json,'$.class_id')=?
  AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.membership_version')=?
  AND json_extract(r.payload_json,'$.state') IN ('ready','linked','submitted') ORDER BY o.object_id""",
  (task['class_id'],recipient['student_id'],recipient['membership_version'])).fetchall()
 for raw in rows:
  scan=json.loads(raw['payload_json']);rr=current_ref(c,'review',scan['id']+'-photo-review')
  if not rr or scan.get('photo_review_ref')!=rr.to_dict() or scan.get('scope_id')!=q['scope_id']:continue
  review=store._load(c,rr)
  if (review.get('type')!='photo_work_review' or review.get('actor_id')!=task['owner_id']
      or review.get('learner_id')!=recipient['student_id'] or review.get('class_id')!=task['class_id']
      or review.get('membership_version')!=recipient['membership_version']):continue
  for item in review['items']:
   other_ref=ArtifactRef.from_dict(item['question_snapshot']);other=store._load(c,other_ref)
   if (other.get('owner_id')!=task['owner_id'] or other.get('status')!='confirmed' or other.get('scope_id')!=q['scope_id']):continue
   if other_ref!=snapshot and (other['ref']['namespace']!=q['ref']['namespace'] or fingerprint(other)!=fingerprint(q)):continue
   result['sources']=[dict(scan_ref=ArtifactRef('scan',raw['object_id'],raw['version'],raw['digest']).to_dict(),review_ref=rr.to_dict(),question_snapshot=other_ref.to_dict())]
   return result
 return result

def current_ref(c,kind,oid):
 r=c.execute('SELECT r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind=? AND o.object_id=?',(kind,oid)).fetchone()
 return ArtifactRef(kind,oid,*r) if r else None

def photo_provenance(p,kind):
 return kind=='scan' and p.get('type')=='paper_scan' or kind=='media' and p.get('type') in ('scan_upload','scan_page') or kind=='review' and p.get('type')=='photo_work_review'

def current_photo_item(c,store,record):
 raw=record.get('photo_review_ref')
 if raw is None:return None
 old=store._load(c,ArtifactRef.from_dict(raw));sid=old.get('scan_id');scan_ref=current_ref(c,'scan',sid)
 if not scan_ref:return None
 scan=store._load(c,scan_ref);ref=current_ref(c,'review',sid+'-photo-review')
 if not ref or scan.get('photo_review_ref')!=ref.to_dict() or scan['state'] not in ('ready','linked','submitted'):return None
 review=store._load(c,ref)
 if (review.get('type')!='photo_work_review' or review['learner_id']!=record.get('learner_id') or review['membership_version']!=scan['membership_version']
     or scan.get('task_id')!=record.get('task_id') or old['scan_id']!=scan['id']):return None
 item=next((x for x in review['items'] if x['question_snapshot']==record.get('question_snapshot')),None)
 return (ref,item) if item else None

def photo_review_valid(c,store,record):
 if record.get('photo_review_ref') is None:return True
 found=current_photo_item(c,store,record)
 return bool(found and found[0].to_dict()==record['photo_review_ref'])

def photo_paper_current(c,store,paper):
 if paper.get('work_origin')!='paper_scan_only':return True
 ref=ArtifactRef.from_dict(paper['photo_review_ref']);current=current_ref(c,'review',ref.id)
 if current!=ref:return False
 source=store._load(c,ref);sref=current_ref(c,'scan',source['scan_id'])
 if sref is None:return False
 scan=store._load(c,sref)
 return scan.get('photo_review_ref')==ref.to_dict() and scan['state'] in ('ready','linked','submitted')

def public_photo_review(review,ref):
 return dict(review_ref=ref.to_dict(),method='teacher_manual',coordinate_space='normalized_preview',items=[
  {k:deepcopy(row[k]) for k in ('number','printed_number','question_regions','answer_regions','mark_regions','answer_state','answer_text','blank_confirmed')}
  for row in review['items']])
