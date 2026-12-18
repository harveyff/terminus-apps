"""Exercise the packaged init script; on Windows only Unix file ownership is stubbed."""
import os,sys,textwrap,sqlite3,tempfile,hashlib,json,shutil,tarfile,contextlib,io
from pathlib import Path as P
if os.name=='nt':
    os.getuid=lambda:P.cwd().stat().st_uid
    os.getgid=os.getuid
    os.fchmod=lambda *a:None
    os.chown=lambda *a:None
    os.O_NOFOLLOW=os.O_NONBLOCK=0
def reject(fn):
    try:fn()
    except (ValueError,sqlite3.DatabaseError,FileNotFoundError):return
    raise AssertionError('missing refusal')
for app,which,ver in [('clawdbot','oc','2.0.0'),('hermesagent','hermes','2.0.0')]:
    script=P('migration/boot.py').read_text()
    for case in ('fresh','import','corrupt','journal','malformed-wal','real-wal','unknown','pending','tamper','bad-id','interrupted-import','interrupted-undo','existing','oversize','space','rejected','rollback-rejected','interrupted-validation','orphan-wal','post-space','secondary','repeated-failure'):
        with tempfile.TemporaryDirectory(prefix='migrate-qa-') as d,contextlib.redirect_stdout(io.StringIO()):
            root=P(d)
            g={'__name__':'test'}
            exec(compile(script,'boot.py','exec'),g)
            src,vol,tmp,box=(root/s for s in ['legacy','vol','tmp','box'])
            for p in (src,vol,tmp,box):p.mkdir()
            seed=root/'seed'
            seed.write_text('new')
            live,prev,archive=[vol/p for p in ('live','previous','rolled-back')]
            g.update(legacy=src,volume=vol,scratch=tmp,inbox=box,live=live,previous=prev,archive=archive,P=lambda x:seed if str(x)=='/boot/seed' else P(x))
            read=lambda:g['receive'](which)
            apply=lambda:g['activate'](which)
            state=lambda:json.loads((box/'result.json').read_text())['status']
            db=src/(g['AGENT_DB'] if which=='oc' else 'state.db')
            db.parent.mkdir(parents=True,exist_ok=True)
            if case=='fresh':
                if db.parent!=src:shutil.rmtree(src/'agents')
                read();apply();assert state()=='FRESH'
                read();apply();assert state()=='FRESH'
                continue
            if case=='existing':
                live.mkdir()
                (live/'my-data').write_text('keep')
                db.write_bytes(b'broken')
                read();apply();assert (live/'my-data').read_text()=='keep'
                continue
            store=root/'store'
            tables=('session_nodes','transcript_events') if which=='oc' else ('sessions','messages')
            with contextlib.closing(sqlite3.connect(store)) as c:
                c.execute('pragma journal_mode=wal')
                for t in tables:c.execute('create table '+t+'(id integer primary key, text text)')
                if case=='pending':
                    c.execute('create table pending_approvals(id int)')
                    c.execute('insert into pending_approvals values(1)')
                c.commit()
                c.execute('pragma wal_checkpoint(truncate)')
                for t in tables:c.execute('insert into '+t+' values(1,"fixture")')
                c.commit()
                if case=='real-wal':
                    shutil.copyfile(store,db)
                    shutil.copyfile(str(store)+'-wal',str(db)+'-wal')
            if case!='real-wal':shutil.copyfile(store,db)
            if case=='corrupt':db.write_bytes(b'corrupt')
            if case=='unknown':
                db.unlink()
                with contextlib.closing(sqlite3.connect(db)) as c:c.execute('create table alien(id int)')
            if case=='journal':P(str(db)+'-journal').write_bytes(b'uncommitted')
            if case=='malformed-wal':P(str(db)+'-wal').write_bytes(b'wrong')
            if case=='oversize':g['LIMIT']=100
            w=src/'workspace'
            w.mkdir()
            for name in ('.env','auth.json','private.pem','config.yaml','note.txt','中文.md'):(w/name).write_bytes(b'fixture')
            (w/'skills').mkdir()
            (w/'skills/skill.md').write_bytes(b'skip')
            manifest=lambda:{p.relative_to(src):g['digest'](p) for p in src.rglob('*') if p.is_file()}
            before=manifest()
            if case in ('corrupt','unknown','pending','oversize','journal','malformed-wal'):
                reject(read)
                assert not live.exists() and before==manifest()
                continue
            if case=='space':
                from unittest.mock import patch
                with patch.object(shutil,'disk_usage',lambda _:type('Size',(),{'free':0})):
                    try:read()
                    except g['PreflightError'] as e:assert e.details['reason']=='insufficient-space'
                    else:raise AssertionError('accepted full disk')
                assert not live.exists() and before==manifest()
            if case in ('orphan-wal','secondary'):
                f=src/(g['additional'](which)[2]+('-wal' if case=='orphan-wal' else ''))
                f.parent.mkdir(exist_ok=True,parents=True); f.write_bytes(b'native')
                reject(read);assert not live.exists()
                f.unlink()
            read()
            if case=='post-space':
                from unittest.mock import patch
                with patch.object(shutil,'disk_usage',lambda _:type('Size',(),{'free':0})):reject(apply)
                assert not live.exists() and before==manifest()
            if case=='tamper':
                (tmp/'bundle.zip').write_bytes(b'broken')
                reject(apply)
                assert not live.exists() and before==manifest()
                continue
            if case=='interrupted-import':
                g['seed'](which,prev)
                read()
            apply()
            assert state()=='VERIFYING' and prev.exists()
            assert {f.name for f in (live/'workspace').iterdir()}=={'note.txt','中文.md'}
            info=json.loads((live/'.migration.json').read_text())
            assert info['counts' if 'counts' in info else 'history'][tables[1]]==1
            assert info['wal']==(case=='real-wal')
            if case in ('rejected','rollback-rejected','interrupted-validation','repeated-failure'):
                details=dict(info)
                err=[]
                validation=P('migration/'+which+'.py').read_text()
                helper='def reject_candidate'+validation.split('def reject_candidate',1)[1].split('    reject_candidate(exc)',1)[0]+'    reject_candidate(exc)\n'
                if case=='interrupted-validation':(live/'.validating').touch()
                if case=='repeated-failure':(vol/'rejected').mkdir()
                v=dict(live=live,base=vol,details=details,publish=lambda *a,**k:err.append((a,k)))
                try:
                    exec(helper,v)
                    v['reject_candidate'](ValueError('fixture'))
                except SystemExit:pass
                assert err[0][0][0]=='REJECTED' and err[0][1]['id']==info['id']
                if case=='repeated-failure':
                    assert err[0][1]['recovery']=='inspect' and live.exists();continue
                assert not live.exists() and (vol/'rejected/.offline-id').read_text()==info['id']
                if case=='rollback-rejected':
                    (box/('rollback-'+info['id'])).write_text('rollback '+info['id']);read();apply()
                    assert state()=='ROLLED_BACK' and archive.exists() and live.exists() and before==manifest();continue
                read();apply()
                assert state()=='VERIFYING' and (vol/'rejected').exists() and before==manifest()
                info=json.loads((live/'.migration.json').read_text())
            (live/'workspace/added').write_bytes(b'v3')
            read();apply()
            assert (live/'workspace/added').read_bytes()==b'v3'
            if case=='bad-id':
                (box/('rollback-'+'f'*64)).write_text('rollback '+'f'*64)
                read();reject(apply)
                assert (live/'workspace/added').exists() and not archive.exists()
                continue
            if case=='interrupted-undo':live.rename(archive)
            (box/('rollback-'+info['id'])).write_text('rollback '+info['id'])
            read();apply();read();apply()
            assert state()=='ROLLED_BACK' and (archive/'workspace/added').read_bytes()==b'v3'
            assert not (live/'workspace/added').exists() and before==manifest()
    print('PASS',app,'22 cases including space, recovery, native rejection, native SQLite WAL, interrupted switches, invalid databases and stale rollback IDs')
