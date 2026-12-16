"""One commander-only publisher with separate text/document provider receipts."""
from datetime import datetime,timedelta
from pathlib import Path
import hashlib
import json
import socket
import urllib.request
import urllib.error
from uuid import uuid4
from workflow import iso,digest,encoded,DeliveryRetry
from native import commander_scope
from operations import export_agenda


class TelegramTransport:
    def __init__(self,config):self.config=config;self._credentials=None

    def credentials(self):
        # One tick sends a text and several documents; read secrets and config once.
        if self._credentials:return self._credentials
        with commander_scope(self.config):
            from agent.secret_scope import get_secret
            import hermes_yaml as yaml
            token=get_secret('TELEGRAM_BOT_TOKEN','')
            cfg=yaml.safe_load((Path(self.config['hermes_root'])/'profiles/commander/config.yaml').read_text(encoding='utf-8'))
            chat=str(((cfg.get('platforms') or {}).get('telegram') or {}).get('home_channel',{}).get('chat_id',''))
        if not token or not chat.isdigit():raise ValueError('Commander destination unavailable')
        self._credentials=(token,chat)
        return self._credentials

    def request(self,method,data,content_type='application/json'):
        token,_=self.credentials()
        req=urllib.request.Request('https://api.telegram.org/bot'+token+'/'+method,data=data,
            headers={'Content-Type':content_type},method='POST')
        try:
            with urllib.request.urlopen(req,timeout=25) as response:result=json.load(response)
        except urllib.error.HTTPError as exc:
            try:failure=json.loads(exc.read())
            except Exception:failure={}
            if exc.code==429:
                raise DeliveryRetry(failure.get('parameters',{}).get('retry_after',30)) from None
            if exc.code>=500:raise TimeoutError('Telegram response outcome unknown') from None
            # Telegram's description never contains the token; keep it so failures can be diagnosed.
            raise ValueError('Telegram rejected delivery: HTTP '+str(exc.code)+' '+str(failure.get('description',''))[:150]) from None
        except urllib.error.URLError as exc:
            # DNS failure or a refused connection never reached Telegram: safe to retry.
            if isinstance(exc.reason,(socket.gaierror,ConnectionRefusedError)):raise DeliveryRetry(60) from None
            raise TimeoutError('Telegram response outcome unknown') from None
        if result.get('ok') is not True:raise ValueError('Telegram did not confirm request')
        return result['result']

    def probe(self):
        _,chat=self.credentials()
        bot=self.request('getMe',b'{}')
        destination=self.request('getChat',json.dumps({'chat_id':chat}).encode('utf-8'))
        if str(destination.get('id'))!=chat or destination.get('type')!='private':raise ValueError('Commander destination is not the configured private chat')
        return {'bot_id':bot['id'],'bot_name':bot.get('first_name'),'configured_private_chat_verified':True}

    def send_text(self,text):
        _,chat=self.credentials()
        result=self.request('sendMessage',json.dumps({'chat_id':chat,'text':text[:4000],'disable_web_page_preview':True},ensure_ascii=False).encode('utf-8'))
        return {'message_id':str(result['message_id'])}

    def send_artifact(self,path,caption):
        _,chat=self.credentials();boundary='Academic'+uuid4().hex
        chunks=[]
        for key,value in [('chat_id',chat),('caption',caption[:900])]:
            chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+key+'"\r\n\r\n'+value+'\r\n').encode('utf-8'))
        name=Path(path).name.replace('"','').replace('\r','').replace('\n','')
        chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="document"; filename="'+name+'"\r\nContent-Type: application/octet-stream\r\n\r\n').encode('utf-8'))
        chunks.append(Path(path).read_bytes());chunks.append(('\r\n--'+boundary+'--\r\n').encode('ascii'))
        result=self.request('sendDocument',b''.join(chunks),'multipart/form-data; boundary='+boundary)
        if not result.get('document'):raise TimeoutError('Provider did not confirm document receipt')
        return {'message_id':str(result['message_id'])}

    def send_photo(self,path,caption=''):
        _,chat=self.credentials();boundary='Academic'+uuid4().hex
        chunks=[]
        fields=[('chat_id',chat)]+([('caption',caption[:1000])] if caption else [])
        for key,value in fields:
            chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+key+'"\r\n\r\n'+value+'\r\n').encode('utf-8'))
        name=Path(path).name.replace('"','').replace('\r','').replace('\n','')
        chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="photo"; filename="'+name+'"\r\nContent-Type: image/png\r\n\r\n').encode('utf-8'))
        chunks.append(Path(path).read_bytes());chunks.append(('\r\n--'+boundary+'--\r\n').encode('ascii'))
        result=self.request('sendPhoto',b''.join(chunks),'multipart/form-data; boundary='+boundary)
        if not result.get('photo'):raise TimeoutError('Provider did not confirm photo receipt')
        return {'message_id':str(result['message_id'])}


