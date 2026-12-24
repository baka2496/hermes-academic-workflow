"""Check that a Hermes version still has everything this plugin uses from it.

Hermes updates itself from the Microsoft Store. Twice an update silently broke this plugin and the
owner only noticed days later because the bot misbehaved:
- 12/02: the image note changed from "image_url: <path>" to "[Image attached at: <path>]", so photos
  were never looked at automatically for two weeks.
- 12/15: delegated_profile_scope moved to agent.subagents.routes, so specialists could not close
  their cards and the owner never got the results.
Neither raised an error anywhere. This module reads our own source for every Hermes name we import,
call or register, then checks them against the installed Hermes in a separate process, so the
scheduler can warn the owner within minutes of an update instead of after something breaks.

    python compat.py --payload <agent-payload> [--hermes-home <root>] [--source file.py ...]
prints {"checked": n, "problems": [{"what", "where", "detail"}]} as JSON.
"""
from pathlib import Path
import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys


HERMES_ROOTS={'agent','tools','hermes_cli','hermes_constants','hermes_yaml','hermes_state','gateway','cron',
    'model_tools','run_agent','tui_gateway','acp_adapter'}
# Plugin registration API: the ctx argument of register(ctx) is this class.
PLUGIN_CONTEXT=('hermes_cli.plugins_context','PluginContext')
HOOK_NAMES=('hermes_cli.plugins','VALID_HOOKS')
IMAGE_BUILDER=('agent.image_routing','build_native_content_parts')
HERE=Path(__file__).resolve().parent


def _root(module):return (module or '').split('.')[0]


def _catches_import_error(handler):
    # Only an explicit ImportError handler marks an import fallback. "except Exception" around calls is
    # error handling, and treating its branches as either-or would hide a function Hermes removed.
    if handler.type is None:return False
    nodes=handler.type.elts if isinstance(handler.type,ast.Tuple) else [handler.type]
    return any((getattr(n,'id',None) or getattr(n,'attr',None)) in {'ImportError','ModuleNotFoundError'} for n in nodes)


