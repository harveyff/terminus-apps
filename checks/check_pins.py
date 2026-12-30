"""Run from a release workspace containing openclaw/ and hermesagent2/."""
import ast
import json
import re
import subprocess
import textwrap
from pathlib import Path

root = Path(__file__).resolve().parents[1]
pins = set()
required = set()
for chart in ("openclaw", "hermesagent2"):
    source = (root / chart / "templates/app.yaml").read_text(encoding="utf-8")
    for stage in ("receive", "activate"):
        refs = re.findall(r"(?m)^      - name: " + stage + r"\n        image: (\S+)", source)
        if len(refs) != 1 or not re.fullmatch(
            r"docker.io/beclab/harveyff-olares-agent-migration:[\w.-]+@sha256:[0-9a-f]{64}", refs[0]
        ):
            raise SystemExit(f"{chart}: missing or ambiguous {stage} pin")
        pins.add(refs[0])
    hook = re.split(r"\n  [^ \n]", source.split("  request.py: |\n", 1)[1])[0]
    for node in ast.walk(ast.parse(textwrap.dedent(hook))):
        if isinstance(node, ast.ImportFrom) and node.module in ("snapshot", "recovery", "boot"):
            required.update((node.module, name.name) for name in node.names)
if len(pins) != 1 or ("recovery", "share_handoff") not in required:
    raise SystemExit("Mismatched pins or missing Hermes handoff")
probe = """
import importlib, json, sys
sys.path.insert(0, '/migration')
for module, name in json.loads(sys.argv[1]):
    if not callable(getattr(importlib.import_module(module), name, None)):
        raise SystemExit('Missing migration function: ' + module + '.' + name)
"""
for platform in ("linux/amd64", "linux/arm64"):
    subprocess.run(["docker", "run", "--platform", platform, "--rm", "--network", "none", "--read-only",
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "--entrypoint", "python3", next(iter(pins)), "-IB", "-c", probe,
                    json.dumps(sorted(required))], check=True)
    print("PASS matching chart pins and migration functions", platform, sorted(required))