def countdown(due,clock):
    hours=(due-clock).total_seconds()/3600
    if hours<0:return '已過期'
    if hours<24:return str(max(1,int(hours)))+'小時'
    return str(int(hours//24))+'天'


PHONE_LINE=21 # characters per line in the owner's iPhone Telegram


WEEKDAY='一二三四五六日'
KIND={'exam':'考試','homework':'作業','announcement':'公告','forum':'討論區','material':'教材','email':'信件','manual':'你記的'}
SCOPE={'exam':'考試','homework':'作業','announcement':'公告','forum':'討論區','material':'教材','collector':'課程','courses':'課程'}


def width(text):
    # Chinese and full-width characters take a whole cell on the phone; digits and latin about half.
    return sum(1 if ord(c)>=0x2E80 else 0.55 for c in text)


def fit(text,limit):
    if width(text)<=limit:return text
    while text and width(text)+1>limit:text=text[:-1]
    return text.rstrip()+'…'


def item_label(item):
    """Course and title together: "1116第六次考試" alone did not say which class had the exam.
    Same short names as the recent-activity list (brief.short_course / short_title), never cut with "…"."""
    import brief
    head=brief.short_course(item.get('course')) if item.get('course') else KIND.get(item.get('kind'),'')
    title=brief.short_title(item.get('title',''),item.get('course') or '')
    return (head+'｜' if head else '')+title


def _to_clock_tz(raw,clock):
    dt=datetime.fromisoformat(str(raw).replace('Z','+00:00'))
    if clock.tzinfo is not None:
        dt=dt.replace(tzinfo=clock.tzinfo) if dt.tzinfo is None else dt.astimezone(clock.tzinfo)
    return dt


def _format_due_display(due,clock):
    clock_text='24:00' if due.strftime('%H:%M')=='00:00' else due.strftime('%H:%M')
    shown_due=due-timedelta(minutes=1) if clock_text=='24:00' else due
    day='今天' if shown_due.date()==clock.date() else '明天' if shown_due.date()==(clock+timedelta(days=1)).date() else shown_due.strftime('%m/%d')+'（'+WEEKDAY[shown_due.weekday()]+'）'
    return shown_due,day+('' if day.endswith('）') else ' ')+clock_text


def due_line(item,clock):
    due=_to_clock_tz(item['due_at'],clock)
    shown_due,day=_format_due_display(due,clock)
    if item.get('deadline_conflicts'):return day+'（日期矛盾，待核對）'
    if item.get('confidence')=='needs_check':return day+'（日期待核對）'
    if due<=clock:return day+'（已過期）'
    return day+'（還有 '+countdown(shown_due,clock).replace('小時',' 小時').replace('天',' 天')+'）'


def missing_sources(workflow):
    """Name what was not read instead of "部分來源不完整"; Outlook is knowingly not connected."""
    gaps=[]
    for source in workflow.sources():
        if source['complete'] or source['source']=='mail:outlook':continue
        name='TronClass '+SCOPE.get(source['scope'].split(':')[-1],'資料') if source['source']=='tronclass' else 'Gmail 信件' if source['source']=='mail:gmail' else None
        if name and name not in gaps:gaps.append(name)
    return gaps


def digest_sections(active,clock,*,shown,urgent_keys=()):
    soon=[x for x in active if x.get('due_at') and x.get('confidence')!='needs_check' and not x.get('deadline_conflicts')
        and 0<(_to_clock_tz(x['due_at'],clock)-clock).total_seconds()<=86400 or x['key'] in urgent_keys]
    late=[x for x in active if x.get('due_at') and _to_clock_tz(x['due_at'],clock)<=clock and x not in soon]
    rest=[x for x in active if x not in soon and x not in late]
    upcoming=[x for x in rest if x.get('due_at')][:max(0,shown-len(soon))]
    left=len(rest)-len(upcoming)
    return late,soon,upcoming,left


def digest_message(active,clock,*,header,shown,urgent_keys=()):
    """Phone message: what is due soon, each item as 「課程｜標題」 plus its time on the next line."""
    late,soon,upcoming,left=digest_sections(active,clock,shown=shown,urgent_keys=urgent_keys)
    lines=[header]
    if late:
        lines.append('⛔ 已過期、還沒完成')
        for item in late:lines+=['• '+item_label(item),'  '+datetime.fromisoformat(item['due_at']).strftime('%m/%d %H:%M')+' 截止']
    if soon:
        lines.append('⏰ 24 小時內')
        for item in soon:lines+=['• '+item_label(item),'  '+due_line(item,clock)]
    if upcoming:
        lines.append('📅 接下來')
        for item in upcoming:lines+=['• '+item_label(item),'  '+due_line(item,clock)]
    if not soon and not upcoming:lines.append('• 目前沒有有日期的待辦')
    if left:lines.append('＋另有 '+str(left)+' 項（較晚或沒日期）')
    return lines


def _card_due_parts(item,clock,*,is_late=False):
    import brief
    course=brief.short_course(item.get('course')) if item.get('course') else KIND.get(item.get('kind'),'')
    title=brief.short_title(item.get('title',''),item.get('course') or '')
    conflict=bool(item.get('deadline_conflicts'))
    tentative=item.get('confidence')=='needs_check'
    if not item.get('due_at'):
        return dict(course=course,title=title,due_text='日期未確認',countdown='待確認',tentative=not conflict,conflict=conflict,kind='urgent')
    due=_to_clock_tz(item['due_at'],clock)
    shown_due,due_text=_format_due_display(due,clock)
    hours=(shown_due-clock).total_seconds()/3600
    if conflict:
        return dict(course=course,title=title,due_text=due_text,countdown='',tentative=False,conflict=True,kind='upcoming')
    if tentative:
        return dict(course=course,title=title,due_text=due_text,countdown='',tentative=True,conflict=False,kind='upcoming')
    if is_late or due<=clock:
        return dict(course=course,title=title,due_text=due_text+' 截止',
            countdown='已過期',tentative=False,conflict=False,kind='overdue')
    cd='還有 '+countdown(shown_due,clock).replace('小時',' 小時').replace('天',' 天')
    kind='urgent' if 0<hours<=24 else 'upcoming' if hours<=14*24 else 'later'
    return dict(course=course,title=title,due_text=due_text,countdown=cd,tentative=False,conflict=False,kind=kind)


def digest_card_spec(active,clock,*,header,shown,urgent_keys=(),packages=0,gaps=(),parked=0):
    late,soon,upcoming,left=digest_sections(active,clock,shown=shown,urgent_keys=urgent_keys)
    sections=[]
    if late:
        sections.append(dict(kind='overdue',label='已過期・還沒完成',items=[_card_due_parts(x,clock,is_late=True) for x in late]))
    if soon:
        sections.append(dict(kind='urgent',label='24 小時內截止',items=[_card_due_parts(x,clock) for x in soon]))
    if upcoming:
        sections.append(dict(kind='upcoming',label='接下來',items=[_card_due_parts(x,clock) for x in upcoming]))
    notes=[]
    if left:notes.append('＋另有 '+str(left)+' 項（較晚或沒日期）')
    shown_items=late+soon+upcoming
    if any(x.get('deadline_conflicts') for x in shown_items):
        notes.append('⚠️ 標記「日期矛盾」的項目有多個不同截止日，請核對原公告')
    if any(x.get('confidence')=='needs_check' and not x.get('deadline_conflicts') for x in shown_items):
        notes.append('＊標記「待核對」的日期由公告推導，請以原公告為準')
    if packages:notes.append('📎 附 '+str(packages)+' 份準備材料')
    if gaps:notes.append('ℹ️ '+'、'.join(gaps)+' 沒讀完整，可能漏列')
    if parked:notes.append('ℹ️ '+str(parked)+' 項準備材料卡住')
    tone='urgent' if urgent_keys or soon else 'overdue' if late else 'materials' if '新材料' in header else 'default'
    total=len(shown_items)
    subtitle='共列出 '+str(total)+' 項近期待辦' if total else '目前沒有近期截止項目'
    return dict(
        title=header,
        subtitle=subtitle,
        date_label=clock.strftime('%m/%d')+' 週'+WEEKDAY[clock.weekday()]+' '+clock.strftime('%H:%M'),
        tone=tone,
        sections=sections,
        empty_text='目前沒有有日期的待辦',
        notes=notes,
        footer_hint='要看全部，傳「最近有什麼事」給我',
    )


def digest_caption(active,clock,*,header,shown,urgent_keys=(),packages=0,gaps=(),parked=0):
    late,soon,upcoming,left=digest_sections(active,clock,shown=shown,urgent_keys=urgent_keys)
    parts=[header]
    if soon:
        first=soon[0]
        if not first.get('due_at'):
            parts.append('最近：'+item_label(first)+'（日期未確認）')
        elif first.get('deadline_conflicts'):
            parts.append('最近：'+item_label(first)+'（'+due_line(first,clock)+'）')
        elif _to_clock_tz(first['due_at'],clock)<=clock:
            _,due_text=_format_due_display(_to_clock_tz(first['due_at'],clock),clock)
            parts.append('已過期：'+item_label(first)+'（'+due_text+' 截止）')
        else:
            parts.append('最近：'+item_label(first)+'（'+due_line(first,clock)+'）')
    elif late:
        first=late[0]
        if first.get('deadline_conflicts'):
            parts.append('最近：'+item_label(first)+'（'+due_line(first,clock)+'）')
        else:
            _,due_text=_format_due_display(_to_clock_tz(first['due_at'],clock),clock)
            parts.append('已過期：'+item_label(first)+'（'+due_text+' 截止）')
    elif upcoming:
        parts.append('最近：'+item_label(upcoming[0])+'（'+due_line(upcoming[0],clock)+'）')
    else:
        parts.append('目前沒有有日期的待辦')
    lines=['｜'.join(parts)]
    extra=[]
    if left:extra.append('另有 '+str(left)+' 項較晚或沒日期')
    if packages:extra.append('附 '+str(packages)+' 份準備材料')
    if gaps:extra.append('、'.join(gaps)+' 沒讀完整')
    if parked:extra.append(str(parked)+' 項材料卡住')
    if extra:lines.append('；'.join(extra))
    lines.append('要看全部，傳「最近有什麼事」給我')
    return '\n'.join(lines)


def active_window(config,clock):
    return int(config.get('daily_hour',8))<=clock.hour<int(config.get('followup_until_hour',22))


def digest_order(item):
    # Strictly by date, undated last: ranking announcement-derived dates last hid a registration due
    # in 3 days behind items due in 47. Those dates still show a "?" so the owner knows to check them.
    return (not item.get('due_at'),item.get('due_at') or '')


def prepare_digest(workflow,config,*,native=None,now=None,force=False):
    clock=datetime.fromisoformat(iso(now))
    hour=int(config.get('daily_hour',8))
    current={x['key']:x for x in workflow.agenda(now=now)}
    risk=[];risk_items={};within_six=False
    for item in current.values():
        if item['human_complete'] or item['human_state'] in {'past_exam','closed','overdue'} or not item.get('due_at') or item.get('confidence')=='needs_check':continue
        hours=(datetime.fromisoformat(item['due_at'])-clock).total_seconds()/3600
        band=6 if 0<hours<=6 else 24 if 0<hours<=24 else None
        # Keyed on the deadline, not the revision: a refreshed TronClass record re-sent the same exam
        # reminder at 09:44 and 12:04. A moved deadline is still a new reminder.
        if band:risk.append(digest([item['key'],item['due_at'],band]));risk_items[risk[-1]]=item['key'];within_six=within_six or band==6
    fresh_risk=[x for x in risk if not workflow.get_meta('alert:'+x)]
    urgent=bool(fresh_risk) and (clock.hour>=hour or within_six)
    if not force and clock.hour<hour and not urgent:return {'state':'waiting_daily_window'}
    backoff=workflow.get_meta('digest_backoff') or {}
    if not force and backoff.get('until') and datetime.fromisoformat(backoff['until'])>clock:
        return {'state':'delivery_backoff','until':backoff['until']}
    pending=next((x for x in workflow.publications() if x['payload'].get('type')=='digest' and x['state']=='pending'),None)
    if pending:return {'state':'awaiting_delivery','key':pending['key']}
    known_packages=[x for x in workflow.publications() if x['payload'].get('type','package')=='package' and current.get(x['item_key'],{}).get('revision')==x['revision']]
    packages=[x for x in known_packages if x['state']=='pending']
    day=clock.date().isoformat()
    slot=day
    followup=False
    existing=workflow.get_meta('digest_slot:'+slot)
    if existing and urgent:slot='urgent:'+digest(fresh_risk)
    elif existing and packages and active_window(config,clock) and workflow.get_meta('followups:'+day,0)<int(config.get('max_followups_per_day',2)):
        # Materials verified after the daily digest go out the same day instead of waiting a night.
        slot='materials:'+digest(sorted(x['key'] for x in packages));followup=True
    elif existing:return {'state':'slot_already_prepared','key':existing}
    existing=workflow.get_meta('digest_slot:'+slot)
    if existing:return {'state':'slot_already_prepared','key':existing}
    source_health=[(s['source'],s['scope'],bool(s['complete']),s['errors']) for s in workflow.sources()]
    preparation=config.get('preparation_enabled',True) is not False
    parked=[] if not preparation else [x['item_key'] for x in workflow.preparations() if current.get(x['item_key'],{}).get('revision')==x['revision'] and (x['error']=='verification_parked' or native and x['task_id'] and (native.get(x['task_id']) or {}).get('status')=='blocked')]
    fingerprint=digest(dict(agenda=[(x['key'],x['revision'],x['human_state']) for x in current.values()],packages=[x['key'] for x in known_packages],risk=risk,source_health=source_health,parked=parked))
    # Undelivered verified materials are always news, even if the agenda itself did not change.
    # When always_send_daily is enabled, the regular daily digest (slot == day) still goes out once per day.
    if not packages and not (config.get('always_send_daily') and slot==day) and fingerprint in {workflow.get_meta('last_digest_fingerprint'),workflow.get_meta('last_attempted_fingerprint')}:return {'state':'no_material_change'}
    # Until one preparation is verified the digest waits, but near deadlines are never held back.
    if preparation and not known_packages and not urgent and not workflow.get_meta('first_preparation_verified'):return {'state':'waiting_first_verified_preparation'}
    overview=export_agenda(workflow,now=now,native=native,preparation=preparation)
    folder=workflow.root/'deliveries'/day/fingerprint[:16];folder.mkdir(parents=True,exist_ok=True)
    durable=folder/'學業總覽.md'
    try:
        with durable.open('xb') as handle:handle.write(overview.read_bytes())
    except FileExistsError:
        pass
    # 11/19 the owner: the attached 學業總覽.md "不是很有用". On the phone it opens as a raw Markdown
    # table and repeats the message above it, so it stays on the computer and only real materials go out.
    artifacts=[]
    for package in packages:
        artifacts.extend(package['payload']['artifacts'])
    artifacts=list({f['sha256']:f for f in artifacts}.values())
    # A date guessed from an announcement that has already passed ("運動會規程 11/11 已過期?") is not
    # something to act on; it stays in the attached overview only.
    active=[x for x in current.values() if not x['human_complete'] and x['human_state'] not in {'past_exam','closed'}
        and not (x['human_state']=='overdue' and (x.get('confidence')=='needs_check' or x.get('due_at') and datetime.fromisoformat(x['due_at'])<clock-timedelta(days=7)))]
    active.sort(key=digest_order)
    shown=int(config.get('digest_items',5))
    urgent_keys={risk_items[x] for x in fresh_risk} if slot.startswith('urgent:') else set()
    header='📚 新材料' if followup else '⚠️ 期限提醒' if urgent_keys else '📚 今日學業'
    lines=digest_message(active,clock,header=header,shown=shown,urgent_keys=urgent_keys)
    if packages:lines.append('📎 附 '+str(len(packages))+' 份準備材料')
    gaps=missing_sources(workflow)
    if gaps:lines.append('ℹ️ '+'、'.join(gaps)+' 沒讀完整，可能漏列')
    if parked:lines.append('ℹ️ '+str(len(parked))+' 項準備材料卡住')
    lines.append('要看全部，傳「最近有什麼事」給我')
    key='digest:'+slot+':'+fingerprint
    # An undelivered row with the same slot and content stays as history; a retry needs its own key.
    earlier=sum(1 for x in workflow.publications() if x['key']==key or x['key'].startswith(key+':retry'))
    if earlier:key+=':retry'+str(earlier)
    payload=dict(type='digest',title='學業總覽與學習準備',message='\n'.join(lines),artifacts=artifacts,
        fingerprint=fingerprint,package_keys=[x['key'] for x in packages],source_versions={k:v['revision'] for k,v in current.items()},slot=slot,alert_keys=risk)
    if config.get('digest_image',True) is not False:
        try:
            import card_render
            spec=digest_card_spec(active,clock,header=header,shown=shown,urgent_keys=urgent_keys,
                packages=len(packages),gaps=gaps,parked=len(parked))
            card_path=card_render.render_card_png(config,spec,folder/'今日學業.png',timeout=30)
            if card_path:
                payload['photo']=dict(path=str(card_path),sha256=hashlib.sha256(card_path.read_bytes()).hexdigest())
                payload['caption']=digest_caption(active,clock,header=header,shown=shown,urgent_keys=urgent_keys,
                    packages=len(packages),gaps=gaps,parked=len(parked))
        except Exception as exc:
            import logging;logging.getLogger(__name__).warning('digest card render failed: %s',exc)
    with workflow.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        # Unique slot metadata and durable outbox are committed together.
        row=db.execute('SELECT value FROM metadata WHERE key=?',('digest_slot:'+slot,)).fetchone()
        if row and json.loads(row['value']):return {'state':'slot_already_prepared','key':json.loads(row['value'])}
        db.execute('INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?)',(key,'',fingerprint,encoded(payload),'pending',clock.isoformat(),None))
        db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('digest_slot:'+slot,encoded(key)))
        if followup:
            row=db.execute('SELECT value FROM metadata WHERE key=?',('followups:'+day,)).fetchone()
            db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('followups:'+day,encoded((json.loads(row['value']) if row else 0)+1)))
        for package in packages:db.execute("UPDATE outbox SET state='bundled' WHERE key=?",(package['key'],))
    return {'state':'prepared','key':key,'packages':len(packages),'artifacts':len(artifacts)}


