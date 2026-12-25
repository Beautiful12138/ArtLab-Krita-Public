from fetch import DEPS,ROOT,ThreadPoolExecutor,subprocess,hashlib,fetch
import shutil
version="transition.now-qt6-1796805775"
folder=DEPS/"kde-qt6/ext_qt"/version
folder.mkdir(exist_ok=True,parents=True)
url="https://invent.kde.org/api/v4/projects/16406/packages/generic/ext_qt/"+version+"/"
archive=folder/"archive.tar"
digest="6407c9f1e01e2c496a32295c6c85ca732d987722bd4e57aaec7df77846c16bfa"
def piece(start):
    path=ROOT/"build"/f"qt-{start}"
    last=min(863252480,start+16777216)-1
    if not path.exists() or path.stat().st_size!=last-start+1:
        subprocess.run(["curl.exe","-fsSL","--retry","4","--retry-all-errors","--max-time","450","-r",f"{start}-{last}",url+"archive.tar","-o",path],check=True)
        if path.stat().st_size!=last-start+1:raise ValueError(path)
    print(start,flush=True)
    return path
if __name__=="__main__":
    if fetch((folder/"metadata.json",url+"metadata.json","6af4a398d87858f207eebda0e654ff5c96a338c15d21e67a4513253da02684fd")):raise ValueError("metadata")
    if not archive.exists():
        tmp=archive.with_suffix(".tar.part")
        start=tmp.stat().st_size if tmp.exists() else 0
        with ThreadPoolExecutor(max_workers=10) as pool:
            pieces=list(pool.map(piece,range(start,863252480,16777216)))
        with tmp.open("ab") as out:
            for p in pieces:
                with p.open("rb") as f:shutil.copyfileobj(f,out)
        with tmp.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=digest:
                f.close()
                tmp.replace(folder/"rejected.tar")
                raise ValueError("Qt archive")
        tmp.replace(archive)
        for p in pieces:p.unlink()
        print("verified",digest)