class _Scan(ast.NodeVisitor):
    """Hermes names one file uses. A use is (module, attribute path); calls also record keywords."""

    def __init__(self,name):
        self.name=name;self.alias={};self.foreign=set();self.uses={};self.hooks={};self.group=None;self.groups={}

    def add(self,module,attrs,line,call=None,group=None):
        # Only imports (and names bound by alternative imports) are either-or; every other use is required.
        key=(module,tuple(attrs),group)
        use=self.uses.setdefault(key,{'module':module,'attrs':list(attrs),'where':[],'calls':[],'group':group})
        if self.name+':'+str(line) not in use['where']:use['where'].append(self.name+':'+str(line))
        if call is not None:use['calls'].append(call)

    def visit_Try(self,node):
        # try: from new.place import x / except ImportError: from old.place import x  -> either is enough.
        handlers=[h for h in node.handlers if _catches_import_error(h)]
        if not handlers:return self.generic_visit(node)
        group=self.name+':'+str(node.lineno)
        outer=self.group
        self.group=(group,'try')
        for child in node.body:self.visit(child)
        for handler in handlers:
            self.group=(group,'except')
            for child in handler.body:self.visit(child)
        self.group=outer
        for handler in node.handlers:
            if handler not in handlers:
                for child in handler.body:self.visit(child)
        for child in node.orelse+node.finalbody:self.visit(child)

    def visit_ImportFrom(self,node):
        for item in node.names:
            local=item.asname or item.name
            if node.level==0 and _root(node.module) in HERMES_ROOTS:
                self.bind(local,node.module,[item.name]);self.add(node.module,[item.name],node.lineno,group=self.group)
            else:self.foreign.add(local)

    def visit_Import(self,node):
        for item in node.names:
            if _root(item.name) not in HERMES_ROOTS:self.foreign.add(item.asname or item.name.split('.')[0]);continue
            self.add(item.name,[],node.lineno,group=self.group)
            # "import hermes_cli.kanban_db" binds hermes_cli; later hermes_cli.kanban_db.x(...) is checked too.
            if item.asname:self.bind(item.asname,item.name,[])
            else:self.bind(_root(item.name),_root(item.name),[])

    def bind(self,local,module,attrs):
        # try/except ImportError binds one name twice; a later use means whichever import worked.
        bindings=self.alias.setdefault(local,[])
        if not (self.group and all(b[2] and b[2][0]==self.group[0] for b in bindings)):bindings.clear()
        bindings.append((module,list(attrs),self.group))

    def target(self,node):
        """Every (module, attrs, group) a name or dotted name can mean."""
        if isinstance(node,ast.Name) and node.id in self.alias and node.id not in self.foreign:
            return [(m,list(a),g) for m,a,g in self.alias[node.id]]
        if isinstance(node,ast.Attribute):
            return [(m,a+[node.attr],g) for m,a,g in self.target(node.value)]
        return []

    def visit_Attribute(self,node):
        for module,attrs,group in self.target(node):self.add(module,attrs,node.lineno,group=group if group and len(self.alias_of(node))>1 else None)
        self.generic_visit(node)

    def alias_of(self,node):
        while isinstance(node,ast.Attribute):node=node.value
        return self.alias.get(getattr(node,'id',None),[]) if isinstance(node,ast.Name) else []

    def visit_Call(self,node):
        func=node.func
        if isinstance(func,ast.Attribute) and isinstance(func.value,ast.Name) and func.value.id=='ctx' and func.attr in {'register_tool','register_hook','register_sdk_button'}:
            self.add(PLUGIN_CONTEXT[0],[PLUGIN_CONTEXT[1],func.attr],node.lineno,self.call(node,method=True))
            if func.attr=='register_hook' and node.args and isinstance(node.args[0],ast.Constant):
                self.hooks.setdefault(node.args[0].value,self.name+':'+str(node.lineno))
        else:
            found=self.target(func);call=self.call(node)
            for module,attrs,group in found:self.add(module,attrs,node.lineno,call,group=group if len(found)>1 else None)
        self.generic_visit(node)

    @staticmethod
    def call(node,method=False):
        if any(isinstance(a,ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):return None
        return {'positional':len(node.args)+(1 if method else 0),'keywords':sorted(k.arg for k in node.keywords),'line':node.lineno}


def default_sources(hermes_home=None):
    """Our plugin code, plus the local notification gate that imports Hermes the same way."""
    sources=sorted(p for p in HERE.glob('*.py'))
    home=Path(hermes_home) if hermes_home else None
    if home and (home/'shared/notification-policy').is_dir():sources+=sorted((home/'shared/notification-policy').glob('*.py'))
    return sources


def scan(sources):
    uses=[];hooks={}
    for path in sources:
        path=Path(path)
        try:tree=ast.parse(path.read_text(encoding='utf-8'),filename=str(path))
        except (OSError,SyntaxError,UnicodeDecodeError):continue
        found=_Scan(path.name);found.visit(tree)
        uses.extend(found.uses.values());hooks.update(found.hooks)
    return uses,hooks


def fingerprint(sources):
    h=hashlib.sha256()
    for path in sorted(map(str,sources)):
        h.update(path.encode())
        try:h.update(Path(path).read_bytes())
        except OSError:h.update(b'missing')
    return h.hexdigest()[:16]


def _resolve(module,attrs):
    import importlib
    obj=importlib.import_module(module);path=module
    for attr in attrs:
        try:obj=getattr(obj,attr)
        except AttributeError:
            try:obj=importlib.import_module(path+'.'+attr)
            except ModuleNotFoundError:raise AttributeError(path+' has no '+attr) from None
        path+='.'+attr
    return obj


def _signature_problems(obj,call):
    import inspect
    try:sig=inspect.signature(obj)
    except (TypeError,ValueError):return []
    params=list(sig.parameters.values())
    if inspect.isfunction(obj) and params and params[0].name=='self' and call['positional']==0:return []
    kinds=inspect.Parameter
    problems=[]
    names={p.name for p in params if p.kind in (kinds.POSITIONAL_OR_KEYWORD,kinds.KEYWORD_ONLY)}
    if not any(p.kind==kinds.VAR_KEYWORD for p in params):
        problems+=['不再接受參數 '+k for k in call['keywords'] if k not in names]
    positional=[p for p in params if p.kind in (kinds.POSITIONAL_ONLY,kinds.POSITIONAL_OR_KEYWORD)]
    if not any(p.kind==kinds.VAR_POSITIONAL for p in params) and call['positional']>len(positional):
        problems.append('最多只收 '+str(len(positional))+' 個位置參數，我們傳 '+str(call['positional'])+' 個')
    given=set(call['keywords'])|{p.name for p in positional[:call['positional']]}
    problems+=['多了必填參數 '+p.name for p in params
        if p.default is kinds.empty and p.kind in (kinds.POSITIONAL_ONLY,kinds.POSITIONAL_OR_KEYWORD,kinds.KEYWORD_ONLY) and p.name not in given]
    return problems


def check_uses(uses,hooks):
    """Problems for the installed Hermes; run inside a process that has the Hermes payload on sys.path."""
    problems=[];groups={}
    for use in uses:
        what='.'.join([use['module']]+use['attrs'])
        try:obj=_resolve(use['module'],use['attrs'])
        except Exception as exc:
            issue={'what':what,'where':', '.join(use['where']),'detail':'找不到（'+type(exc).__name__+': '+str(exc)[:160]+'）'}
            if use['group']:groups.setdefault(use['group'][0],{}).setdefault(use['group'][1],[]).append(issue)
            else:problems.append(issue)
            if use['group']:groups[use['group'][0]].setdefault('_seen',set()).add(use['group'][1])
            continue
        if use['group']:groups.setdefault(use['group'][0],{}).setdefault('_seen',set()).add(use['group'][1])
        for call in use['calls']:
            if call is None:continue
            for detail in _signature_problems(obj,call):
                problems.append({'what':what,'where':use['where'][0].split(':')[0]+':'+str(call['line']),'detail':detail})
    for group in groups.values():
        branches=group.pop('_seen',set())
        # A try/except-ImportError pair is fine as long as one branch imports completely.
        if any(not group.get(branch) for branch in branches):continue
        for issues in group.values():problems+=issues
    if hooks:
        try:valid=set(_resolve(HOOK_NAMES[0],[HOOK_NAMES[1]]))
        except Exception as exc:
            problems.append({'what':'.'.join(HOOK_NAMES),'where':', '.join(sorted(hooks.values())),'detail':'無法確認外掛掛鉤名稱（'+type(exc).__name__+'）'})
        else:
            problems+=[{'what':'hook '+name,'where':where,'detail':'Hermes 不再呼叫這個掛鉤'} for name,where in sorted(hooks.items()) if name not in valid]
    return problems


def tiny_png():
    """A valid 1x1 white PNG, built so every chunk length and CRC is right."""
    import struct,zlib
    chunk=lambda kind,data:struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))
        +chunk(b'IDAT',zlib.compress(b'\x00\xff\xff\xff'))+chunk(b'IEND',b''))