BENIGN_MAIL_ERRORS=('candidate_body_','message_body_excerpt','scan_budget_reached')
HINTS={
    'tronclass':'TronClass 讀取失敗；登入可能過期，請在 FJU-TronClass-MCP 重新登入後等待下一輪讀取。',
    'gmail':'Gmail 讀取失敗；請檢查本機 Gmail 授權與 mail_python 環境。',
    'interpretation':'公告／信件解析服務連續失敗；請檢查 commander 的模型授權或額度，24 小時後會自動重試。',
    'verification':'產物驗證服務連續失敗；請檢查 commander 的模型授權或額度，24 小時後會自動重試。',
    'worker':'背景準備卡因授權或非暫時性錯誤停住；請檢查背景準備專員（academic-assistant）的模型授權，再於看板解除封鎖。',
    'gateway':'Hermes 已自動更新，機器人自動重啟 3 次都沒換到新版，派工等功能會出錯；請在電腦執行 hermes gateway restart（不要加 -p）。',
}
GATEWAY_MANUAL_HINT='Hermes 已自動更新，但機器人還在跑舊版（自動重啟已關閉），派工等功能會出錯；請在電腦執行 hermes gateway restart（不要加 -p）。'
# A stale gateway breaks features immediately; do not wait the two hours used for flaky sources.
# A Hermes update that removed something we use is broken already, and the owner must hear before he finds out.
FAST_ALERT={'gateway':10,'compat':0}
COMPAT_TRIES=3
COMPAT_RETRY=timedelta(hours=6)


