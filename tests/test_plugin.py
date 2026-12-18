"""Check adapter recognition and replay-safe fallback in the actual OpenClaw package."""
from pathlib import Path as P
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
import json,sqlite3,tarfile,contextlib,textwrap
source=P('migration/shared.py').read_text()+'\n'+P('migration/oc.py').read_text()
compile(source,'validate.py','exec')
scope={'__name__':'test'}
exec(compile(source.split('"""Prove a new')[0],'validate.py','exec'),scope)
assert 'if ready(live) is False:' in source and 'defer_discord(live, details)' in source
assert 'OPENCLAW_SKIP_CHANNELS="1"' in source and 'OPENCLAW_SKIP_CRON="1"' in source
with TemporaryDirectory() as d:
    home=scope['live']=P(d)
    read=scope['read_json']
    put=scope['put']
    wait=scope['await_discord']
    defer=scope['defer_discord']
    process=Mock()
    process.poll.return_value=None
    (home/'state').mkdir()
    cfg=home/'openclaw.json'
    detail=home/'.migration.json'
    idx=home/'.migration-review/index.json'
    settings={'channels':{'telegram':{'enabled':True},'discord':{'enabled':False,'allowFrom':['2736134']}}}
    meta={'id':'test','assets':{'channelsEnabled':2,'jobsEnabled':1}}
    put(idx,dict(counts=meta['assets'],items=[]))
    put(cfg,settings)
    assert wait(home,process) is None and not process.poll.called
    settings['channels']['discord']['enabled']=True
    put(cfg,settings)
    src=home/'npm/projects/channel/dist/index.js'
    with contextlib.closing(sqlite3.connect(home/'state/openclaw.sqlite')) as c:
        c.execute('create table config_machine_state(state_key text primary key,value_json text)')
        def register(name,loc):
            index={'index':{'plugins':[dict(pluginId='discord',packageName=name,source=str(loc))]}}
            c.execute("insert or replace into config_machine_state values('plugins.installedIndex',?)",(json.dumps(index),))
            c.commit()
        available=scope['discord_available']
        assert not available(home)
        register('@openclaw/discord',src)
        assert not available(home)
        src.parent.mkdir(parents=True)
        src.touch()
        assert available(home)
        assert wait(home,process) is True
        register('@openclaw/discord',cfg)
        assert not available(home)
        register('unrecognized',src)
        assert not available(home)
        with patch.object(scope['time'],'monotonic',side_effect=[0,86]):
            assert wait(home,process) is False
    defer(home,meta)
    assert wait(home,process) is None
    put(cfg,settings)
    assert wait(home,process) is False
    defer(home,meta)
    assert read(cfg)['channels']==dict(telegram=dict(enabled=True),discord=dict(enabled=False,allowFrom=['2736134']))
    assert read(detail)['assets']==read(idx)['counts']==dict(channelsEnabled=1,jobsEnabled=1,channelsDisabled=1,channelsReview=1)
    assert read(idx)['items']==[dict(kind='channel',channel='discord',reason='plugin-unavailable')]
print('PASS Discord staging, index identity, missing files, timeout, partial write recovery and idempotent channel-only fallback')