def check_image_note():
    """Hermes writes a note naming each photo's local path; vision.IMAGE_NOTE must still read it."""
    import tempfile
    sys.path.insert(0,str(HERE))
    from vision import IMAGE_NOTE
    where='vision.py IMAGE_NOTE'
    png=tiny_png()
    with tempfile.TemporaryDirectory() as folder:
        path=os.path.join(folder,'img_compat.png')
        with open(path,'wb') as fh:fh.write(png)
        try:parts,skipped=_resolve(*IMAGE_BUILDER[:1],[IMAGE_BUILDER[1]])('看這張',[path])
        except Exception as exc:
            return [{'what':'.'.join(IMAGE_BUILDER),'where':where,'detail':'無法產生 Hermes 的圖片標記來比對（'+type(exc).__name__+': '+str(exc)[:160]+'）'}]
        text='\n'.join(p.get('text','') for p in parts if isinstance(p,dict) and p.get('type')=='text')
        if skipped or not text:
            return [{'what':'.'.join(IMAGE_BUILDER),'where':where,'detail':'Hermes 沒有附上測試圖片，無法比對圖片標記'}]
        found=[m.group(1) for m in IMAGE_NOTE.finditer(text)]
        if os.path.normcase(path) not in map(os.path.normcase,found):
            sample=text.split('\n')[-1][:120].replace(folder,'<暫存資料夾>')
            return [{'what':'圖片標記格式','where':where,'detail':'讀不到 Hermes 現在寫的圖片標記：'+sample}]
    return []


