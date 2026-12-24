"""One commander-only publisher with separate text/document provider receipts."""
from datetime import datetime,timedelta
from pathlib import Path
import hashlib
import json
import socket
import urllib.request
import urllib.error
from uuid import uuid4
import focus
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

    def send_text(self,text,buttons=None):
        _,chat=self.credentials()
        body={'chat_id':chat,'text':text[:4000],'disable_web_page_preview':True}
        if buttons:body['reply_markup']=buttons
        result=self.request('sendMessage',json.dumps(body,ensure_ascii=False).encode('utf-8'))
        return {'message_id':str(result['message_id'])}

    def edit_buttons(self,message_id,buttons):
        _,chat=self.credentials()
        self.request('editMessageReplyMarkup',json.dumps({'chat_id':chat,'message_id':int(message_id),'reply_markup':buttons},ensure_ascii=False).encode('utf-8'))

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

    def send_photo(self,path,caption='',buttons=None):
        _,chat=self.credentials();boundary='Academic'+uuid4().hex
        chunks=[]
        fields=[('chat_id',chat)]+([('caption',caption[:1000])] if caption else [])+([('reply_markup',json.dumps(buttons,ensure_ascii=False))] if buttons else [])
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


def near(item,clock):
    """Today or tomorrow and not past. Dates read from an announcement count: 12/18 and 12/21 two final
    exams were left out here only because their date was marked 待核對, and nothing reminded the owner."""
    return bool(item.get('due_at')) and not item.get('deadline_conflicts') and _to_clock_tz(item['due_at'],clock)>clock \
        and focus.due_day(item)<=clock.date()+timedelta(days=1)


def soon_label(soon,clock):
    return '今天、明天' if all(near(x,clock) or x.get('due_at') and _to_clock_tz(x['due_at'],clock)<=clock for x in soon) else '提醒'


def item_lines(item,clock):
    where=focus.place_text(item)
    return ['• '+item_label(item),'  '+due_line(item,clock)]+(['  📍 '+where] if where else [])


def due_line(item,clock):
    if not item.get('due_at'):return '日期未確認'
    due=_to_clock_tz(item['due_at'],clock)
    shown_due,day=_format_due_display(due,clock)
    if item.get('all_day'):day=focus.when_text(item,clock)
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
    soon=[x for x in active if near(x,clock) or x['key'] in urgent_keys]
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
        lines.append('⏰ '+soon_label(soon,clock))
        for item in soon:lines+=item_lines(item,clock)
    if upcoming:
        lines.append('📅 接下來')
        for item in upcoming:lines+=item_lines(item,clock)
    if not soon and not upcoming:lines.append('• 目前沒有有日期的待辦')
    if left:lines.append('＋另有 '+str(left)+' 項（較晚或沒日期）')
    return lines


def _card_due_parts(item,clock,*,is_late=False):
    return dict(_due_parts(item,clock,is_late=is_late),place=focus.place_text(item))


def _due_parts(item,clock,*,is_late=False):
    import brief
    course=brief.short_course(item.get('course')) if item.get('course') else KIND.get(item.get('kind'),'')
    title=brief.short_title(item.get('title',''),item.get('course') or '')
    conflict=bool(item.get('deadline_conflicts'))
    tentative=item.get('confidence')=='needs_check'
    if not item.get('due_at'):
        return dict(course=course,title=title,due_text='日期未確認',countdown='待確認',tentative=not conflict,conflict=conflict,kind='urgent')
    due=_to_clock_tz(item['due_at'],clock)
    shown_due,due_text=_format_due_display(due,clock)
    if item.get('all_day'):due_text=focus.when_text(item,clock)
    hours=(shown_due-clock).total_seconds()/3600
    if conflict:
        return dict(course=course,title=title,due_text=due_text,countdown='',tentative=False,conflict=True,kind='upcoming')
    if tentative:
        return dict(course=course,title=title,due_text=due_text,countdown='',tentative=True,conflict=False,kind='urgent' if near(item,clock) else 'upcoming')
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
        sections.append(dict(kind='urgent',label=soon_label(soon,clock),items=[_card_due_parts(x,clock) for x in soon]))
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


