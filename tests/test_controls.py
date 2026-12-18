from pathlib import Path as P
import tempfile, os, json, sqlite3, contextlib, hashlib
from collections import Counter
from unittest.mock import patch
for app in ('oc','hermes'):
 m={'__name__':'test'}
 code=P('migration/shared.py').read_text()
 exec(code,m)
 with tempfile.TemporaryDirectory() as temp:
    d=P(temp)
    review=[];counter=Counter()
    m['pending_channels'](d,[{name:{'enabled':True,'token':'test-only'} for name in ['whatsapp','slack','feishu','custom']}],{},review,counter)
    assert len(review)==4 and 'test-only' not in json.dumps(review)
    assert all((d/item['path']).stat().st_mode&0o777==0o600 for item in review)
    if app=='hermes':
        for injected,file,expect in [('111','',True),('111','111',True),('111','222',False),('*','',False),('','',False),('','111',True)]:
            (d/'.env').write_text('TELEGRAM_ALLOWED_USERS='+file)
            with patch.dict(os.environ,{'MIGRATE_TELEGRAM_ALLOWED_USERS':injected},clear=True):
                dest={};values=[];review=[]
                m['channels'](dest,[dict(telegram=dict(enabled=True,token='123456789:'+'b'*35))],{},Counter(),False,{},d,review,values)
                assert dest['platforms']['telegram']['enabled'] is expect
                if injected: assert not values
    print('PASS pending channels and injected grants',app)
 with tempfile.TemporaryDirectory() as temp:
    m={'__name__':'test'}
    exec(P('migration/boot.py').read_text(),m)
    vol=P(temp)/'volume';box=P(temp)/'receipt';scratch=P(temp)/'scratch'
    for x in (vol,box,scratch):x.mkdir()
    live=vol/'live';live.mkdir()
    m.update(volume=vol,inbox=box,scratch=scratch,live=live,archive=vol/'rolled-back',previous=vol/'previous')
    (live/('openclaw.json' if app=='oc' else 'config.yaml')).write_text('{}')
    (live/'workspace').mkdir()
    marker=live/'workspace/a';marker.write_text('old')
    code='a'*64
    wrong=box/('rollback-'+code);wrong.touch()
    try:m['request_action'](app)
    except ValueError:pass
    else:raise AssertionError('accepted unconfirmed marker')
    wrong.unlink()
    (box/'backup').write_text('backup\n')
    for f in ('receive','activate'):m[f](app)
    rec=json.loads((box/'backup.json').read_text())
    h=rec['sha256']
    assert (box/rec['archive']).stat().st_mode&0o777==0o660
    marker.write_text('new')
    (box/('restore-'+h)).write_text('restore '+h)
    f=box/rec['archive'];raw=f.read_bytes()
    f.write_bytes(raw+b'changed')
    m['receive'](app)
    try:m['activate'](app)
    except ValueError:pass
    else:raise AssertionError('accepted changed backup')
    assert marker.read_text()=='new'
    f.write_bytes(raw)
    for x in ('receive','activate'):m[x](app)
    assert marker.read_text()=='old' and (vol/json.loads((box/'restore.json').read_text())['saved']/'workspace/a').read_text()=='new'
    print('PASS private backup, changed archive refusal, profile restore, rollback confirmation',app)
