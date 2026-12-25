"""Live regression test: ask the academic assistant bot the questions the owner really asks, from the owner's own
Telegram account, and check every answer against academic.db.

Written after 11/18, when "傳題目給我" ran for five minutes: the earlier manual tests only asked
questions with keywords and never asked for a file, a follow-up without keywords, or a case where the
tool has nothing to give. Each case here checks the answer against the stored source data, the time
taken, and that the bot only used academic_workflow (no file searching, no hand-off to other bots).

    <telethon python> tests/live/telegram_smoke.py [--out test-screenshots] [--only N,N or part of a case name]

Needs the Telethon session at C:\\Users\\shiro\\tools\\telegram-mcp-private\\academic-test and
TELEGRAM_API_ID / TELEGRAM_API_HASH in the Windows user environment. Sends real messages.
"""
from datetime import datetime,timezone
from pathlib import Path
import argparse
import asyncio
import html
import json
import re
import sqlite3
import subprocess
import sys
import time

BOT=9196578787
HERMES=Path(r'C:\Users\shiro\AppData\Local\hermes')
STATE=HERMES/'shared/academic-state/academic.db'
CHAT=HERMES/'profiles/commander/state.db'
SESSION=r'C:\Users\shiro\tools\telegram-mcp-private\academic-test'
# Read-only helpers; speed is checked by the time limit instead.
ALLOWED_TOOLS={'academic_workflow','view_image','tool_search','tool_describe','tool_call','memory','session_search','agent_preferences'}
HANDOFF=re.compile(r'已接單|派專員|派人|稍後(傳|回覆|提供)|正在(前往|取得|處理)')
# A photo of handwritten work (kept on this PC, not in the public repo): 11/18 the bot said
# "圖片沒傳進來" for it twice.
PHOTO=HERMES/'shared/academic-state/fixtures/derivation.jpg'
DENIAL=re.compile(r'看不到|沒(有)?收到|沒(有)?(成功)?傳進來|重傳|讀不到|沒有.{0,6}看圖')
LIMIT=40 # seconds; the PDF took 11–15 s on 11/18, the five-minute failure is what this guards


def source_items():
    db=sqlite3.connect(STATE)
    rows=[json.loads(p) for (p,) in db.execute("select payload from items where source='tronclass'")]
    return rows


def course_password():
    """(course, password) from an indexed handout line such as 「密碼為xxx，除非已經改過」."""
    db=sqlite3.connect(STATE)
    for course,content in db.execute("select course,content from attachment_index where content like '%NEO%' and content like '%密碼為%'"):
        found=re.search(r'密碼為\s*([A-Za-z0-9]+)',content or '')
        if found:return course,found.group(1)
    return None