def due_inline(item,clock):
    """due_line for use inside brackets: 「明天 09:10，日期待核對」."""
    return due_line(item,clock).replace('（日期待核對）','，日期待核對')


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
            where=focus.place_text(first)
            parts.append('最近：'+item_label(first)+'（'+due_inline(first,clock)+'）'+('\n📍 '+where if where else ''))
    elif late:
        first=late[0]
        if first.get('deadline_conflicts'):
            parts.append('最近：'+item_label(first)+'（'+due_line(first,clock)+'）')
        else:
            _,due_text=_format_due_display(_to_clock_tz(first['due_at'],clock),clock)
            parts.append('已過期：'+item_label(first)+'（'+due_text+' 截止）')
    elif upcoming:
        parts.append('最近：'+item_label(upcoming[0])+'（'+due_inline(upcoming[0],clock)+'）'+('\n📍 '+focus.place_text(upcoming[0]) if focus.place_text(upcoming[0]) else ''))
    else:
        parts.append('目前沒有有日期的待辦')
    lines=['｜'.join(parts)]
    extra=[]
    if len(soon)>1 and soon_label(soon,clock)=='今天、明天':extra.append('今天、明天共 '+str(len(soon))+' 項')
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
    return (not item.get('due_at'),item.get('class_start') or item.get('due_at') or '')


def timetable(config,now=None):
    """Weekly classes from the school calendar file; [] when there is none."""
    import brief
    try:return brief.calendar(config,'課表',now=now).get('courses') or []
    except Exception:return []


def attach_buttons(workflow,payload,rows,clock):
    """Add 做完了／不用管／晚點提醒, only once the running gateway has said it can answer a tap."""
    if not workflow.get_meta('buttons_ready'):return
    import buttons
    card=buttons.store(workflow,rows,item_label,now=clock.isoformat())
    if card:payload['buttons']=buttons.keyboard(card,workflow.get_meta('keyboard:'+card))


NIGHT=23 # from this hour until wake_hour only what cannot wait for the morning is sent