def hermes_compat(workflow,config,*,payloads=None,check=None,now=None):
    """(problems, record) for the newest installed Hermes: what this plugin uses that it no longer has.

    12/02 and 12/15: Store updates silently changed the image note and moved a module; the owner found
    out days later from wrong answers. The check runs once per Hermes version and per change of our code,
    in its own process (compat.py), right after the update lands, before or while the gateway restarts."""
    if config.get('check_hermes_compat',True) is False or not config.get('hermes_root'):return [],{}
    import compat
    if payloads is None:
        from native import installed_payloads
        payloads=installed_payloads()
    if not payloads:return [],{}
    payload=str(payloads[0]);home=config['hermes_root']
    key='compat:'+digest([payload,compat.fingerprint(compat.default_sources(home))])
    record=workflow.get_meta(key) or {}
    clock=datetime.fromisoformat(iso(now))
    # After three failed runs, try again every six hours: a file locked while the update landed heals itself.
    due=record.get('tries',0)<COMPAT_TRIES or clock-datetime.fromisoformat(record.get('at') or clock.isoformat())>=COMPAT_RETRY
    if 'problems' not in record and due:
        try:
            result=(check or compat.check_in_subprocess)(payload,home)
            record={'problems':result['problems'],'checked':result.get('checked',0),'payload':payload}
        except Exception as exc:
            record={'tries':record.get('tries',0)+1,'error':(type(exc).__name__+': '+str(exc))[:240],'payload':payload,'at':clock.isoformat()}
        workflow.set_meta(key,record)
    if 'problems' in record:return record['problems'],record
    if record.get('tries',0)>=COMPAT_TRIES:
        # A check that cannot run is not a pass: say so instead of staying quiet after an update.
        return [{'what':'相容性檢查','where':'compat.py','detail':'連續 '+str(COMPAT_TRIES)+' 次無法執行（'+record['error']+'）'}],record
    return [],record