def run_checks(payload,hermes_home=None,sources=None):
    payload=Path(payload)
    for path in (str(payload/'hermes-agent'),):
        if path not in sys.path:sys.path.insert(0,path)
    site=str(payload/'venv/Lib/site-packages')
    if site not in sys.path:sys.path.append(site)
    if hermes_home:os.environ.setdefault('HERMES_HOME',str(hermes_home))
    sources=sources or default_sources(hermes_home)
    uses,hooks=scan(sources)
    sys.path.insert(1,str(HERE))
    from native import SCOPE_HOMES
    # native.delegated_profile_scope tries each home in turn with importlib, which the scan cannot see.
    uses.append({'module':SCOPE_HOMES[0],'attrs':['delegated_profile_scope'],'where':['native.py SCOPE_HOMES'],'calls':[],'group':('scope-homes','0')})
    uses+=[{'module':m,'attrs':['delegated_profile_scope'],'where':['native.py SCOPE_HOMES'],'calls':[],'group':('scope-homes',str(i))} for i,m in enumerate(SCOPE_HOMES[1:],1)]
    problems=check_uses(uses,hooks)+check_image_note()
    return {'payload':str(payload),'checked':len(uses)+len(hooks)+1,'problems':problems}


def check_in_subprocess(payload,hermes_home=None,sources=None,*,python=None,run=None,timeout=240):
    """Run the check in a fresh interpreter so the scheduler never imports a half-compatible Hermes."""
    command=[python or sys.executable,str(HERE/'compat.py'),'--payload',str(payload)]
    if hermes_home:command+=['--hermes-home',str(hermes_home)]
    for source in sources or []:command+=['--source',str(source)]
    env={k:v for k,v in os.environ.items() if k.upper() not in {'HERMES_PROFILE','HERMES_KANBAN_TASK'}}
    env['PYTHONIOENCODING']='utf-8'
    done=(run or subprocess.run)(command,capture_output=True,timeout=timeout,env=env,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    out=done.stdout.decode('utf-8','replace') if isinstance(done.stdout,bytes) else (done.stdout or '')
    if done.returncode!=0:
        err=done.stderr.decode('utf-8','replace') if isinstance(done.stderr,bytes) else (done.stderr or '')
        raise RuntimeError('compat check exited '+str(done.returncode)+': '+(err.strip().splitlines() or [''])[-1][:200])
    result=json.loads(out.strip().splitlines()[-1])
    if not isinstance(result,dict) or not isinstance(result.get('problems'),list):raise ValueError('compat check gave no result')
    return result


def describe(problems,limit=5):
    """Short phone lines for the owner: which Hermes piece changed and which of our files uses it.
    Full module paths and exception text stay in the stored record and in academic.py doctor."""
    seen={}
    for p in problems:
        name=p['what'].rsplit('.',1)[-1] if '.' in p['what'] and not p['what'].startswith('hook ') else p['what']
        detail=p['detail']
        if detail.startswith('找不到'):detail='不見了'
        elif detail.startswith(('不再接受','最多只收','多了必填')):detail='參數改了（'+detail+'）'
        elif p['what']=='圖片標記格式':detail='改了寫法，傳來的照片不會自動看'
        files=[]
        for spot in p['where'].split(','):
            spot=spot.strip().split(':')[0].split(' ')[0]
            if spot and spot not in files:files.append(spot)
        entry=seen.setdefault((name,detail),[])
        entry+=[f for f in files if f not in entry]
    lines=['• '+name+' '+detail+'（'+'、'.join(files)+'）' for (name,detail),files in list(seen.items())[:limit]]
    if len(seen)>limit:lines.append('• 另外還有 '+str(len(seen)-limit)+' 項')
    return lines


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--payload',required=True)
    parser.add_argument('--hermes-home')
    parser.add_argument('--source',action='append')
    args=parser.parse_args(argv)
    result=run_checks(args.payload,args.hermes_home,[Path(s) for s in args.source] if args.source else None)
    # ASCII-only JSON: a console code page can never garble or reject it.
    sys.stdout.write(json.dumps(result)+'\n')


if __name__=='__main__':main()
