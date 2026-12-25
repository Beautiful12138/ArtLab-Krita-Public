"""Verify a new ArtLab build before activating it. Keep existing installations."""
import hashlib, json, shutil, subprocess,sys,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
meta=ROOT/'build/T001/qt6/dist/package.json'
package=json.loads(meta.read_bytes())
dist=Path(package['directory']).resolve()
dest=ROOT/'runtime'/package['name']
if dist.parent!=meta.parent or dest.parent!=ROOT/'runtime' or dest.name!=dist.name:raise ValueError('Invalid package directory')
def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
if sha(Path(package['archive']))!=package['zip_sha256']:raise ValueError('Archive mismatch')
if not dest.exists():shutil.copytree(dist,dest)
for f in dist.rglob('*'):
    if f.is_file() and sha(f)!=sha(dest/f.relative_to(dist)):
        raise ValueError('Different existing package: '+str(f))
subprocess.run([sys.executable, '-B', ROOT/'tests/portable_client.py', dest], check=True, cwd=ROOT)
subprocess.run([sys.executable, '-B', ROOT/'tests/selection.py', dest/'bin/krita.exe'], check=True, cwd=ROOT)
active=dest.parent/'active.json'
stage=active.with_suffix('.tmp')
stage.write_text(json.dumps({key:package[key] for key in ['name','source_commit','zip_sha256']},indent=2)+'\n')
os.replace(stage,active)
print('Active:',dest)