def health_problems(workflow,*,recovery=(),preparation=True,gateways=(),compat=()):
    problems={}
    if gateways:problems['gateway']=list(gateways)
    if compat:problems['compat']=list(compat)
    for source in workflow.sources():
        if source['source']=='tronclass' and source['scope']=='collector' and not source['complete']:
            problems['tronclass']=source['errors']
        if source['source']=='mail:gmail':
            hard=[e for e in source['errors'] if not str(e).startswith(BENIGN_MAIL_ERRORS)]
            if hard:problems['gmail']=hard
    current={x['key']:x['revision'] for x in workflow.agenda()}
    interpret=[k for k,v in workflow.meta_items('interpret:').items() if isinstance(v,dict) and v.get('parked')]
    if interpret:problems['interpretation']=[str(len(interpret))+' items']
    verification=[x for x in workflow.preparations() if preparation and x['error']=='verification_parked' and current.get(x['item_key'])==x['revision']]
    if verification:problems['verification']=[str(len(verification))+' items']
    stuck=[x['task_id'] for x in recovery if x.get('state') in {'not_retryable','parked'}]
    if stuck:problems['worker']=stuck
    return problems


RESTART_TRIES=3
RESTART_GAP=timedelta(minutes=10)


def spawn_gateway_restart(config):
    """Start "hermes gateway restart" in its own process so it outlives the gateway it stops.
    No -p and no HERMES_PROFILE: a commander-only restart keeps the old program loaded.
    12/09, 12/12, 12/14: all three automatic tries failed after each Store update. Cron runs this with
    HERMES_HOME=<root>/profiles/commander, so "gateway restart" only stopped commander's Telegram adapter
    ("Profile 'commander' unserved") and the multiplexer kept running the old payload. HERMES_HOME must
    be the Hermes root."""
    import os,shutil,subprocess
    env={k:v for k,v in os.environ.items() if k.upper() not in {'HERMES_PROFILE','HERMES_KANBAN_TASK','HERMES_HOME'}}
    configured=config.get('hermes_root') or os.environ.get('HERMES_HOME')
    root=Path(configured) if configured else Path('.')
    # A profile folder (…/profiles/<name>) is never the root, even if hermes_root were set to one.
    if root.parent.name=='profiles':root=root.parent.parent
    # Nothing configured: let hermes find its default home instead of pointing it at the cwd.
    if configured:env['HERMES_HOME']=str(root)
    binary=shutil.which('hermes') or str(Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft/WindowsApps/hermes.exe')
    # Not DETACHED_PROCESS: Windows then ignores CREATE_NO_WINDOW and a console window can flash on
    # the owner's desktop. A Windows child keeps running after its parent exits anyway.
    flags=sum(getattr(subprocess,name,0) for name in ('CREATE_NEW_PROCESS_GROUP','CREATE_NO_WINDOW'))
    subprocess.Popen([binary,'gateway','restart'],env=env,cwd=str(root),creationflags=flags,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)


def restart_stale_gateway(workflow,config,gateways,clock,restart=None):
    """True while an automatic restart is in progress or may still be tried; False once it gave up.

    11/28: the Store app updated Hermes and the owner got "請在電腦執行 hermes gateway restart" at
    16:01, then had to ask for it. The gateway lets running agents finish before it stops, so
    restarting it from here is safe; the owner hears only if three tries ten minutes apart fail."""
    if config.get('auto_restart_gateway',True) is False or (restart is None and not config.get('hermes_root')):return False
    key='gateway_restart:'+digest(sorted(gateways))
    record=workflow.get_meta(key) or {'attempts':0}
    if record.get('at') and clock-datetime.fromisoformat(record['at'])<RESTART_GAP:return True
    if record['attempts']>=RESTART_TRIES:
        # Given up: a later manual restart must not be reported as an automatic one.
        workflow.delete_meta('gateway_restart_pending');return False
    try:(restart or spawn_gateway_restart)(config);record['error']=None
    except Exception as exc:record['error']=type(exc).__name__
    record.update(attempts=record['attempts']+1,at=clock.isoformat(),gateways=sorted(gateways))
    workflow.set_meta(key,record)
    # Only a command that actually started may later be credited with fixing it.
    # A failed launch also clears an earlier mark, so a fix after it is not credited to these tries.
    if record['error'] is None:workflow.set_meta('gateway_restart_pending',key)
    else:workflow.delete_meta('gateway_restart_pending')
    return True


def prepare_health(workflow,config,*,now=None,recovery=(),gateways=None,restart=None,compat=None):
    """Queue one Telegram alert when infrastructure stays broken, and one when it recovers."""
    clock=datetime.fromisoformat(iso(now))
    if compat is None:compat,compat_record=hermes_compat(workflow,config,now=clock.isoformat())
    else:compat_record={'problems':list(compat),'checked':len(compat)}
    threshold=timedelta(minutes=int(config.get('health_alert_after_minutes',120)))
    if gateways is None:
        from native import stale_gateways
        gateways=stale_gateways() if config.get('hermes_root') and config.get('check_gateway',True) else []
    if gateways and restart_stale_gateway(workflow,config,gateways,clock,restart):gateways=[]
    elif not gateways and workflow.get_meta('gateway_restart_pending'):
        workflow_pending=workflow.get_meta('gateway_restart_pending');workflow.delete_meta('gateway_restart_pending')
        # Gateway checks switched off is not evidence that the restart worked.
        if config.get('check_gateway',True) is not False:
            done=workflow.get_meta(workflow_pending) or {}
            key='health:restarted:'+clock.isoformat()
            message='🔄 Hermes 更新後，機器人已自動重啟到新版（試了 '+str(done.get('attempts',1))+' 次）。'
            alerted=workflow.get_meta('health_alerted',[]) or []
            if compat:
                from compat import describe
                found=describe(compat,limit=99)
                if 'compat' in alerted:message+='\n⚠️ 但學業外掛有 '+str(len(found))+' 項跟新版對不上（前一則已說明），還沒修好。'
                else:
                    message+='\n⚠️ 但學業外掛用到的功能有 '+str(len(found))+' 項跟新版對不上，相關功能會出錯：\n'+'\n'.join(describe(compat))
                    workflow.set_meta('health_since:compat',workflow.get_meta('health_since:compat') or clock.isoformat())
            elif compat_record.get('checked'):message+='\n外掛用到的 '+str(compat_record['checked'])+' 項 Hermes 功能也檢查過，都還在。'
            # Delivery stores the signature as what the owner has been told. Keep every other alert he already
            # got (review 12/17: an empty signature made unfixed TronClass/Gmail alerts repeat and fixed ones never
            # say "已恢復"); 'gateway' is answered by this notice; with 'compat' in it the regular alert does not
            # repeat the list, and "已恢復" still follows once it is fixed.
            told=(set(alerted)-{'gateway'})|({'compat'} if compat else set())
            payload=dict(type='health',title='學業工作流狀態',artifacts=[],signature=sorted(told),message=message)
            with workflow.connection() as db:
                db.execute('INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?)',(key,'','',encoded(payload),'pending',clock.isoformat(),None))
            # The automatic restart worked: said once, in one line; other checks run on the next tick.
            return {'state':'prepared','key':key,'problems':[]}
    problems=health_problems(workflow,recovery=recovery,preparation=config.get('preparation_enabled',True) is not False,gateways=gateways,compat=compat)
    since=workflow.meta_items('health_since:')
    for key in since:
        if key.split(':',1)[1] not in problems:workflow.delete_meta(key)
    persistent=[]
    for name in sorted(problems):
        first=since.get('health_since:'+name)
        if not first:workflow.set_meta('health_since:'+name,clock.isoformat());first=clock.isoformat()
        if clock-datetime.fromisoformat(first)>=(timedelta(minutes=FAST_ALERT[name]) if name in FAST_ALERT else threshold):persistent.append(name)
    alerted=workflow.get_meta('health_alerted',[]) or []
    if persistent==alerted:return {'state':'unchanged','problems':persistent}
    if not persistent and set(alerted)&set(problems):return {'state':'unchanged','problems':persistent}
    if not active_window(config,clock):return {'state':'waiting_daily_window','problems':persistent}
    if any(x['payload'].get('type')=='health' and x['state']=='pending' for x in workflow.publications()):return {'state':'awaiting_delivery'}
    attempt=workflow.get_meta('health_attempt') or {}
    if attempt.get('signature')==persistent and clock-datetime.fromisoformat(attempt['at'])<timedelta(hours=6):return {'state':'recently_attempted'}
    lines=['🩺 學業工作流狀態']
    # With automatic restart switched off nothing was tried, so do not claim three tries.
    manual=config.get('auto_restart_gateway',True) is False
    for name in persistent:
        if name=='compat':
            from compat import describe
            found=describe(problems['compat'],limit=99)
            lines.append('⚠️ Hermes 自動更新後，學業外掛用到的功能有 '+str(len(found))+' 項不見或改了，相關功能會出錯：')
            lines.extend(describe(problems['compat']))
            lines.append('需要修外掛；細節執行 academic.py doctor 可看。')
        else:lines.append('• '+(GATEWAY_MANUAL_HINT if name=='gateway' and manual else HINTS[name]))
    resolved=[x for x in alerted if x not in persistent]
    if resolved:lines.append('已恢復：'+'、'.join({'tronclass':'TronClass','gmail':'Gmail','interpretation':'解析服務','verification':'驗證服務','worker':'背景準備','gateway':'機器人版本','compat':'Hermes 相容性'}.get(x,x) for x in resolved)+'。')
    if not persistent:lines.append('目前所有來源與服務恢復正常。')
    key='health:'+digest(persistent)+':'+clock.isoformat()
    payload=dict(type='health',title='學業工作流狀態',message='\n'.join(lines),artifacts=[],signature=persistent)
    with workflow.connection() as db:
        db.execute('INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?)',(key,'','',encoded(payload),'pending',clock.isoformat(),None))
        db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('health_attempt',encoded(dict(signature=persistent,at=clock.isoformat()))))
    return {'state':'prepared','key':key,'problems':persistent}


