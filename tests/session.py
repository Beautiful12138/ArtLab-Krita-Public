"""Minimal synchronous MCP stdio client for local, disposable integration sessions."""
from pathlib import Path
import json,os,subprocess,uuid,base64
ROOT=Path(__file__).resolve().parents[1]
class Krita:
    def __init__(self,exe=None,profile='atelier'):
        if exe is None:
            from artlab.session.config import project_executable
            exe=project_executable(ROOT)
        self.seq=0
        self.env=dict(os.environ,KRITA_AGENT_EXE=str(exe),PYTHONUTF8="1",
                      KRITA_AGENT_HOME=str(ROOT))
        self.env.pop('KRITA_AGENT_ENDPOINT', None)
        # A developer install relies on the Qt plugin and toolchain directories.
        # Packaged builds must still boot without either path.
        if Path(exe).resolve() == ROOT / "build/T001/qt6/prefix/bin/krita.exe":
            prefix = ROOT / "build/T001/qt6/prefix"
            runtime = ROOT / "build/T001/toolchain/llvm-mingw/x86_64-w64-mingw32/bin"
            self.env["QT_PLUGIN_PATH"] = str(prefix / "plugins")
            self.env["PATH"] = os.pathsep.join((str(prefix / "bin"), str(runtime), self.env["PATH"]))
        self.instance='studio'+uuid.uuid4().hex[:12]
        self.profile=profile
    def request(self,method,params,notify=False):
        self.seq+=1
        msg=dict(jsonrpc="2.0",method=method,params=params)
        if not notify:msg['id']=self.seq
        self.p.stdin.write(json.dumps(msg)+"\n")
        self.p.stdin.flush()
        if notify:return
        r=json.loads(self.p.stdout.readline())
        if r.get('id')!=self.seq or 'error' in r:raise RuntimeError(str(r)[:500])
        return r['result']
    def call(self,tool,**kw):
        r=self.request('tools/call',dict(name='krita_'+tool,arguments=kw))
        if r.get('isError'):raise RuntimeError(tool+': '+str(r)[:500])
        self.images=[base64.b64decode(b['data']) for b in r['content'] if b['type']=='image']
        return json.loads(r['content'][0]['text'])
    def __enter__(self):
        # The native regression suite covers both pixel operations and recording.
        argv = [ROOT/'.venv/Scripts/artlab-krita-mcp.exe', '--profile', 'full',
                '--instance-id', self.instance, '--timeout', '90']
        self.p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding='utf8',env=self.env,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.request("initialize",dict(protocolVersion='2025-06-18',capabilities={},clientInfo=dict(name="ArtLab",version="1")))
            self.request('notifications/initialized',{},True)
            self.tools=self.request("tools/list",{})['tools']
            print("Discovered",len(self.tools),"tools",flush=True)
            self.launch=self.call("launch",show_preview=False,profile=str(ROOT/'build/profiles'/self.profile),startup_timeout=150,qpa_platform='offscreen')
            print("Launched",self.instance,flush=True)
            return self
        except BaseException:
            self.p.stdin.close()
            self.p.wait(180)
            raise
    def __exit__(self,*args):
        try:self.call('shutdown',force=True)
        finally:
            self.p.stdin.close()
            self.p.wait(30)
if __name__=='__main__':
    with Krita() as k:
        print(k.call("doc_create",width=640,height=360))
        print([x["name"] for x in k.call('list_presets',paintop_id='paintbrush')['presets']])
        print(k.call("stroke",size=32,color="#1c6377",points=[dict(x=30,y=30),dict(x=550,y=300)],dispatch_mode='engine_stroke'))
        print(k.call("observe_canvas",crop_rect=dict(x=0,y=0,width=160,height=90)))
        (ROOT/"build/stroke.png").write_bytes(k.images[0])
