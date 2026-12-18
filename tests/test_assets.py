"""Exercise credential and task policy in the actual packaged templates, without services."""
import os,json,textwrap,tarfile,sqlite3,time,tempfile,types,sys,contextlib
from pathlib import Path as P
from collections import Counter
from unittest.mock import patch

for app,ver in [('clawdbot','2.0.0'),('hermesagent','2.0.0')]:
    oc=app=='clawdbot'
    script=(P('migration/shared.py').read_text()+'\n'+P('migration/'+('oc' if oc else 'hermes')+'.py').read_text()).split('"""Prove a new')[0].split('"""Migrate the staged')[0]
    g={'__name__':'test'}
    exec(compile(script,'validate.py','exec'),g)
    with tempfile.TemporaryDirectory() as d,contextlib.closing(sqlite3.connect(':memory:')) as c:
        root=P(d)
        src=root/'.transfer'
        src.mkdir()
        put=g['put']
        future=int((time.time()+3600)*1000)
        env=src/'.env'
        env.write_text("export OPENROUTER_API_KEY='fixture'\nOPENCLAW_GATEWAY_TOKEN=old\nOPENAI_API_KEY=\x24{EXTERNAL}\nPATH=/unsafe\n")
        assert g['environment'](env)==dict(OPENROUTER_API_KEY='fixture')
        assert not g['key_ok']('bad\nkey') and not g['key_ok']('olares')
        assert g['valid_until'](future) and not g['valid_until'](100)
        assert all(not g['endpoint'](s) for s in ['http://host','https://me@host/','https://host/?secret','file:///x'])
        assert not g['ident']('olares') and not g['ident']('../bad')
        start='/home/node/.openclaw/' if oc else '/opt/data/'
        r=g['rewrite'](start+'workspace/task',oc)
        assert r==start+'live/workspace/task' and r==g['rewrite'](r,oc)
        if not oc:
            fixture={'name':'example','api_key':'fixture','model':'m','base_url':'https://example.invalid/v1'}
            new={'example':{'api_key':'fixture','default_model':'m','api':fixture['base_url']},'bad':{'api':'http://bad.example'},'bad2':False}
            assert list(g['hermes_providers'](dict(providers=new)))==[fixture]
            assert list(g['hermes_providers'](dict(custom_providers=[fixture])))==[fixture]
            print('PASS Hermes list and normalized mapping provider formats')
        report=Counter()
        review=[]
        for prefix,name in [('skills','foo'),('workspace/skills','foo'),('skills','other')]:
            put(src/prefix/name/'SKILL.md','name: '+name+('\nUse brew' if name=='other' else ''),False)
        g['skills'](root,src,oc,report,review)
        assert report['skillsInstalled']==1 and report['skillsReview']==2
        g['skills'](root,src,oc,Counter(),[])
        if oc:
            c.execute('create table config_machine_state(state_key text primary key,value_json text,updated_at_ms integer)')
            c.execute('insert into config_machine_state values(?,?,?)',('cron.defaultStoreKey',json.dumps('opaque-key'),0))
            c.execute('create table cron_jobs(job_id text,enabled integer,name text,store_key text,job_json text)')
            item=dict(type='oauth',access='access',refresh='refresh',provider='openai-codex',expires=future)
            store={'profiles':{'openai-codex:a':item,'openai-codex:b':dict(item,expires=0),'different:bad':item}}
            g['oc_profiles'](c,src,dict(profiles=[json.dumps(store)]),report)
            assert report['authImported']==1 and report['authSkipped']==2
            assert json.loads(c.execute("select value_json from config_machine_state where state_key='auth.sharedStore'").fetchone()[0])=={'location':'state-db'}
            j=dict(id='job-a',name='test',enabled=True,payload=dict(kind='agentTurn',message='test',toolsAllow=['*']),schedule=dict(kind='every',everyMs=60000),state=dict(runningAtMs=10),sessionTarget='isolated',delivery=dict(mode='announce'))
            put(src/'cron/jobs.json',dict(jobs=[j,j,dict(j,id='other',payload=dict(kind='operatorScript'))]))
            for _ in range(2):g['oc_jobs'](c,root,src,dict(jobs=[],history=[]),Counter(),[])
            rows=c.execute('select store_key,enabled,job_json from cron_jobs').fetchall()
            assert len(rows)==1 and rows[0][:2]==('opaque-key',0)
            assert 'runningAtMs' not in rows[0][2] and json.loads(rows[0][2]).get('payload',{}).get('toolsAllow')==[] and 'announce' not in rows[0][2]
        else:
            auth=types.ModuleType('hermes_cli.auth')
            auth.AUTH_STORE_VERSION=1
            token=dict(auth_type='oauth',access_token='access',refresh_token='refresh',expires_at_ms=future)
            put(src/'auth.json',dict(credential_pool={'openai-codex':[token,dict(token,expires_at_ms=100),dict(token,base_url='file:///x')]}))
            with patch.dict(sys.modules,{'hermes_cli.auth':auth}):g['hermes_auth'](root,src,report)
            assert report['authImported']==1 and report['authSkipped']==2
            put(src/'cron/jobs.json',dict(jobs=[dict(id='task',schedule={},script='old.sh',prompt='command')]))
            g['hermes_jobs'](root,src,dict(history=[]),report,review)
            assert report['jobsReview']==1 and not (root/'cron/jobs.json').exists()
        print('PASS',app,'packaged merge policy: secret filters, valid/expired OAuth, paths, duplicate skills, dependency review, unsafe job exclusion')