def prepare_digest(workflow,config,*,native=None,now=None,force=False):
    clock=datetime.fromisoformat(iso(now))
    hour=int(config.get('daily_hour',8))
    agenda=workflow.agenda(now=now)
    current={x['key']:x for x in agenda}
    slots=timetable(config,clock.isoformat())
    rows=focus.tidy(agenda,slots=slots,now=clock)
    day=clock.date().isoformat()
    # The daily card names everything due tomorrow, so it counts as the day-before reminder for all of it;
    # after it went out only something new or moved triggers another one.
    horizon=(clock+timedelta(days=2)).replace(hour=0,minute=0,second=0,microsecond=0) if not workflow.get_meta('digest_slot:'+day) else clock+timedelta(hours=24)
    wake=min(int(config.get('wake_hour',7)),hour)
    risk=[];risk_items={};later=set();told=lambda k:bool(workflow.get_meta('alert:'+k))
    quiet=clock.hour<wake or clock.hour>=NIGHT
    up=(clock+timedelta(days=int(clock.hour>=NIGHT))).replace(hour=wake,minute=0,second=0,microsecond=0)
    ready=clock.hour>=hour and not quiet
    def add(item,*what):
        risk.append(digest(list(what)));risk_items[risk[-1]]=item['key'];return risk[-1]
    for item in rows:
        if item['human_complete'] or item['human_state'] in {'past_exam','closed'}:continue
        until=item.get('snooze_until')
        if until and datetime.fromisoformat(until)>clock:continue
        if until:
            key=add(item,item['id'],'later',until);later.add(key)
            if not told(key) and not quiet:ready=True
        if item['human_state']=='overdue' or not item.get('due_at'):continue
        start=focus.starts(item);hours=(start-clock).total_seconds()/3600
        band=6 if 0<hours<=6 else 24 if hours>0 and start<=horizon else None
        # Keyed on the deadline, not the revision: a refreshed TronClass record re-sent the same exam
        # reminder at 09:44 and 12:04. A moved deadline is still a new reminder.
        if not band:continue
        key=add(item,item['id'],item['due_at'],band)
        if told(key):continue
        # Reminders wait for the morning (an exam at 09:10 used to ring at 03:10), unless the owner has never
        # heard of something due before or right after he gets up, or it is the last hour of the day it is due.
        unheard=not told(digest([item['id'],item['due_at'],24]))
        if not quiet:ready=ready or band==6
        elif clock.hour>=NIGHT:ready=ready or band==6 or unheard and start<up+timedelta(hours=5)
        else:ready=ready or unheard and start<up+timedelta(hours=1)
    fresh_risk=[x for x in risk if not told(x)]
    urgent=bool(fresh_risk) and ready
    # A reminder about the afternoon exam must not ring in the middle of the morning one.
    if urgent and any(x['exam'] and x.get('due_at') and timedelta(0)<=clock-focus.starts(x)<timedelta(minutes=110) for x in rows):
        if workflow.get_meta('digest_slot:'+day):return {'state':'waiting_exam_over'}
    if not force and (clock.hour<hour or clock.hour>=NIGHT and not workflow.get_meta('digest_slot:'+day)) and not urgent:return {'state':'waiting_daily_window'}
    backoff=workflow.get_meta('digest_backoff') or {}
    if not force and backoff.get('until') and datetime.fromisoformat(backoff['until'])>clock:
        return {'state':'delivery_backoff','until':backoff['until']}
    pending=next((x for x in workflow.publications() if x['payload'].get('type')=='digest' and x['state']=='pending'),None)
    if pending:return {'state':'awaiting_delivery','key':pending['key']}
    known_packages=[x for x in workflow.publications() if x['payload'].get('type','package')=='package' and current.get(x['item_key'],{}).get('revision')==x['revision']]
    packages=[x for x in known_packages if x['state']=='pending']
    slot=day
    followup=False
    existing=workflow.get_meta('digest_slot:'+slot)
    if existing and urgent:slot='urgent:'+digest(fresh_risk)
    elif existing and packages and active_window(config,clock) and workflow.get_meta('followups:'+day,0)<int(config.get('max_followups_per_day',2)):
        # Materials verified after the daily digest go out the same day instead of waiting a night.
        slot='materials:'+digest(sorted(x['key'] for x in packages));followup=True
    elif existing:return {'state':'slot_already_prepared','key':existing}
    elif not urgent and not packages and not force and workflow.get_meta('digest_slot:evening:'+day):
        # The computer was off all day: the evening message is enough, today's card would only repeat it.
        return {'state':'evening_already_sent'}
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
    overview=export_agenda(workflow,now=now,native=native,preparation=preparation,slots=slots)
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
    active=focus.visible(rows,clock)
    active.sort(key=digest_order)
    shown=int(config.get('digest_items',5))
    urgent_keys={risk_items[x] for x in fresh_risk if slot.startswith('urgent:') or x in later}
    header='📚 新材料' if followup else '📚 今日學業' if not slot.startswith('urgent:') else '⏰ 你要我提醒的' if {risk_items[x] for x in fresh_risk}<={risk_items[x] for x in later} else '⚠️ 期限提醒'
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
    late,soon,upcoming,_=digest_sections(active,clock,shown=shown,urgent_keys=urgent_keys)
    attach_buttons(workflow,payload,soon if slot.startswith('urgent:') and soon else soon+late+upcoming,clock)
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


