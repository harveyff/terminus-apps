"""Hermes managed secrets must survive without ever copying them to a profile."""
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
ns = {"__name__": "test"}
exec(Path("migration/shared.py").read_text(),ns)
exec(Path("migration/hermes.py").read_text().split('"""Migrate the staged')[0],ns)
ns.update(hermes_auth=lambda *args:None,hermes_jobs=lambda *args:None)
for conflict in (False, True):
    with TemporaryDirectory() as d:
        root=Path(d)/"target"
        src=Path(d)/"legacy"
        root.mkdir()
        src.mkdir()
        managed={f"MIGRATE_{k}_API_KEY": "qa-managed-"+k for k in ("ANTHROPIC","OPENAI")}
        managed["MIGRATE_API_SERVER_ENABLED"]="1"
        (root/"config.yaml").write_text("{}")
        (src/".env").write_text("OPENROUTER_API_KEY=qa-file-source\n" + ("OPENAI_API_KEY=qa-conflict\n" if conflict else ""))
        counts=Counter()
        review=[]
        with patch.dict(os.environ,managed,clear=True):
            ns["native"](root,src,{},counts,review)
        assert counts["managedKeys"]==2 and counts["apiKeys"]==1
        assert (root/".env").read_text()=="OPENROUTER_API_KEY=qa-file-source\n"
        assert "qa-" not in json.dumps(review)
        assert ("prefer-managed-secret" in str(review)) == conflict
        assert "retired-private-api" in str(review)
print("PASS managed key priority, non-persistence, private API retirement and safe report")