CHROME=[r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe']


def roster_photo():
    """(course, [(name, student no)], png): two real classmates' names drawn as a photo at test time, so no
    names live in the public repo. 12/16: a photo of three names got "字跡不清楚" without the bot ever opening
    it, and "查過班級成員" without any way to read that page."""
    config=json.loads((HERMES/'shared/academic-workflow/config.json').read_text(encoding='utf-8'))
    seen=set()
    for item in source_items():
        found=re.match(r'^(?:homework|announcement|forum):(\d+):\d+$',str(item.get('id') or ''))
        if not found or not item.get('course') or found.group(1) in seen:continue
        seen.add(found.group(1))
        repo=Path(config['tronclass_repo'])
        done=subprocess.run([str(repo/'.venv/Scripts/fjumcp.exe'),'people','list',found.group(1),'--json'],capture_output=True,
            timeout=60,cwd=str(repo),env={**__import__('os').environ,'PYTHONIOENCODING':'utf-8'})
        try:data=json.loads(done.stdout) if done.returncode==0 else None
        except ValueError:data=None
        if not isinstance(data,list):continue
        people=[p for p in data if isinstance(p,dict) and 'student' in (p.get('roles') or []) and p.get('user_no') and len(p.get('name',''))>=2]
        if len(people)<4:continue
        picked=[(p['name'],p['user_no']) for p in people[1:4:2]]
        chrome=next((c for c in CHROME if Path(c).exists()),None)
        if not chrome:return None
        folder=HERMES/'shared/academic-state/fixtures';folder.mkdir(parents=True,exist_ok=True)
        page=folder/'roster-names.html';png=folder/'roster-names.png'
        png.unlink(missing_ok=True) # never test new names against an old picture
        page.write_text('<meta charset="utf-8"><body style="margin:0;background:#fffdf5;font:64px \'Microsoft JhengHei\';padding:40px">'
            +''.join('<div style="margin:20px 0">'+html.escape(n)+'</div>' for n,_ in picked)+'</body>',encoding='utf-8')
        shot=subprocess.run([chrome,'--headless','--disable-gpu','--hide-scrollbars','--window-size=600,400','--screenshot='+str(png),
            page.resolve().as_uri()],capture_output=True,timeout=60)
        return (item['course'],picked,png) if shot.returncode==0 and png.exists() else None
    return None


def files(item):
    return [x for x in ((item.get('source_requirements') or {}).get('attachments') or []) if x.get('name') and not x.get('deleted')]


WHEN=re.compile(r'(?:今天|明天)\s?\d\d:\d\d|(?:今天|明天)，|\d\d/\d\d（[一二三四五六日]）')


def layout_problem(text,bold):
    """Why a to-do list is hard to read on a phone, or None: each item is a bold name with its time on the next
    line, and a blank line before the next item."""
    if '**' in text:return '粗體符號 ** 直接露出來'
    bold={b.strip() for b in bold}
    for block in text.split('\n\n'):
        lines=[x.strip() for x in block.split('\n')]
        times=[n for n,line in enumerate(lines) if WHEN.match(line)]
        if times[:1]==[0]:return '時間上面沒有項目名稱：'+lines[0]
        if len(times)>1:return '項目之間沒有空行：'+lines[times[1]-1]
        for n in times:
            if lines[n-1] not in bold:return '項目名稱沒有粗體：'+lines[n-1]
        if not times and WHEN.search(block):return '名稱和時間擠在同一行：'+lines[0]


def brief_problem(text,bold):
    """12/25 the owner on a title, a lone "接下來" and closing notes that repeated the first line: "沒有必要"."""
    if not text.startswith('14 天內'):return '第一行不是結論，前面多加了東西'
    extra=[w for w in ('學業待辦（','＊待核對','＋另有','要看全部','項沒日期') if w in text]
    # Only a heading line counts (a title may contain the words), and only when no other list stands above it.
    heading=re.search(r'(?m)^(?:📅\s*)?接下來\s*$',text)
    if heading and not re.search('今天、明天|已過期・',text[:heading.start()]):extra.append('接下來')
    if extra:return '又出現多餘的標題或說明：'+'、'.join(extra)
    undated=text.partition('📝 沒寫期限\n')[2].partition('\n\n🧳')[0].partition('\n\n⚠️')[0]
    for block in filter(None,undated.split('\n\n')):
        if block.split('\n')[0].strip() not in {b.strip() for b in bold}:return '項目名稱沒有粗體：'+block.split('\n')[0]
    return layout_problem(text,bold)


def rated(over):
    """Names of the undated notices that are only counted in the list (or, with over, left out of it)."""
    db=sqlite3.connect('file:'+(HERMES/'shared/academic-state/academic.db').as_posix()+'?mode=ro',uri=True)
    try:rows=[json.loads(x[0]) for x in db.execute("select value from metadata where key like 'rating:%'")]
    finally:db.close()
    return sorted({x['label'] for x in rows if x.get('label') and bool(x['over'])==over and (over or x['importance']=='optional')})


def named(name,text):
    """Whether a reply mentions this item: its whole name, or most of it when reworded. Three shared characters
    were not enough, two sign-ups share 報名."""
    pairs=[name[i:i+2] for i in range(len(name)-1)]
    return name in text or len(name)>3 and 3*sum(x in text for x in pairs)>=2*len(pairs)


def cases(now):
    items=source_items()
    courses=sorted({x['course'] for x in items if x.get('course')})
    rel=[x for x in items if x.get('course')=='相對論' and x.get('kind')=='homework' and not x.get('submitted')
         and x.get('due_at') and x['due_at']>=now.isoformat()]
    rel.sort(key=lambda x:x['due_at'])
    with_file=[x for x in rel if files(x)]
    seat=next((x for x in items if x.get('kind')=='announcement' and '座位' in (x.get('title') or '') and files(x)),None)
    bare=next((c for c in courses if not any(files(x) for x in items if x.get('course')==c)),None)
    fake='化學實驗'
    assert all(fake not in c for c in courses),'pick another missing course name'
    result=[dict(name='開新對話',send='/new',expect='text',check=lambda r:None)]
    def mentions(*words):
        def check(r):
            missing=[w for w in words if w not in r['text']]
            return '回答少了：'+'、'.join(missing) if missing else None
        return check
    if rel:
        # brief.when writes 今天/明天 for the next two days, a date otherwise (11/19 run: "明天23:59" was right).
        when=datetime.fromisoformat(rel[0]['due_at']).astimezone(now.tzinfo)
        days=(when.date()-now.date()).days
        due='今天' if days==0 else '明天' if days==1 else when.strftime('%m/%d').lstrip('0').replace('/0','/')
        result.append(dict(name='列出某課作業',send='給我相對論的作業',expect='text',check=mentions(rel[0]['title'],due)))
    if with_file:
        f=files(with_file[0])[0]
        result.append(dict(name='沒有關鍵字的追問要檔案',send='傳題目給我',expect='document',file=f))
    if seat:
        f=files(seat)[0]
        result.append(dict(name='要公告附件',send='傳'+seat['course']+'的期中考座位表給我',expect='document',file=f,
            any_of=[x['name'] for x in files(seat)]))
    # A file never downloaded before: a cached copy hid that every download from the gateway failed.
    cache=HERMES/'shared/academic-state/attachments'
    fresh=next((x for x in items if x.get('kind')=='announcement' and files(x) and len(files(x))==1
        and re.search(r'講義|ch\d',x.get('title') or '',re.I)
        and not (cache/re.sub(r'[^0-9A-Za-z_-]','_',x.get('id') or '')).is_dir()),None)
    if fresh:
        result.append(dict(name='下載沒抓過的檔案',send='傳'+fresh['course']+'「'+fresh['title']+'」的檔案給我',expect='document',file=files(fresh)[0]))
    if bare:
        def no_file(r):
            if r['documents']:return '這門課沒有附件，卻傳了檔案：'+', '.join(d['name'] for d in r['documents'])
            if not re.search(r'沒有|找不到|未確認|無',r['text']):return '沒有說明找不到附件'
        result.append(dict(name='沒有附件時照實說',send='傳'+bare+'的題目給我',expect='text',check=no_file))
    def unknown(r):
        if not re.search(r'找不到|沒有|未確認|不在',r['text']):return '沒有說找不到這門課'
    result.append(dict(name='不存在的課',send=fake+'有什麼作業',expect='text',check=unknown))
    # 12/25: the owner wanted text that is easy to read, not a picture, with a blank line between items.
    def brief_sent(r):
        if r['documents']:return '應該用文字回答，卻傳了圖片'
        return brief_problem(r['text'],r['bold'])
    result.append(dict(name='近況清單',send='最近有什麼事',expect='text',check=brief_sent))
    # 12/25: "那個 9 項沒日期到底是什麼". What the list only counts or leaves out must be explained when asked.
    def explains(names):
        def check(r):
            if r['documents']:return '應該用文字回答，卻傳了檔案'
            if '**' in r['text']:return '粗體符號 ** 直接露出來'
            if 'only_if_asked' in r['text'] or 'treated_as_over' in r['text']:return '把內部欄位名稱講出來了'
            missing=[n for n in names if not named(n,r['text'])]
            return '沒講到：'+'、'.join(missing) if missing else None
        return check
    if rated(False):result.append(dict(name='近況清單追問有興趣再看',send='有興趣再看的是哪些',expect='text',check=explains(rated(False))))
    if rated(True):result.append(dict(name='近況清單追問已經過了',send='哪些你當成已經過了所以沒列',expect='text',check=explains(rated(True))))
    # 12/12: "企業資源規劃NEO的密碼" got "use Vault" although the course handout states the default password.
    handout=course_password()
    if handout:
        def from_handout(r):
            if 'Vault' in r['text'] or 'vault' in r['text']:return '叫本人用 Vault，沒去查講義'
            if handout[1] not in r['text']:return '沒說出講義寫的預設密碼'
        result.append(dict(name='課程系統預設密碼',send=handout[0]+'NEO的密碼',expect='text',check=from_handout))
        result.append(dict(name='沒打課名問系統密碼',send='NEO的密碼是什麼',expect='text',check=from_handout))
    if PHOTO.exists():
        def sees(r):
            if DENIAL.search(r['text']):return '說看不到圖片'
            if not re.search(r'勞侖茲|洛倫茲|Lorentz|電磁場',r['text']):return '沒有說出圖上在算勞侖茲變換'
        result.append(dict(name='傳照片問內容',send='這張在算什麼？',photo=str(PHOTO),expect='text',check=sees,seconds=60))
    names=roster_photo()
    if names:
        course,picked,png=names
        def numbers(r):
            if re.search(r'看不清|字跡|不清楚',r['text']):return '說照片看不清楚'
            missing=[n for n,no in picked if no not in r['text']]
            if missing:return '沒給出 '+'、'.join(missing)+' 的學號'
        result.append(dict(name='照片姓名查學號',send='幫我找一下他們的學號，在'+course,photo=str(png),expect='text',check=numbers,seconds=90))
    return result


def limit(case):
    size=(case.get('file') or {}).get('size') or 0
    # A photo is transcribed (~20 s) before the model answers.
    return case.get('seconds') or LIMIT+int(size/1_000_000*10)


def tools_used(since):
    db=sqlite3.connect(CHAT)
    names=[]
    for (calls,) in db.execute('select tool_calls from messages where timestamp>=? and tool_calls is not null',(since,)):
        for call in json.loads(calls):
            fn=call.get('function') or {}
            names.append(fn.get('name'))
            if fn.get('name')=='tool_call':
                try:names+=[x.get('name') for x in json.loads(fn.get('arguments') or '{}').get('calls',[])]
                except ValueError:pass
    return names


def tool_missing(since):
    db=sqlite3.connect(CHAT)
    return db.execute("select 1 from messages where role='tool' and timestamp>=? and content like '%is not available in this session%'",(since,)).fetchone() is not None


async def ask(client,case):
    started=time.time()
    sent=await (client.send_file(BOT,case['photo'],caption=case['send']) if case.get('photo') else client.send_message(BOT,case['send']))
    replies=[];last=None
    while time.time()-started<limit(case)+60:
        await asyncio.sleep(2)
        new=[m async for m in client.iter_messages(BOT,min_id=sent.id) if not m.out]
        if len(new)!=len(replies):replies=new;last=time.time()
        has_file=any(m.file for m in replies)
        if case['expect']!='document' or has_file:
            if replies and time.time()-last>=6:break
        # Telegram uploads ~5 MB lecture notes in about 25 s after the text; give the file until its
        # limit before treating a text-only answer (e.g. an honest "下載失敗") as final.
        # 11/19 run: a 4.9 MB file reached Telegram 80 s after the text; moving on early made it land in
        # the next case and the bot treated the next question as a correction of the running turn.
        elif replies and time.time()-started>=limit(case)+60 and time.time()-last>=6:break
    replies=sorted(replies,key=lambda m:m.id)
    first_useful=next((m for m in replies if (m.file if case['expect']=='document' else m.raw_text)),None)
    seconds=round((first_useful.date.timestamp() if first_useful else time.time())-sent.date.timestamp())
    from telethon.extensions import html as rich
    from telethon.tl.types import MessageEntityBold
    return dict(bold=[t for m in replies for e,t in m.get_entities_text() if isinstance(e,MessageEntityBold)],sent=dict(text=case['send'],date=sent.date.astimezone().strftime('%H:%M:%S')),started=sent.date.timestamp(),
        seconds=seconds,text='\n'.join(m.raw_text for m in replies if m.raw_text),
        documents=[dict(name=m.file.name or '圖片',size=m.file.size) for m in replies if m.file],
        messages=[dict(out=False,date=m.date.astimezone().strftime('%H:%M:%S'),text=m.raw_text or '',html=rich.unparse(m.raw_text or '',m.entities or []),
            file=((m.file.name or '圖片')+'（'+str(round(m.file.size/1024))+' KB）') if m.file else None) for m in replies])


def judge(case,reply):
    problems=[]
    if case['send']=='/new':return problems
    if not reply['messages']:return ['沒有回覆']
    if reply['seconds']>limit(case):problems.append('太慢：'+str(reply['seconds'])+' 秒（上限 '+str(limit(case))+'）')
    if HANDOFF.search(reply['text']):problems.append('說要轉派或稍後再給，而不是直接回答')
    bad=[t for t in tools_used(reply['started']) if t not in ALLOWED_TOOLS]
    # 12/12: the tool was silently missing from the session for a day; the bot then answered without it.
    if tool_missing(reply['started']):problems.append('academic_workflow 沒有載入（is not available in this session）')
    if bad:problems.append('用了不該用的工具：'+'、'.join(sorted(set(bad))))
    if case['expect']=='document':
        names=case.get('any_of') or [case['file']['name']]
        got=[d for d in reply['documents'] if d['name'] in names]
        if not got:problems.append('沒收到檔案 '+names[0]+'（收到：'+(', '.join(d['name'] for d in reply['documents']) or '無')+'）')
        elif case['file'].get('size') and case['file']['name']==got[0]['name'] and got[0]['size']!=case['file']['size']:
            problems.append('檔案大小不符：'+str(got[0]['size'])+' ≠ TronClass '+str(case['file']['size']))
    elif case.get('check'):
        issue=case['check'](reply)
        if issue:problems.append(issue)
    return problems


def render(results,out):
    rows=[]
    for r in results:
        rows.append('<div class="b me">'+html.escape(r['sent']['text'])+'<span class="t">'+r['sent']['date'][:5]+'</span></div>')
        for m in r['messages']:
            body=('📄 '+html.escape(m['file'])+'\n' if m['file'] else '')+m['html']
            rows.append('<div class="b bot">'+body.strip()+'<span class="t">'+m['date'][:5]+'</span></div>')
        if r['case']!='開新對話':
            ok=not r['problems']
            rows.append('<div class="v '+('ok' if ok else 'bad')+'">'+('✅ ' if ok else '❌ ')+html.escape(r['case'])+'｜'+str(r['seconds'])+' 秒'
                +''.join('<br>• '+html.escape(p) for p in r['problems'])+'</div>')
    passed=sum(1 for r in results if r['case']!='開新對話' and not r['problems']);total=len(results)-1
    page=('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=390"><style>'
        'body{margin:0;width:390px;background:#c8d9b5;font:16px/1.35 -apple-system,"Segoe UI","Microsoft JhengHei",sans-serif}'
        '.h{background:#f7f7f7;padding:10px 14px;font-weight:600;border-bottom:1px solid #ccc}.h small{display:block;font-weight:400;color:#888;font-size:12px}'
        '.c{padding:8px 8px 16px;display:flex;flex-direction:column;gap:6px}'
        '.b{max-width:84%;padding:7px 10px 16px;border-radius:14px;white-space:pre-wrap;word-break:break-word;position:relative}'
        '.bot{background:#fff;align-self:flex-start}.me{background:#e1ffc7;align-self:flex-end}'
        '.t{position:absolute;right:8px;bottom:2px;font-size:11px;color:#8a8a8a}'
        '.v{align-self:center;font-size:13px;padding:4px 10px;border-radius:10px;max-width:92%}.ok{background:#dff3d8;color:#235c1b}.bad{background:#fde2e1;color:#8a1f17}'
        '</style><div class="h">學業助理 回歸測試<small>'+datetime.now().strftime('%m/%d %H:%M')+'｜通過 '+str(passed)+'/'+str(total)
        +'｜390px 手機寬度</small></div><div class="c">'+''.join(rows)+'</div>')
    out.mkdir(parents=True,exist_ok=True)
    page_path=out/'smoke.html';page_path.write_text(page,encoding='utf-8')
    png=out.resolve()/('smoke-'+datetime.now().strftime('%Y%m%d-%H%M')+'.png')
    chrome=next((p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists()),None)
    if chrome:
        height=200+sum(90+40*r['text'].count('\n') for r in results)
        subprocess.run([chrome,'--headless','--disable-gpu','--hide-scrollbars','--window-size=390,'+str(height),
            '--force-device-scale-factor=2','--screenshot='+str(png),page_path.resolve().as_uri()],capture_output=True,timeout=60)
    return png if png.exists() else page_path,passed,total


async def main():
    import winreg
    from telethon import TelegramClient
    parser=argparse.ArgumentParser();parser.add_argument('--out',default='test-screenshots');parser.add_argument('--only')
    args=parser.parse_args()
    # 11/19: a commander-only restart left the old plugin loaded; a live run would test old code.
    sys.path.insert(0,str(HERMES/'shared/academic-workflow'))
    from native import plugin_newer_than_gateway
    changed=plugin_newer_than_gateway(HERMES/'shared/academic-workflow')
    if changed:sys.exit('機器人還在用舊版程式（'+'、'.join(changed)+' 在它啟動後改過）：先執行 hermes gateway restart（不要加 -p）')
    def env(name):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,'Environment') as key:return winreg.QueryValueEx(key,name)[0]
    client=TelegramClient(SESSION,int(env('TELEGRAM_API_ID')),env('TELEGRAM_API_HASH'))
    await client.connect()
    if not await client.is_user_authorized():sys.exit('Telethon session not authorized')
    plan=cases(datetime.now(timezone.utc).astimezone())
    if args.only:plan=[plan[0]]+[plan[int(i)] if i.isdigit() else next(c for c in plan if i in c['name']) for i in args.only.split(',')]
    results=[]
    for case in plan:
        reply=await ask(client,case)
        problems=judge(case,reply)
        results.append(dict(case=case['name'],seconds=reply['seconds'],problems=problems,sent=reply['sent'],messages=reply['messages'],text=reply['text']))
        print(('PASS ' if not problems else 'FAIL ')+case['name']+' '+str(reply['seconds'])+'s '+'; '.join(problems),flush=True)
    await client.disconnect()
    image,passed,total=render(results,Path(args.out))
    (Path(args.out)/'smoke-result.json').write_text(json.dumps(results,ensure_ascii=False,indent=1),encoding='utf-8')
    print('passed',passed,'/',total,'->',image)
    sys.exit(0 if passed==total else 1)


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    asyncio.run(main())