def scheduler_outcome(workflow,config,*,ok,error_type=None,now=None,transport=None):
    """Tell the owner directly when the scheduler itself keeps crashing; the outbox may be the broken part."""
    clock=datetime.fromisoformat(iso(now))
    if ok:
        failures=workflow.get_meta('scheduler_failure_count',0)
        workflow.set_meta('scheduler_failure_count',0)
        alerted=workflow.get_meta('scheduler_alerted_at')
        if not alerted or not config.get('delivery_enabled'):return {'state':'ok'}
        try:
            (transport or TelegramTransport(config)).send_text('✅ 學業排程已恢復正常執行。')
            workflow.delete_meta('scheduler_alerted_at')
            return {'state':'recovery_sent','failures':failures}
        except Exception as exc:return {'state':'recovery_unsent','error_type':type(exc).__name__}
    failures=(workflow.get_meta('scheduler_failure_count',0) or 0)+1
    workflow.set_meta('scheduler_failure_count',failures)
    if not config.get('delivery_enabled') or failures<int(config.get('scheduler_alert_after_failures',3)):return {'state':'counted','failures':failures}
    alerted=workflow.get_meta('scheduler_alerted_at')
    if alerted and clock-datetime.fromisoformat(alerted)<timedelta(hours=12):return {'state':'already_alerted','failures':failures}
    try:
        (transport or TelegramTransport(config)).send_text('⚠️ 學業排程已連續 '+str(failures)+' 次失敗（'+str(error_type or 'Error')+'）。\n請在電腦上執行 academic.py doctor 檢查設定；問題排除前不會有新的學業整理。')
        workflow.set_meta('scheduler_alerted_at',clock.isoformat())
        return {'state':'alert_sent','failures':failures}
    except Exception as exc:return {'state':'alert_unsent','failures':failures,'error_type':type(exc).__name__}
