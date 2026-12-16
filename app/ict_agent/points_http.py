"""Closed local points routes; no raw source events, generic writes or AI calls."""
import re
from .identity import AccessError

ID=r'([A-Za-z0-9_-]{1,128})'

def fields(data,required,optional=()):
    if not isinstance(data,dict) or not set(required)<=set(data) or not set(data)<=set(required)|set(optional):raise AccessError('invalid_fields')
    return data

class PointsHTTP:
    def __init__(self,points,response):self.points,self.response=points,response

    def extensions_available(self):
        return all(callable(getattr(self.points,name,None)) for name in ('billing_classes','billing_accounts','history','exit_preview','processing_state','capture_class_roster','close_point_binding'))

    def _manual(self,method,tail,token,cid,data):
        s,R=self.points,self.response
        if method=='GET':
            reads={'/leaderboard':s.leaderboard,'/rewards':s.rewards,'/redemptions':s.redemptions,'/accounts':s.billing_accounts}
            if tail in reads:return R(reads[tail](token,cid))
            m=re.fullmatch(r'/adjustment-log(?:/students/([a-f0-9]{32}))?(?:/before/([1-9][0-9]{0,15}))?',tail)
            if m:return R(s.adjustment_log(token,cid,student_id=m[1],before=int(m[2]) if m[2] else None))
            m=re.fullmatch(r'/students/([a-f0-9]{32})/(wallet|ledger|redemptions)(?:/before/([1-9][0-9]{0,15}))?',tail)
            if m:
                sid,kind,before=m.groups()
                if kind=='ledger':return R(s.ledger(token,cid,sid,before=int(before) if before else None))
                if before:return None
                if kind=='wallet':return R(s.wallet(token,cid,sid))
                return R(s.redemptions(token,cid,student_id=sid))
            return None
        if method!='POST':return None
        if tail=='/exit-preview':fields(data,set(),{'student_id'});return R(s.exit_preview(token,cid,**data))
        if tail=='/adjustments':
            fields(data,{'student_id','signed_delta','command_id'},{'note'})
            return R(s.adjust(token,cid,student_ids=[data['student_id']],signed_delta=data['signed_delta'],reason=data.get('note',''),command_id=data['command_id']),201)
        if tail=='/rewards':fields(data,{'reward','command_id'});return R(s.create_reward(token,cid,**data),201)
        m=re.fullmatch('/rewards/'+ID+'(?:/(delete|request))?',tail)
        if m:
            rid,action=m.groups()
            if action:
                fields(data,{'expected_ref','command_id'})
                if action=='delete':return R(s.delete_reward(token,cid,rid,reason='教师删除奖励',**data))
                return R(s.request_reward(token,cid,rid,**data),201)
            fields(data,{'expected_ref','reward','command_id'});return R(s.update_reward(token,cid,rid,**data))
        m=re.fullmatch('/redemptions/'+ID+'/(approve|fulfill|cancel|refund)',tail)
        if m:
            rid,action=m.groups()
            if action=='refund':
                fields(data,{'expected_ref','reason','restock','command_id'});return R(s.refund_redemption(token,cid,rid,**data))
            fields(data,{'expected_ref','command_id'})
            if action=='approve':return R(s.approve_redemption(token,cid,rid,**data))
            if action=='fulfill':return R(s.fulfill_redemption(token,cid,rid,reason='教师确认已兑换',**data))
            return R(s.cancel_redemption(token,cid,rid,reason='取消兑换',**data))
        return None

    def handle(self,method,path,token,data,*,actor=None):
        if path=='/points/classes':
            return self.response(self.points.billing_classes(token)) if method=='GET' and self.extensions_available() else None
        m=re.fullmatch(r'/points/classes/([a-f0-9]{32})(/.*)',path)
        if not m:return None
        cid,tail=m.groups();s=self.points;R=self.response
        if s.manual_only:return self._manual(method,tail,token,cid,data)
        if method=='GET':
            reads={'/policy':s.policy,'/rules':s.rules,'/leaderboard':s.leaderboard,'/claims':s.claims,'/redemptions':s.redemptions,'/rewards':s.rewards,'/backfill-sources':s.backfill_sources}
            if self.extensions_available():reads.update({'/accounts':s.billing_accounts,'/processing':s.processing_state})
            if tail in reads:return R(reads[tail](token,cid))
            m=re.fullmatch(r'/students/([a-f0-9]{32})/(wallet|ledger|claims|redemptions|processing)(?:/before/([1-9][0-9]{0,15}))?',tail)
            if m:
                sid,kind,before=m.groups()
                if before and kind!='ledger':return None
                if kind=='processing':return R(s.processing_state(token,cid,student_id=sid)) if self.extensions_available() else None
                if kind=='wallet':return R(s.wallet(token,cid,sid))
                if kind=='ledger':return R(s.ledger(token,cid,sid,**({'before':int(before)} if before else {})))
                return R(getattr(s,kind)(token,cid,student_id=sid))
            return None
        if method!='POST':return None
        if tail in ('/history','/exit-preview'):
            if not self.extensions_available():return None
            if tail=='/history':fields(data,{'period'},{'version'});return R(s.history(token,cid,**data))
            fields(data,set(),{'student_id'});return R(s.exit_preview(token,cid,**data))
        if tail=='/policy':fields(data,{'expected_ref','settings','reason','command_id'});return R(s.configure_policy(token,cid,**data))
        if tail=='/adjustments':
            fields(data,{'student_ids','signed_delta','reason','command_id'},{'period_at','rule_ref'});return R(s.adjust(token,cid,**data),201)
        m=re.fullmatch('/adjustments/'+ID+'/reverse',tail)
        if m:fields(data,{'expected_ref','reason','command_id'});return R(s.reverse(token,cid,m[1],**data))
        if tail=='/rules':fields(data,{'rule','command_id'});return R(s.create_rule(token,cid,**data),201)
        if tail=='/rules/import-template':fields(data,{'template_id','command_id'});return R(s.import_template(token,cid,**data),201)
        m=re.fullmatch('/rules/'+ID+'(/delete)?',tail)
        if m:
            if m[2]:fields(data,{'expected_ref','reason','command_id'});return R(s.delete_rule(token,cid,m[1],**data))
            fields(data,{'expected_ref','rule','command_id'});return R(s.update_rule(token,cid,m[1],**data))
        m=re.fullmatch('/claims/'+ID+'/(confirm|reject|resolve)',tail)
        if m:
            if m[2]=='resolve':
                fields(data,{'expected_ref','expected_source_ref','decision','reason','command_id'},{'signed_delta'});return R(s.resolve_source_review(token,cid,m[1],**data))
            fields(data,{'expected_ref','command_id'}|({'reason'} if m[2]=='reject' else set()))
            return R((s.confirm_claim if m[2]=='confirm' else s.reject_claim)(token,cid,m[1],**data))
        if tail=='/observations':
            fields(data,{'student_id','statement','command_id'});args=dict(data);sid=args.pop('student_id');return R(s.observe(token,cid,sid,**args),201)
        if tail=='/backfill/preview':fields(data,{'source_ids','reason','command_id'});return R(s.preview_backfill(token,cid,**data))
        m=re.fullmatch('/backfill/'+ID+'/apply',tail)
        if m:fields(data,{'expected_ref','confirmed','command_id'});return R(s.apply_backfill(token,cid,m[1],**data))
        if tail=='/rewards':fields(data,{'reward','command_id'});return R(s.create_reward(token,cid,**data),201)
        m=re.fullmatch('/rewards/'+ID+'(?:/(delete|request))?',tail)
        if m:
            if m[2]=='delete':fields(data,{'expected_ref','reason','command_id'});return R(s.delete_reward(token,cid,m[1],**data))
            if m[2]=='request':fields(data,{'expected_ref','command_id'});return R(s.request_reward(token,cid,m[1],**data),201)
            fields(data,{'expected_ref','reward','command_id'});return R(s.update_reward(token,cid,m[1],**data))
        m=re.fullmatch('/redemptions/'+ID+'/(approve|fulfill|cancel|refund)',tail)
        if m:
            action=m[2];required={'expected_ref','command_id'};optional=set()
            if action!='approve':required.add('reason')
            if action=='fulfill':optional.add('allow_negative')
            if action=='cancel':optional.add('reject')
            if action=='refund':required.add('restock')
            fields(data,required,optional)
            return R(getattr(s,action+'_redemption')(token,cid,m[1],**data))
        return None