def prepare_evening(workflow,config,*,now=None):
    """One message the evening before a day with an exam, a class, a deadline or an unexpected day off."""
    import brief,evening
    clock=datetime.fromisoformat(iso(now))
    if config.get('evening_brief',True) is False:return {'state':'off'}
    if clock.hour<int(config.get('evening_hour',21)):return {'state':'waiting_evening'}
    backoff=workflow.get_meta('digest_backoff') or {}
    if backoff.get('until') and datetime.fromisoformat(backoff['until'])>clock:return {'state':'delivery_backoff','until':backoff['until']}
    slot='evening:'+clock.date().isoformat()
    existing=workflow.get_meta('digest_slot:'+slot)
    if existing:return {'state':'slot_already_prepared','key':existing}
    if any(x['payload'].get('type')=='digest' and x['state']=='pending' for x in workflow.publications()):return {'state':'awaiting_delivery'}
    calendar=brief.calendar(config,'',now=clock.isoformat())
    agenda=workflow.agenda(now=now)
    rows=focus.tidy(agenda,slots=calendar.get('courses'),now=clock)
    plan=evening.plan(rows,calendar,clock)
    if not evening.worth_sending(plan):return {'state':'nothing_tomorrow'}
    # A computer that wakes up late still reports an exam, but not an ordinary day in the middle of the night.
    if clock.hour>=NIGHT and not plan['exams']:return {'state':'too_late'}
    asked=plan['exams']+plan['due']
    payload=dict(type='digest',evening=True,title='明天的安排',message='\n'.join(evening.message(plan,item_label,brief.short_course)),artifacts=[],
        fingerprint=digest([slot,[(x['id'],x['due_at']) for x in asked],[c['name']+c['note'] for c in plan['classes']],plan['off']]),package_keys=[],
        source_versions={x['key']:x['revision'] for x in agenda},slot=slot,alert_keys=[digest([x['id'],x['due_at'],24]) for x in asked])
    if config.get('digest_image',True) is not False and (asked or plan['classes']):
        try:
            import card_render
            spec=evening.card(plan,clock,lambda x:_card_due_parts(x,clock),brief.short_course)
            path=card_render.render_card_png(config,spec,workflow.root/'deliveries'/clock.date().isoformat()/payload['fingerprint'][:16]/'明天.png',timeout=30)
            if path:
                payload['photo']=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                payload['caption']=evening.caption(plan,item_label,brief.short_course)
        except Exception as exc:
            import logging;logging.getLogger(__name__).warning('evening card render failed: %s',exc)
    attach_buttons(workflow,payload,asked,clock)
    key='digest:'+slot+':'+payload['fingerprint']
    earlier=sum(1 for x in workflow.publications() if x['key']==key or x['key'].startswith(key+':retry'))
    if earlier:key+=':retry'+str(earlier)
    with workflow.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?)',(key,'',payload['fingerprint'],encoded(payload),'pending',clock.isoformat(),None))
        db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('digest_slot:'+slot,encoded(key)))
    return {'state':'prepared','key':key}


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
    if compat is None:compat,_=hermes_compat(workflow,config,now=clock.isoformat())
    threshold=timedelta(minutes=int(config.get('health_alert_after_minutes',120)))
    if gateways is None:
        from native import stale_gateways
        gateways=stale_gateways() if config.get('hermes_root') and config.get('check_gateway',True) else []
    if gateways and restart_stale_gateway(workflow,config,gateways,clock,restart):gateways=[]
    elif not gateways:
        # The restart worked. That is not news: it used to ring at 03:55, 04:00 and 06:45 to say nothing was
        # wrong. A restart that failed three times, or a new version that lost something, still alerts below.
        workflow.delete_meta('gateway_restart_pending')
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
        if not active_window(config,clock):return {'state':'waiting_daily_window'}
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
    # Nobody repairs the computer at 3 a.m.; if it still fails in the morning, the next run says so.
    if not active_window(config,clock):return {'state':'waiting_daily_window','failures':failures}
    try:
        (transport or TelegramTransport(config)).send_text('⚠️ 學業排程已連續 '+str(failures)+' 次失敗（'+str(error_type or 'Error')+'）。\n請在電腦上執行 academic.py doctor 檢查設定；問題排除前不會有新的學業整理。')
        workflow.set_meta('scheduler_alerted_at',clock.isoformat())
        return {'state':'alert_sent','failures':failures}
    except Exception as exc:return {'state':'alert_unsent','failures':failures,'error_type':type(exc).__name__}
