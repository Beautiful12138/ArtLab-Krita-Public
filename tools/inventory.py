"""Generate a static source index. No assertion of runtime support for static entries."""
from pathlib import Path
import json,re,subprocess,csv
from xml.etree import ElementTree as ET
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]
K=ROOT/'src/krita'
out=ROOT/'docs/index'
out.mkdir(parents=True,exist_ok=True)
from artlab.protocol.catalog import MCP_TOOLS
from artlab.protocol.models import METHODS,RPC_BY_TOOL
def files(pattern):
    return [K/name for name in subprocess.check_output(['git','-C',K,'ls-files',pattern],encoding='utf8').splitlines()]
def write(name,headers,rows):
    with (out/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.writer(f)
        w.writerow(headers)
        w.writerows(rows)
    print(name,len(rows))
actions=[]
plugins=[]
slots=[]
for f in files('*.action'):
    doc=ET.parse(f)
    for group in doc.findall('.//Actions'):
        for action in group.findall('Action'):
            actions.append([action.get('name'),action.findtext('text'),group.get('category'),f.relative_to(K).as_posix()])
for f in files('plugins/*.json'):
    try:d=json.loads(f.read_bytes())
    except ValueError:continue
    if not isinstance(d,dict) or not d.get('X-KDE-ServiceTypes'):continue
    plugins.append([d.get('Id'),','.join(d['X-KDE-ServiceTypes']),d.get('X-KDE-Library'),f.relative_to(K).as_posix()])
for f in files('libs/libkis/*.h'):
    if f.parent.name!='libkis':continue
    s=f.read_text(encoding='utf8')
    s=re.sub(r'/\*.*?\*/|//[^\n]*',lambda m:'\n'*m[0].count('\n'),s,flags=re.S)
    for block in re.finditer(r'public\s+(?:Q_SLOTS|slots)\s*:(.*?)(?=\n\s*(?:(?:private|public|protected|Q_SIGNALS|signals)[^:\n]*:(?!:)|\};))',s,flags=re.S):
        for decl in re.finditer(r'([^;{}]+\([^;{}]*\)[^;{}]*);',block[1]):
            code=decl[1].strip()
            if code.startswith('#'):continue
            line=s.count('\n',0,block.start(1)+decl.start(1)+len(decl[1])-len(decl[1].lstrip()))+1
            slots.append([f.stem,' '.join(code.split()),f.relative_to(K).as_posix(),line])
write('Krita-actions',['ID','名称','分类','源文件'],actions)
write('Krita-plugins',['ID','服务类型','库','元数据'],plugins)
write('LibKis-slots',['头文件','公开槽声明（静态提取）','源码','行'],slots)
write('MCP-tools',['工具','CLI','RPC','必填字段','参数','用途'],
    [[name,s.cli,RPC_BY_TOOL.get(name,'本地'),
    ', '.join(s.schema['required']),', '.join(s.schema['properties']),s.description] for name,s in MCP_TOOLS.items()])
print('unique actions',len(set(i[0] for i in actions)))
print(Counter(i[1] for i in plugins).most_common(12))
print('Native RPC',len(METHODS),'published RPC',len(RPC_BY_TOOL),'local',len(MCP_TOOLS)-len(RPC_BY_TOOL))
