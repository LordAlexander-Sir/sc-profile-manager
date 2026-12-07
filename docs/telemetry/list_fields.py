"""List every field of the telemetry feed as Markdown table rows (used for FIELDS.md).

Reads two schemas written by dump_sc_schema.py and marks where each field exists:
    python -I list_fields.py <LIVE.proto> <PTU.proto>
Stdlib only. Reads the .proto text files; touches nothing else.
"""
import os, re, sys
def parse(path):
    txt=open(path).read()
    msgs={}; enums={}
    stack=[]
    for line in txt.splitlines():
        s=line.strip()
        m=re.match(r'(message|enum)\s+(\w+)\s*\{',s)
        if m:
            name=m.group(2); full=(stack[-1][1]+'.'+name) if stack else name
            stack.append((m.group(1),full))
            (msgs if m.group(1)=='message' else enums)[full]=[]
            continue
        if s.startswith('}') and stack: stack.pop(); continue
        if not stack or s.startswith('//') or s.startswith('rpc') : continue
        kind,full=stack[-1]
        if kind=='enum':
            m=re.match(r'(\w+)\s*=\s*(\d+)',s)
            if m: enums[full].append(m.group(1))
        else:
            m=re.match(r'(optional |repeated )?([\w.]+)\s+(\w+)\s*=\s*(\d+)',s)
            if m: msgs[full].append(((m.group(1) or '').strip(), m.group(2), m.group(3)))
    return msgs,enums
def walk(msgs,enums,typ,prefix,out):
    for lab,t,name in msgs.get(typ,[]):
        path=prefix+name+('[]' if lab=='repeated' else '')
        if t in msgs:
            out[path]=('message',lab,t); walk(msgs,enums,t,path+'.',out)
        else:
            out[path]=('enum' if t in enums else t,lab,t)
    return out
live=parse(sys.argv[1]); ptu=parse(sys.argv[2])
L=walk(*live,'TelemetryStreamResponse','',{}); P=walk(*ptu,'TelemetryStreamResponse','',{})
keys=list(P)+[k for k in L if k not in P]
for k in keys:
    src=P.get(k) or L.get(k)
    kind,lab,t=src
    if kind=='message': continue
    allenums={**live[1],**ptu[1]}
    vals=''
    if t in allenums:
        names=allenums[t]; 
        common=os.path.commonprefix([n for n in names])
        common=common[:common.rfind('_')+1]
        vals=', '.join(n[len(common):] for n in names if not n.endswith('UNSPECIFIED'))
    tt=t.split('.')[-1] if t in allenums else t
    if lab=='optional': tt+=' (optional)'
    where='both' if (k in L and k in P) else ('5.0 PTU only' if k in P else 'LIVE 4.10 only')
    print(f"| `{k}` | {tt} | {where} | {vals} |")
