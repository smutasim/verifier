r"""Validate .glb/.gltf files with the official Khronos glTF Validator.

Install once:  npm install --prefix %USERPROFILE%\.verifier\node gltf-validator
"""
import json
import os
from pathlib import Path

from . import node, last_json, skip

PREFIX = Path(os.environ.get("VERIFIER_NODE") or Path.home() / ".verifier" / "node")

JS = """
const { createRequire } = require('module');
const fs = require('fs'), path = require('path');
const v = createRequire(process.argv[1] + '/x.js')('gltf-validator');
(async () => {
  const out = {};
  for (const f of JSON.parse(fs.readFileSync(0, 'utf8'))) {
    const r = await v.validateBytes(new Uint8Array(fs.readFileSync(f)), {
      maxIssues: 50, externalResourceFunction: uri => Promise.resolve(new Uint8Array(fs.readFileSync(path.join(path.dirname(f), decodeURIComponent(uri))))) });
    out[f] = r.issues.messages.filter(m => m.severity === 0).map(m => m.code + ' ' + (m.pointer || '') + ': ' + m.message);
  }
  console.log(JSON.stringify(out));
})();
"""


def validate(files):
    """Assert that none of the files has a glTF *error* (warnings are allowed)."""
    files = [str(f) for f in files]
    assert files, "no model files found"
    if not (PREFIX / "node_modules" / "gltf-validator").exists():
        skip("glTF validator not installed: npm install --prefix ~/.verifier/node gltf-validator")
    report = last_json(node("-e", JS, str(PREFIX), input=json.dumps(files)))
    bad = {f: e for f, e in report.items() if e}
    assert not bad, f"{len(bad)} of {len(files)} models have errors:\n" + "\n".join(f"{f}: {e[:3]}" for f, e in list(bad.items())[:10])
    return len(files)
