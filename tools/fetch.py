"""Populate the pinned upstream cache. All downloads checked before use."""
import json, hashlib, subprocess, sys, base64
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).resolve().parents[1]
DEPS=ROOT/"build/deps"
NATIVE=ROOT/"tools/native"
LLVM = "llvm-mingw-20251118-ucrt-x86_64"
TOOLCHAIN = [(DEPS/"toolchain"/(LLVM+".zip"),"https://github.com/mstorsjo/llvm-mingw/releases/download/20251118/llvm-mingw-20251118-ucrt-x86_64.zip","d14a2022c095b83404b64a249406478d852821d31beaa32abe31c932832b3538"),
    (DEPS/"toolchain/python.3.13.14.nupkg","https://api.nuget.org/v3-flatcontainer/python/3.13.14/python.3.13.14.nupkg","GyWF09xWs3V7Pfh8mlQF7sgRQo9+XtqgQ5c3gCBaUtnUK1k8MCpZwU4N6bXqI4BibpLBRKQuiYDXkeKnHG0k3A==")]


def fetch(job):
    dst,url,digest=job
    def valid(p):
        if not p.exists(): return False
        with p.open('rb') as f:
            if len(digest)==64: return hashlib.file_digest(f,"sha256").hexdigest()==digest
            return base64.b64encode(hashlib.file_digest(f,"sha512").digest()).decode()==digest
    if valid(dst): return
    dst.parent.mkdir(parents=True,exist_ok=True)
    tmp=dst.with_suffix(dst.suffix+".part")
    for _ in range(3):
        if not subprocess.call(["curl.exe","-fLsS","--connect-timeout","15","--speed-limit","1000","--speed-time","45","--max-time","1800","--retry","1",url,"-o",tmp]) and valid(tmp):
            tmp.replace(dst)
            print("OK",dst.relative_to(DEPS),flush=True);return
    print("FAILED",url,flush=True)
    return str(dst)


def manifest():
    from qt_fetch import version, digest
    m=json.loads((NATIVE/'locks/kde-packages.json').read_bytes())
    qt=next(i for i in m['packages'] if i['name']=='ext_qt')
    qt.update(version=version,id=1040759,git_revision='36a3ba7a8f349c71a510b9ed0ef4dbdd2b0a3213',files_api=m['registry']+'/1040759/package_files')
    for name,sha,size,id in [('archive.tar',digest,863252480,2174442),('metadata.json','6af4a398d87858f207eebda0e654ff5c96a338c15d21e67a4513253da02684fd',588,2174443)]:
        qt['files'][name].update(bytes=size,sha256=sha,id=id,url=m['registry']+'/generic/ext_qt/'+version+'/'+name)
    m['archive_bytes']=sum(p['files']['archive.tar']['bytes'] for p in m['packages'])
    (DEPS/'kde-qt6/manifest.json').write_text(json.dumps(m,indent=2)+'\n',encoding='utf8')


def main():
    (DEPS/"kde-qt6").mkdir(exist_ok=True,parents=True)
    manifest()
    packages=json.loads((DEPS/"kde-qt6/manifest.json").read_bytes())["packages"]
    jobs=list(TOOLCHAIN)
    for p in sorted(packages,key=lambda p:-p["files"]["archive.tar"]["bytes"]):
        if p['name']=='ext_qt':
            subprocess.run([sys.executable,ROOT/'tools/qt_fetch.py'],check=True)
            continue
        for name,info in p["files"].items():
            jobs.append((DEPS/"kde-qt6"/p["name"]/p["version"]/name,info["url"],info["sha256"]))
    with ThreadPoolExecutor(max_workers=9) as pool:
        failures=list(filter(None,pool.map(fetch,jobs)))
    if failures:sys.exit(str(failures))
    print("All verified",len(jobs))
if __name__=="__main__":main()

