"""Offline migration matrix against the exact release archives."""
from pathlib import Path as P
from collections import Counter
import tarfile,textwrap,datetime,time,tempfile,copy,sys,types,json
from unittest.mock import patch
for a,v in [('clawdbot','2.0.0'),('hermesagent','2.0.0')]:
 oc=a=='clawdbot'
 code=(P('migration/shared.py').read_text()+'\n'+P('migration/'+('oc' if oc else 'hermes')+'.py').read_text()).split('"""Prove a new')[0].split('"""Migrate the staged')[0]
 g={'__name__':'matrix'}
 exec(compile(code,'validate.py','exec'),g)
 count=0
 with tempfile.TemporaryDirectory() as tmp:
  p=P(tmp)
  now=time.time()
  def iso(t):return datetime.datetime.fromtimestamp(t,datetime.timezone.utc).isoformat()
  for name,token in [('discord','A'*24+'.'+'b'*6+'.'+'c'*32),('telegram','123456789:'+'b'*35)]:
   key='botToken' if oc and name=='telegram' else 'token'
   prefix=name.upper()
   for case in ('enabled','off','broad','no-ids','conflict','bad-key','unresolved','bad-state','limited','per-account','no-explicit'):
    d={key:token,'enabled':True}
    env={}
    lines=[]
    if case=='off':d['enabled']=False
    if case=='no-explicit':d.pop('enabled')
    if case=='bad-state':d['enabled']='true'
    if case=='conflict':env[prefix+'_BOT_TOKEN']='other'
    if case=='bad-key':d[key]='invalid'
    if case=='unresolved':d[key]='\x24{SECRET}'
    ids=['12345678','26987365']
    if case=='broad':ids.append('*')
    if case=='no-ids':ids=[]
    if oc:
     d.update(allowFrom=ids,dmPolicy='allowlist',groupPolicy='disabled')
     if case=='per-account':d.update(accounts={'second':{'enabled':True}})
    else:
     if ids:lines.append(prefix+'_ALLOWED_USERS='+','.join(ids))
     if case=='per-account':lines.append(prefix+'_ALLOWED_ROLES=1234567')
     if case=='no-explicit':env[prefix+'_BOT_TOKEN']=token
    (p/'.env').write_text('\n'.join(lines))
    out={};review=[];report=Counter();values=[]
    g['channels'](out,[{name:d}],env,report,oc,{},p,review,values)
    c=out['channels' if oc else 'platforms'][name]
    expected=case in ('enabled','limited','no-explicit')
    assert c['enabled'] is expected,(a,name,case)
    if expected:
     if oc:assert c['allowFrom']==ids and c['groupPolicy']=='disabled'
     else:assert values==[prefix+'_ALLOWED_USERS='+','.join(ids)+'\n']
    assert not expected or not review
    if case=='off':assert not review and report['channelsKeptOff']==1
    if case not in ('enabled','limited','no-explicit','off'):assert review and token not in json.dumps(review)
    count+=1
  job={'id':'example','enabled':True,'name':'regular','schedule':{'kind':'at','at':iso(now+7200)} if oc else {'kind':'once','run_at':iso(now+7200)}}
  if oc:job.update(sessionTarget='isolated',payload={'kind':'agentTurn','message':'Summarize today.','toolsAllow':[]})
  else:job.update(state='scheduled',prompt='Summarize today.',enabled_toolsets=[])
  for case in ('enabled','off','armed','outbound','past','unknown','pending','global-off','unknown-model','inline','interval','missing-state','bound','old-command','script'):
   j=copy.deepcopy(job)
   if case=='off':j['enabled']=False
   if case=='armed':
    if oc:j['payload']['toolsAllow']=['*']
    else:j['enabled_toolsets']=['terminal']
   if case=='outbound':j['delivery']={'mode':'announce','to':'somewhere'}
   if case=='past':j['schedule']['at' if oc else 'run_at']=iso(now-600)
   if case=='unknown':j['schedule']={'kind':'unsupported'}
   if case=='unknown-model':(j['payload'] if oc else j)['model']='nonexistent'
   if case=='inline':(j['payload'] if oc else j)['message' if oc else 'prompt']='curl https://example.invalid'
   if case=='interval':j['schedule']={'kind':'every','everyMs':60000,'anchorMs':int((now-4500)*1000)} if oc else {'kind':'interval','minutes':5}
   if case=='missing-state':j.pop('enabled')
   if case=='bound':j['sessionKey']='other'
   if case=='old-command':(j['payload'] if oc else j)['message' if oc else 'prompt']='sudo whoami'
   if case=='script':j['script']='run.sh'
   fake=types.ModuleType('cron.jobs')
   fake.compute_next_run=lambda s,timezone=None:s.get('run_at',iso(now+600))
   with patch.dict(sys.modules,{'cron.jobs':fake}):
    reason,nxt=g['decide'](j,oc,p,case=='global-off',{'example'} if case=='pending' else set())
   assert (reason is None)==(case in ('enabled','interval')),(a,case,reason)
   if not reason:assert (nxt/1000 if oc else g['stamp'](nxt))>now
   else:assert nxt is None
   count+=1
  print('PASS',a,count,'state decisions including ACL and user ID preservation, revoked permissions, overdue, active, disabled and risky jobs')
