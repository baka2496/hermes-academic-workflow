"""Everything the owner has going on, built straight from the source records.

Bots answer "目前有什麼事情" by relaying this output instead of picking items from memory, so an
answer can never silently drop an item or change a date (a model with less reasoning dropped
pending items; a model with more reasoning dropped others). Output is phone-formatted: one item
per line, no tables.

    python brief.py [--config config.json] [--days 14] [--json]
"""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import argparse
import json
import re
import sys

WEEKDAY='一二三四五六日'
TAIPEI=timezone(timedelta(hours=8))
DONE_TRIP={'已完成','已取消','已結束','已放棄'}


def due_label(item,due,clock):
    """An exam always says what time: "12/28（一）" alone hid that it starts at 09:10."""
    import focus
    return focus.when_text(item,clock) if item.get('all_day') or item.get('exam') else when(due,clock)


def when(due,clock):
    # TronClass writes "end of 12/01" as 12/02 00:00. The daily digest says 12/01 24:00; this list
    # said 12/02, so the same homework showed two different days (11/25).
    if due.strftime('%H:%M')=='00:00':
        end=due-timedelta(minutes=1)
        if end.date()==clock.date():return '今天24:00'
        if end.date()==(clock+timedelta(days=1)).date():return '明天24:00'
        return end.strftime('%m/%d')+'（'+WEEKDAY[end.weekday()]+'）24:00'
    day=due.strftime('%m/%d')
    if due.date()==clock.date():return '今天'+due.strftime('%H:%M')
    if due.date()==(clock+timedelta(days=1)).date():return '明天'+due.strftime('%H:%M')
    return day+'（'+WEEKDAY[due.weekday()]+'）'


def clean(text):
    return re.sub(r'\s+',' ',re.sub(r'[【】\[\]「」"“”]','',text or '')).strip()


# 11/25 the owner, twice: titles cut to 12 characters with "…" ("國際關係與亞太現勢 國關…" for two
# different items) hid what each item was; shown in full they were too long ("名稱太長了"). So names
# drop only what repeats something already shown, and are never cut mid-word.
def short_course(name):
    """國際關係與亞太現勢 -> 國際關係, 半導體物理導論 -> 半導體物理, 量子物理(一) -> 量子物理."""
    name=re.sub(r'[（(][^）)]*[）)]?$','',name or '').strip()
    core=re.split(r'[與及和]',name)[0]
    return re.sub(r'(導論|概論|入門)$','',core) or core or name


def short_title(title,course=''):
    """國關課12/4日收繳期中報告紙本 須知 -> 收繳期中報告紙本: the course and its nickname are shown
    already, the date sits on the date line, and 須知／日期修正／公告 say nothing about the task."""
    text=clean(title)
    full=re.sub(r'[（(][^）)]*[）)]?$','',course or '').strip()
    for name in sorted({full,short_course(course)} if course else set(),key=len,reverse=True):
        if name:text=text.replace(name,' ')
    # A nickname like 國關課: every character comes from the course name ("上課" does not).
    text=re.sub(r'([^\s\d]{1,3})課',lambda m:' ' if full and all(c in full for c in m.group(1)) else m.group(0),text)
    text=re.sub(r'(\d{2,4}\.)?\d{1,2}[./]\d{1,2}日?\s*([（(][一二三四五六日][）)])?',' ',text)
    text=re.sub(r'^[\s，,、:：]*(關於|歡迎參加)?[\s，,、:：]*','',text)
    while True:
        cut=re.sub(r'[\s!！.。…]*(日期修正|須知|公告|通知|說明)?[\s!！.。…]*$','',text)
        # "上課須知" alone would become "上課", which says nothing.
        if cut==text or len(cut.strip())<3:break
        text=cut
    text=re.sub(r'[\s!！.。…]+$','',re.sub(r'\s+',' ',text)).strip()
    return text or clean(title)


def width(text):
    # Chinese and full-width characters take a whole cell on the phone; digits and latin about half.
    return sum(1 if ord(c)>=0x2E80 else 0.55 for c in text)


PHONE_LINE=21 # characters per line in the owner's iPhone Telegram


def academic(workflow,clock,days,slots=None):
    import focus
    shown,later,undated=[],0,[]
    tomorrow=clock.date()+timedelta(days=1)
    for item in focus.tidy(workflow.agenda(now=clock.isoformat()),slots=slots,now=clock):
        if item.get('human_state')!='open':
            if item.get('moot'):undated.append(undated_row(item))
            # Late homework was collected here but never shown, while the daily digest did list it. Same rule now:
            # a confirmed date, at most a week ago.
            if item.get('human_state')!='overdue' or not item.get('due_at') or not focus.visible([item],clock):continue
        if not item.get('due_at'):undated.append(undated_row(item));continue
        due=datetime.fromisoformat(item['due_at'])
        if due-clock>timedelta(days=days):later+=1;continue
        course=short_course(item.get('course'))
        title=short_title(item.get('title',''),item.get('course') or '')
        conflict=bool(item.get('deadline_conflicts'))
        tentative=item.get('confidence')=='needs_check' or conflict
        shown_due=due-timedelta(minutes=1) if due.strftime('%H:%M')=='00:00' else due
        hours=(shown_due-clock).total_seconds()/3600
        # Never guess a countdown or overdue status when the date is unverified or conflicting.
        is_overdue=bool(not tentative and hours<=0)
        near=not conflict and hours>0 and focus.due_day(item)<=tomorrow
        shown_when=due_label(item,due,clock)
        cd='' if tentative else ('已過期' if is_overdue else ('還有 '+str(max(1,int(hours)))+' 小時') if hours<24 else ('還有 '+str(int(hours//24))+' 天'))
        # Same rule as the overview table: a date read out of an announcement still needs checking.
        shown.append(dict(due=due,course=course,title=title,name=(course+' ' if course else '')+title,
            when=shown_when,countdown=cd,overdue=is_overdue,urgent=bool(near),
            tentative=tentative,conflict=conflict,place=focus.place_text(item)))
    return sorted(shown,key=lambda x:x['due']),later,undated


def undated_row(item):
    """A task whose notice gives no date. Without a rating yet (or for real homework) it counts as something to do."""
    course=short_course(item.get('course'));title=item.get('label') or short_title(item.get('title',''),item.get('course') or '')
    real=item.get('kind') in {'homework','exam'}
    return dict(course=course,title=title,importance='must' if real else item.get('importance') or 'should',over=bool(item.get('moot')),
        why=item.get('why_over') or item.get('rating_reason') or '')


def dates_in(text):
    return set(re.findall(r'20\d\d-\d\d-\d\d',text or ''))


def trips(path,clock):
    try:records=json.loads(Path(path).read_text(encoding='utf-8')).get('opportunities',[])
    except (OSError,ValueError):return None
    result=[]
    for record in records:
        decision=record.get('user_decision')
        decision=decision.get('status') if isinstance(decision,dict) else decision
        if decision!='pending' and record.get('status')!='已選定':continue
        if record.get('status') in DONE_TRIP:continue
        start,end=record.get('outbound_date'),record.get('return_date')
        if end and end<clock.date().isoformat():continue
        span=(start[5:].replace('-','/')+('–'+end[5:].replace('-','/') if end and end!=start else '')) if start else '日期未定'
        problems=[]
        # A calendar hold or venue that does not match the trip's own dates means the record contradicts
        # itself (e.g. an overnight trip with a one-day hold): say so instead of picking one version.
        hold=(record.get('calendar_hold_check') or {}).get('details','')
        if start and dates_in(hold) and not dates_in(hold)&{start,end}:problems.append('日期')
        elif start and end and dates_in(hold) and start!=end and dates_in(hold)=={end}:problems.append('天數')
        venue=(record.get('venue_research') or {}).get('venue','')
        place=re.match(r'([^\s（(]{2})',venue)
        if place and place.group(1) not in (record.get('destination','')+record.get('title','')):problems.append('地點')
        status=record.get('status','')
        label={'不符合':'不符合條件，待你決定'}.get(status,status)
        title=re.sub(r'（.*?）|規劃|\(.*?\)','',record.get('title','')).strip()
        result.append(dict(id=record.get('id'),name=clean(title),when=span,status=label,problems=problems))
    return result


def brief_card_spec(items,later,undated,clock,*,days=14,trips_list=None,trips_enabled=False):
    overdue=[x for x in items if x.get('overdue')]
    urgent=[x for x in items if x.get('urgent') and not x.get('overdue')]
    upcoming=[x for x in items if not x.get('urgent') and not x.get('overdue')]
    def _row(x,sec_kind):
        due=x.get('due')
        hours=((due-timedelta(minutes=1) if due and due.strftime('%H:%M')=='00:00' else due)-clock).total_seconds()/3600 if due else 999
        kind='overdue' if sec_kind=='overdue' else ('urgent' if sec_kind=='urgent' else ('upcoming' if hours<=days*24 else 'later'))
        return dict(course=x.get('course',''),title=x.get('title') or x.get('name',''),
            due_text=x.get('when',''),countdown=x.get('countdown',''),place=x.get('place',''),
            tentative=bool(x.get('tentative')),conflict=bool(x.get('conflict')),kind=kind)
    named=sorted((x for x in undated if not x['over'] and x['importance']!='optional'),key=lambda x:x['importance']!='must')
    optional=sum(1 for x in undated if not x['over'] and x['importance']=='optional')
    sections=[]
    if overdue:
        sections.append(dict(kind='overdue',label='已過期・還沒完成',items=[_row(x,'overdue') for x in overdue]))
    if urgent:
        sections.append(dict(kind='urgent',label='今天、明天',items=[_row(x,'urgent') for x in urgent]))
    if upcoming:
        sections.append(dict(kind='upcoming',label='接下來',items=[_row(x,'upcoming') for x in upcoming]))
    # 12/25 the owner on "9 項沒日期": "到底是什麼". Names instead of a number; only what is optional is counted.
    if named:
        sections.append(dict(kind='later',icon='📝',label='沒寫期限',items=[dict(course=x['course'],title=x['title'],
            due_text='重要' if x['importance']=='must' else '',countdown='',tentative=False,conflict=False,kind='later') for x in named]))
    if trips_enabled:
        if trips_list is None:
            sections.append(dict(kind='later',icon='🧳',label='旅遊',items=[dict(course='旅遊',title='旅遊紀錄讀不到（未確認）',due_text='',countdown='',tentative=True,conflict=False,kind='later')]))
        elif trips_list:
            t_rows=[]
            for t in trips_list:
                probs=t.get('problems') or []
                due_t=t.get('when','')+('｜'+t.get('status','') if t.get('status') else '')+('｜⚠️紀錄矛盾：'+'、'.join(probs) if probs else '')
                t_rows.append(dict(course='旅遊',title=t.get('name',''),due_text=due_t,countdown='',
                    tentative=False,conflict=bool(probs),conflict_label='紀錄矛盾',kind='upcoming'))
            sections.append(dict(kind='upcoming',icon='🧳',label='旅遊',items=t_rows))
    notes=[]
    extra=[]
    if later:extra.append(str(later)+' 項較晚')
    if optional:extra.append(str(optional)+' 項有興趣再看')
    if extra:notes.append('＋另有 '+'、'.join(extra))
    if any(x.get('conflict') for x in items) or (trips_enabled and trips_list and any(t.get('problems') for t in trips_list)):
        notes.append('⚠️ 日期或紀錄矛盾：請核對原始資料')
    if trips_enabled and trips_list==[]:notes.append('🧳 沒有進行中的旅遊')
    subtitle='共 '+str(len(items))+' 項待辦' if items else '目前 '+str(days)+' 天內沒有截止項目'
    return dict(
        title='📚 學業待辦（'+str(days)+' 天內）',
        subtitle=subtitle,
        date_label=clock.strftime('%m/%d')+' 週'+WEEKDAY[clock.weekday()]+' '+clock.strftime('%H:%M'),
        tone='overdue' if overdue else 'urgent' if urgent else 'default',
        sections=sections,
        empty_text=str(days)+' 天內沒有有日期的待辦',
        notes=notes,
        footer_hint='想看單門課公告或作業，直接問「<課名>有什麼事」',
    )


def build(config,workflow,*,now=None,days=14,render_image=False,run=None):
    clock=datetime.fromisoformat(now) if now else datetime.now().astimezone()
    items,later,undated=academic(workflow,clock,days,slots=calendar(config,'課表',now=clock.isoformat()).get('courses'))
    include_trips=bool(config.get('include_trips'))
    found=None
    if include_trips:
        trip_path=config.get('trip_opportunities') or str(Path(config.get('hermes_root',''))/'shared/travel-workflow/opportunities.json')
        found=trips(trip_path,clock)
    import card_render
    spec=brief_card_spec(items,later,undated,clock,days=days,trips_list=found,trips_enabled=include_trips)
    files=[]
    reply=''
    if render_image and config.get('brief_image') and (items or later or undated or include_trips):
        try:
            from uuid import uuid4
            folder=Path(config.get('state_dir') or workflow.root)/'cards'
            target=folder/('brief_'+clock.strftime('%Y%m%d%H%M%S')+'_'+uuid4().hex[:4]+'.png')
            saved=card_render.render_card_png(config,spec,target,run=run,timeout=15)
            if saved:
                files=[str(saved)]
                reply='回覆時先用一句簡短結論點出最近待辦，再單獨一行寫 MEDIA:檔案路徑 傳送深色待辦卡片；若沒有圖片再照貼 text 全文。'
        except Exception as exc:
            import logging;logging.getLogger(__name__).warning('brief card render failed: %s',exc)
    # The answer is one line with the counts, then the list. 12/25 the owner on a title and closing notes that
    # repeated that line: "這個好像沒有必要".
    late=sum(1 for x in items if x['overdue'])
    optional=[x for x in undated if not x['over'] and x['importance']=='optional']
    # Worded to fit one line on the phone, or broken where it reads well: a single character used to wrap.
    more='、'.join((['較晚 '+str(later)+' 項'] if later else [])+(['有興趣再看 '+str(len(optional))+' 項'] if optional else []))
    lead=(str(days)+' 天內 '+str(len(items)-late)+' 項'+('、過期 '+str(late)+' 項' if late else '') if items else str(days)+' 天內沒有截止項目')
    if more:lead+=('，' if width(lead+'，'+more)<=PHONE_LINE else '\n')+more
    out=dict(text=card_render.build_card_text(dict(spec,title='',lead=lead,empty_text='',footer_hint='',notes=[n for n in spec['notes'] if not n.startswith('＋另有')])),academic=[{k:v for k,v in x.items() if k!='due'} for x in items],
        academic_later=later,trips=found,
        # Not in the text; for "那 1 項是什麼" and "哪些你當成過了".
        optional=[{k:x[k] for k in ('course','title','why')} for x in optional],
        treated_as_over=[{k:x[k] for k in ('course','title','why')} for x in undated if x['over']][-12:],
        trips_enabled=include_trips,generated_at=clock.isoformat(timespec='minutes'))
    if files:
        out['files']=files
        out['reply']=reply
    return out


# 12/18: "我的序號是幾號" took three messages because the bot asked for the owner's name, although the roster
# was already indexed and TronClass itself says who is logged in.
# Questions about the course itself ("成績比例") must not print the owner's name and number.
PERSONAL=re.compile(r'序號|座號|座位|坐哪|坐在哪|名單|點名|分組|組別|哪一?組|第幾組|學號|本人|幾分|出席|缺席|缺課'
    r'|(?:成績|分數)(?!的?(?:比例|比重|佔比|占比|百分比|計算|怎麼|如何|標準|評))')


def owner(workflow):
    """{'name','student_no'} of the logged-in student, stored by the TronClass collector; {} when unknown."""
    found=workflow.get_meta('owner_identity') or {}
    return {k:str(found[k]).strip() for k in ('name','student_no') if str(found.get(k) or '').strip()}


def owner_rows(workflow,title,*,limit=6):
    """The owner's own line in every indexed roster, seating plan or score sheet of one course."""
    me=owner(workflow)
    if not me or not hasattr(workflow,'course_attachment_texts'):return []
    found=[]
    for rec in workflow.course_attachment_texts(title):
        rows=(rec.get('content') or '').splitlines()
        # The student number is unique; a name alone may be a classmate's with the same name.
        hit=[i for i,x in enumerate(rows) if me.get('student_no') and me['student_no'] in x]
        by_number=bool(hit)
        if not hit:hit=[i for i,x in enumerate(rows) if me.get('name') and me['name'] in x]
        if not hit:continue
        about=(rec.get('filename') or '')+' '+' '.join(rows[:12])
        # "27   <number>" is a serial only in an attendance or score list; elsewhere it may be a group or seat row.
        listed=by_number and re.search(r'點名|計分|名單|序號|座號',about) and not re.search(r'分組|組別|組員|座位',about)
        seen=set()
        for i in hit:
            row=re.sub(r'\s+',' ',rows[i]).strip()
            if row in seen or len(seen)==3 or len(found)>=limit:continue
            seen.add(row)
            serial=re.match(r'\s*(\d{1,3})\s+(?=\D*'+re.escape(me['student_no'])+')',rows[i]) if listed else None
            head=''
            if row.startswith('|'):
                for j in range(i,0,-1):
                    if re.match(r'^\s*\|[\s:|-]+\|\s*$',rows[j]):head=re.sub(r'\s+',' ',rows[j-1]).strip();break
            found.append(dict(file=rec.get('filename') or '',row=row[:240],head=head[:240],serial=serial.group(1) if serial else '',by_number=by_number))
        if len(found)>=limit:break
    return found


def owner_lines(workflow,title):
    me=owner(workflow)
    if not me:return []
    lines=['👤 本人：'+'、'.join(x for x in (me.get('name'),('學號 '+me['student_no']) if me.get('student_no') else '') if x)+'（TronClass 登入資料，不用再問本人）']
    rows=owner_rows(workflow,title)
    for r in rows:
        lines.append('• '+r['file']+('：序號 '+r['serial'] if r['serial'] else '')+('' if r['by_number'] else '（只對到姓名，請核對）'))
        if r['head']:lines.append('  欄位：'+r['head'])
        lines.append('  原文：'+r['row'])
    if not rows:lines.append('• 這門課已索引的附件裡，沒有出現本人的學號或姓名')
    return lines


def bare(name):
    return re.sub(r'[（(][^）)]*[）)]?$','',name or '').strip().lower()


def course(workflow,name,*,now=None,announcements=3,query='',slots=None):
    """One course's latest announcements and open deadlines, from the locally collected TronClass data.
    "體育課在哪裡上課" took 3.5 minutes of searching files and logs; the answer was already stored here.
    When `query` is given, searches across ALL announcements/forums/homeworks/materials (not just the latest 3)."""
    clock=datetime.fromisoformat(now) if now else datetime.now().astimezone()
    wanted=bare(re.sub(r'課$','',(name or '').strip()))
    items=workflow.inbox_items()
    raw={x.get('key'):x for x in items}
    names=sorted({x.get('course') for x in items if x.get('course')})
    matched=[n for n in names if wanted and (wanted in bare(n) or bare(n) in wanted)]
    if not matched and len(wanted)>=2:
        def _subseq(needle,haystack):
            it=iter(haystack)
            return all(ch in it for ch in needle)
        sub_matched=[n for n in names if _subseq(wanted,bare(n))]
        if len(sub_matched)==1:
            matched=sub_matched
        elif len(sub_matched)>1:
            return dict(text='「'+(name or '')+'」可能對應多門課，請問是哪一門：'+'、'.join(sub_matched),matched=[])
    if not matched:
        return dict(text='找不到「'+(name or '')+'」這門課。目前的課：'+'、'.join(names),matched=[])
    lines=[]
    checked=max((s['observed_at'] for s in workflow.sources() if s['source']=='tronclass'),default='')
    q=(query or '').strip()
    import attachment_index,focus
    primary_terms,expanded_terms=attachment_index.expand_search_terms(q)
    # Asking for grading/syllabus often lives in the opening-week announcement ("上課須知" / "期中" / "期末").
    syllabus_q=bool(q and re.search(r'成績|比例|配分|評分|大綱|規則|方式|書|課本|須知|開學',q))
    for title in matched:
        lines.append('🏫 '+title+('（資料 '+checked[11:16]+' 更新）' if checked else ''))
        if PERSONAL.search(q):lines+=owner_lines(workflow,title)
        all_posts=sorted((x for x in items if x.get('course')==title and x.get('kind')=='announcement' and not x.get('closed')),
            key=lambda x:x.get('published_at') or '',reverse=True)
        if primary_terms:
            def _score_blob(blob):
                low=blob.lower()
                p_hits=sum(1 for t in primary_terms if t in low)
                e_hits=sum(1 for t in expanded_terms if t in low)
                return (p_hits,e_hits)
            scored_posts=[]
            for p in all_posts:
                blob=(p.get('title') or '')+' '+(p.get('description') or '')+' '+' '.join(f['name'] for f in files_of(p))
                sc=_score_blob(blob)
                if sc[0]>0 or (syllabus_q and sc[1]>0):
                    scored_posts.append((sc,p))
            scored_posts.sort(key=lambda x:(-x[0][0],-x[0][1],x[1].get('published_at') or ''),reverse=False)
            direct_hits=[p for _,p in scored_posts]
            shown_hits=direct_hits[:6]
            shown_keys=set()
            if direct_hits:
                lines.append('🔎 公告搜尋「'+q+'」（共 '+str(len(all_posts))+' 篇，命中 '+str(len(direct_hits))+' 篇）')
                for post in shown_hits:
                    shown_keys.add(post.get('key'))
                    day=datetime.fromisoformat(post['published_at']) if post.get('published_at') else None
                    stamp='今天' if day and day.date()==clock.date() else day.strftime('%m/%d') if day else '日期未知'
                    body=re.sub(r'\s+',' ',post.get('description') or '').strip()
                    if len(body)>360:body=body[:360]+'…'
                    # Keep full raw title in search results so follow-up read_attachment calls can match uniquely.
                    lines.append('• '+stamp+' '+(post.get('title') or '')+('：'+body if body else ''))
                    for file in files_of(post):lines.append('  📎 '+file['name'])
                if len(direct_hits)>len(shown_hits):
                    lines.append('＋另有 '+str(len(direct_hits)-len(shown_hits))+' 篇命中未列')
            # Search ALL locally indexed attachment texts (blackboard photos, PDFs, DOCX, PPTX) across the whole semester!
            cached_atts=workflow.course_attachment_texts(title) if hasattr(workflow,'course_attachment_texts') else []
            att_hits=[]
            for rec in cached_atts:
                sc=_score_blob((rec.get('filename') or '')+' '+(rec.get('content') or ''))
                if sc[0]>0 or sc[1]>0:
                    att_hits.append((sc,rec))
            att_hits.sort(key=lambda x:(-x[0][0],-x[0][1]))
            if att_hits:
                lines.append('📎 附件全文命中（已索引 '+str(len(cached_atts))+' 份，命中 '+str(len(att_hits))+' 份）')
                for sc,rec in att_hits[:4]:
                    parent=raw.get(rec.get('item_key'),{})
                    ptitle=(parent.get('title') or '')
                    snip=attachment_index.search_snippet(rec.get('content',''),primary_terms+expanded_terms,max_chars=480)
                    label=(ptitle+' / ' if ptitle else '')+rec.get('filename','')+('（可能相關）' if sc[0]==0 else '')
                    lines.append('• '+label+'：'+snip)
                if len(att_hits)>4:
                    lines.append('＋另有 '+str(len(att_hits)-4)+' 份附件命中未列')
            has_primary_att=any(sc[0]>0 for sc,_ in att_hits)
            if not direct_hits and not has_primary_att:
                lines.append('🔎 公告搜尋「'+q+'」：共 '+str(len(all_posts))+' 篇公告無直接字面命中，改列最新公告')
                for n,post in enumerate(all_posts[:announcements]):
                    shown_keys.add(post.get('key'))
                    day=datetime.fromisoformat(post['published_at']) if post.get('published_at') else None
                    stamp='今天' if day and day.date()==clock.date() else day.strftime('%m/%d') if day else '日期未知'
                    body=re.sub(r'\s+',' ',post.get('description') or '').strip() if n==0 else ''
                    lines.append('• '+stamp+' '+short_title(post.get('title'),title)+('：'+body if body else ''))
                    for file in files_of(post):lines.append('  📎 '+file['name'])
            # Count any unindexed or scanned-empty attachments in this course.
            all_course_fids={str(f['id']) for x in items if x.get('course')==title and not x.get('closed') for f in files_of(x) if attachment_index.classify_ext(f.get('name'))!='unsupported'}
            indexed_map=workflow.attachment_index_map() if hasattr(workflow,'attachment_index_map') else {}
            unindexed=sum(1 for fid in all_course_fids if fid not in indexed_map or indexed_map[fid].get('status')=='failed')
            scanned=sum(1 for fid in all_course_fids if indexed_map.get(fid,{}).get('status')=='empty')
            if unindexed:
                lines.append('ℹ️ 本課尚有 '+str(unindexed)+' 個附件待背景索引（需要即時讀取請用 action=read_attachment）')
            if scanned:
                lines.append('ℹ️ 本課另有 '+str(scanned)+' 個掃描型檔案無法直接抽字（可用 action=attachment 傳原檔查看）')
            # Always preserve earliest 2 opening announcements for grading/syllabus queries if not already shown.
            if syllabus_q and all_posts:
                opening=[p for p in all_posts[-2:] if p.get('key') not in shown_keys]
                if opening:
                    lines.append('📜 開學公告（評分／規則可能附在圖片或檔案內）：')
                    for post in opening:
                        day=datetime.fromisoformat(post['published_at']) if post.get('published_at') else None
                        stamp=day.strftime('%m/%d') if day else '日期未知'
                        body=re.sub(r'\s+',' ',post.get('description') or '').strip()
                        if len(body)>300:body=body[:300]+'…'
                        lines.append('• '+stamp+' '+(post.get('title') or '')+('：'+body if body else ''))
                        for file in files_of(post):lines.append('  📎 '+file['name'])
        else:
            posts=all_posts[:announcements]
            lines.append('📢 最新公告' if posts else '📢 沒有公告')
            for n,post in enumerate(posts):
                day=datetime.fromisoformat(post['published_at']) if post.get('published_at') else None
                stamp='今天' if day and day.date()==clock.date() else day.strftime('%m/%d') if day else '日期未知'
                # 11/25: every body was cut at 120 characters mid-sentence ("…上課 第一章～第六章") with no mark.
                # The newest one is shown whole; older ones by title, so nothing reads as complete when it is not.
                body=re.sub(r'\s+',' ',post.get('description') or '').strip() if n==0 else ''
                lines.append('• '+stamp+' '+short_title(post.get('title'),title)+('：'+body if body else ''))
                for file in files_of(post):lines.append('  📎 '+file['name'])
            if len(all_posts)>announcements:
                older=all_posts[announcements:]
                earliest=older[-2:]
                hint='、'.join(((datetime.fromisoformat(p['published_at']).strftime('%m/%d')+' ') if p.get('published_at') else '')+(p.get('title') or '')+('（含附件）' if files_of(p) else '') for p in earliest)
                lines.append('＋另有 '+str(len(older))+' 篇較早公告（開學含：'+hint+'；查舊公告請帶 text="關鍵字"）')
        forums=sorted((x for x in items if x.get('course')==title and x.get('kind')=='forum' and not x.get('closed')),
            key=lambda x:x.get('published_at') or '',reverse=True)[:announcements]
        if forums:
            lines.append('💬 討論區')
            for post in forums:
                day=datetime.fromisoformat(post['published_at']) if post.get('published_at') else None
                stamp='今天' if day and day.date()==clock.date() else day.strftime('%m/%d') if day else '日期未知'
                author=(post.get('source_requirements') or {}).get('author') or (post.get('source_ref') or {}).get('author') or '未確認'
                lines.append('• '+stamp+' '+short_title(post.get('title'),title)+'（發文者：'+str(author)+'）')
                for file in files_of(post):lines.append('  📎 '+file['name'])
        open_items=[x for x in focus.visible(focus.tidy(workflow.agenda(now=clock.isoformat()),slots=slots,now=clock),clock) if x.get('course')==title and x.get('human_state') in {'open','overdue'}]
        if open_items:
            lines.append('📝 待辦')
            shown_open=sorted(open_items,key=lambda x:x.get('due_at') or '9999')[:5]
            non_ann=sum(1 for x in shown_open if raw.get(x['key'],{}).get('kind') not in {'announcement','forum'})
            desc_limit=min(1500,max(300,2400//max(1,non_ann)))
            for item in shown_open:
                due=datetime.fromisoformat(item['due_at']) if item.get('due_at') else None
                line='• '+(not due and item.get('label') or short_title(item.get('title'),title))+'｜'+(due_label(item,due,clock)+('・已過期' if item.get('human_state')=='overdue' else '') if due else '沒寫期限')
                lines+=[line] if width(line)<=PHONE_LINE else line.split('｜',1)[:1]+['  '+line.split('｜')[-1]]
                if focus.place_text(item):lines.append('  📍 '+focus.place_text(item))
                source=raw.get(item['key'],{})
                # The question sheet of "HW#3" is its PDF; keep attachments right under the due date before long text.
                for file in files_of(source):lines.append('  📎 '+file['name'])
                # 12/03: OS HW5 had its textbook problem numbers in description, but course() only printed
                # the title and due date, so the bot told the owner no problem numbers were listed.
                if source.get('kind') not in {'announcement','forum','material'}:
                    desc=re.sub(r'\s+',' ',source.get('description') or (source.get('source_requirements') or {}).get('description') or '').strip()
                    if desc:
                        if len(desc)>desc_limit:desc=desc[:desc_limit]+'…（內容較長，完整原文可用 action=source, key='+item['key']+' 查詢）'
                        lines.append('  內容：'+desc)
        upcoming=[]
        for x in items:
            if x.get('course')==title and x.get('kind')=='homework' and x.get('closed') and not x.get('submitted') and x.get('start_at'):
                try:
                    st=datetime.fromisoformat(x['start_at'])
                    if st.tzinfo is None and clock.tzinfo is not None:st=st.replace(tzinfo=clock.tzinfo)
                    if st>clock:upcoming.append(x)
                except (ValueError,TypeError):pass
        if upcoming:
            lines.append('📅 尚未開放作業')
            for item in sorted(upcoming,key=lambda x:x.get('start_at') or '9999')[:3]:
                due=datetime.fromisoformat(item['due_at']) if item.get('due_at') else None
                start=datetime.fromisoformat(item['start_at'])
                lines.append('• '+short_title(item.get('title'),title)+'｜'+start.strftime('%m/%d')+' 開放'+(('，截止 '+when(due,clock)) if due else ''))
                for file in files_of(item):lines.append('  📎 '+file['name'])
                desc=re.sub(r'\s+',' ',item.get('description') or (item.get('source_requirements') or {}).get('description') or '').strip()
                if desc:
                    if len(desc)>400:desc=desc[:400]+'…（完整原文可用 action=source, key='+item['key']+' 查詢）'
                    lines.append('  內容：'+desc)
        materials=sorted((x for x in items if x.get('course')==title and x.get('kind')=='material' and not x.get('closed')),
            key=lambda x:x.get('published_at') or '',reverse=True)
        if materials:
            lines.append('📁 課程教材')
            for mat in materials[:5]:
                lines.append('• '+short_title(mat.get('title'),title))
                for file in files_of(mat)[:3]:lines.append('  📎 '+file['name'])
            if len(materials)>5:lines.append('＋另有 '+str(len(materials)-5)+' 份教材')
    return dict(text='\n'.join(lines),matched=matched,checked_at=checked)


def _to_taipei(raw):
    dt=datetime.fromisoformat(str(raw).replace('Z','+00:00'))
    return dt.replace(tzinfo=TAIPEI) if dt.tzinfo is None else dt.astimezone(TAIPEI)


def _cal_date_info(event):
    """Return (start_date, end_date, display_label) in Asia/Taipei."""
    dr=event.get('date_range') if isinstance(event.get('date_range'),dict) else {}
    due=event.get('due') if isinstance(event.get('due'),dict) else {}
    if event.get('start'):
        try:
            st=_to_taipei(event['start'])
            sd=st.strftime('%Y-%m-%d')
            s_lbl=sd+'（'+WEEKDAY[st.weekday()]+'）'
            if event.get('end'):
                en=_to_taipei(event['end'])
                ed=en.strftime('%Y-%m-%d')
                if event.get('all_day'):
                    if ed>sd:
                        return sd,ed,s_lbl+'～'+ed+'（'+WEEKDAY[en.weekday()]+'）'
                    return sd,sd,s_lbl
                if ed>sd:
                    return sd,ed,s_lbl+' '+st.strftime('%H:%M')+'～'+ed+'（'+WEEKDAY[en.weekday()]+'） '+en.strftime('%H:%M')
                return sd,ed,s_lbl+' '+st.strftime('%H:%M')+'–'+en.strftime('%H:%M')
            return sd,sd,s_lbl
        except ValueError:pass
    if dr.get('start_date'):
        sd=str(dr['start_date']);ed=str(dr.get('end_date') or sd)
        try:
            d1=datetime.fromisoformat(sd)
            s1=sd+'（'+WEEKDAY[d1.weekday()]+'）'
        except ValueError:s1=sd
        if ed and ed!=sd:
            try:
                d2=datetime.fromisoformat(ed)
                s2=ed+'（'+WEEKDAY[d2.weekday()]+'）'
            except ValueError:s2=ed
            return sd,ed,s1+'～'+s2
        return sd,sd,s1
    if due.get('local_date'):
        ld=str(due['local_date'])
        try:
            d1=datetime.fromisoformat(ld)
            return ld,ld,ld+'（'+WEEKDAY[d1.weekday()]+'）'
        except ValueError:return ld,ld,ld
    return '9999-99-99','9999-99-99','日期未確認'


def calendar(config,query='',*,now=None):
    """Read school academic calendar (holidays, class suspensions, exam weeks) and weekly timetable from shared/annual-schedule/calendar.json (excluding travel)."""
    path=Path(config.get('annual_calendar') or (Path(config.get('hermes_root',''))/'shared/annual-schedule/calendar.json'))
    if not path.is_file():
        return dict(error='calendar_not_found',text='找不到學校行事曆檔案（未確認）：'+path.name,events=[],courses=[])
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError) as exc:
        return dict(error='calendar_read_error',text='讀取學校行事曆失敗（'+type(exc).__name__+'）。',events=[],courses=[])
    clock=_to_taipei(now) if now else datetime.now(TAIPEI)
    today_iso=clock.strftime('%Y-%m-%d')
    raw_events=data.get('events') if isinstance(data,dict) and isinstance(data.get('events'),list) else []
    ACADEMIC_CAL_TYPES={'school_holiday','class_suspension','exam_period','flexible_learning_period','academic_calendar_deadline'}
    cal_items=[];courses=[]
    DAY_MAP={'MO':'週一','TU':'週二','WE':'週三','TH':'週四','FR':'週五','SA':'週六','SU':'週日'}
    DAY_ORDER={'MO':1,'TU':2,'WE':3,'TH':4,'FR':5,'SA':6,'SU':7}
    WEEKDAY_CODES=['MO','TU','WE','TH','FR','SA','SU']
    for e in raw_events:
        if not isinstance(e,dict):continue
        sid=str(e.get('source_id') or '').lower()
        etype=str(e.get('type') or '').lower()
        if 'travel' in sid or 'travel' in etype:continue
        if etype in ACADEMIC_CAL_TYPES or 'academic-calendar' in sid:
            sd,ed,label=_cal_date_info(e)
            row=dict(start_date=sd,end_date=ed,date=label,name=clean(e.get('name')),type=etype)
            if e.get('start') and e.get('end') and not e.get('all_day'):
                try:row.update(start_time=_to_taipei(e['start']).strftime('%H:%M'),end_time=_to_taipei(e['end']).strftime('%H:%M'))
                except ValueError:pass
            cal_items.append(row)
        elif etype=='course' or 'timetable' in sid:
            rrule=str((e.get('recurrence') or {}).get('rrule') or '')
            m=re.search(r'BYDAY=([A-Z,]+)',rrule)
            dcodes=[d for d in m.group(1).split(',') if d in DAY_MAP] if m else []
            st_t=en_t=''
            if e.get('start'):
                try:
                    st_dt=_to_taipei(e['start'])
                    st_t=st_dt.strftime('%H:%M')
                    if not dcodes:dcodes=[WEEKDAY_CODES[st_dt.weekday()]]
                except ValueError:pass
            if e.get('end'):
                try:en_t=_to_taipei(e['end']).strftime('%H:%M')
                except ValueError:pass
            if not dcodes:dcodes=['']
            rec=e.get('recurrence') or {}
            until=str(rec.get('semester_end') or '')
            u=re.search(r'UNTIL=(\d{8}T\d{6}Z|\d{8})',rrule)
            if not until and u:
                raw_u=u.group(1)
                until=(datetime.strptime(raw_u,'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc).astimezone(TAIPEI) if 'T' in raw_u else datetime.strptime(raw_u,'%Y%m%d')).strftime('%Y-%m-%d')
            first=str(rec.get('semester_start') or '')
            if not first and e.get('start'):
                try:first=_to_taipei(e['start']).strftime('%Y-%m-%d')
                except ValueError:pass
            # The room for the phone: no school name, no remark in brackets.
            where=re.sub(r'（.*?）|\(.*?\)','',re.sub(r'^輔仁大學\s*','',str(e.get('location') or ''))).strip()
            for dcode in dcodes:
                row=dict(order=(DAY_ORDER.get(dcode,9),st_t),day=DAY_MAP.get(dcode,'未確認'),
                    time=(st_t+'–'+en_t) if st_t and en_t else '',name=clean(e.get('name')),instructor=clean(e.get('instructor')))
                row.update({'location':where,'from':first,'until':until,'except':[str(x) for x in rec.get('excluded_dates') or []]})
                courses.append(row)
    cal_items.sort(key=lambda x:(x['start_date'],x['end_date']))
    courses.sort(key=lambda x:x['order'])
    q=(query or '').strip()
    upcoming=[x for x in cal_items if x['end_date']>=today_iso]
    shown=upcoming
    # Filter by explicit date (YYYY-MM-DD or M/D) or non-generic keyword if provided.
    date_m=re.search(r'(?:(20\d\d)[-/.])?(\d{1,2})[-/.](\d{1,2})',q)
    if date_m:
        y=int(date_m.group(1)) if date_m.group(1) else clock.year
        mo,da=int(date_m.group(2)),int(date_m.group(3))
        if not date_m.group(1) and mo<clock.month-2:y+=1
        target_d=f'{y:04d}-{mo:02d}-{da:02d}'
        matched_d=[x for x in cal_items if x['start_date']<=target_d<=x['end_date']]
        if matched_d:shown=matched_d
    elif q and not re.search(r'放假|停課|行事曆|校曆|課表|下禮拜|下週|這週|本週|明天|今天|什麼時候|有沒有課',q):
        matched_k=[x for x in cal_items if q.lower() in (x['name']+' '+x['date']).lower()]
        if matched_k:shown=matched_k
    lines=['📅 學校行事曆（今天：'+today_iso+'（'+WEEKDAY[clock.weekday()]+'））']
    if shown:
        for item in shown[:25]:
            lines.append('• '+item['date']+'｜'+item['name'])
        if len(shown)>25:lines.append('＋另有 '+str(len(shown)-25)+' 項較晚校曆')
    else:
        lines.append('• 目前查無後續校曆紀錄（未確認）')
    show_courses=bool(courses and (not q or re.search(r'課表|星期|週[一二三四五六日]|禮拜|有沒有課|上什麼課',q) or any(c['name'] and c['name'][:2] in q for c in courses)))
    if show_courses:
        lines.append('🗓️ 每週固定課表')
        for c in courses:
            lines.append('• '+c['day']+' '+c['time']+'｜'+c['name']+('（'+c['instructor']+'）' if c['instructor'] else ''))
    return dict(text='\n'.join(lines),today=today_iso,events=shown,courses=[{k:v for k,v in c.items() if k!='order'} for c in courses],path=path.name)


def files_of(item):
    return [x for x in ((item.get('source_requirements') or {}).get('attachments') or [])
        if isinstance(x,dict) and x.get('id') and x.get('name') and not x.get('deleted')]


def cli_env(base=None):
    """Environment for the TronClass CLI's own interpreter. Inside the gateway PYTHONPATH points at
    Hermes's site-packages, and the CLI then crashed importing Hermes's pydantic_core (11/18: every
    download from Telegram failed while the same command worked from a shell)."""
    import os
    env={k:v for k,v in (os.environ if base is None else base).items()
        if k.upper() not in {'PYTHONPATH','PYTHONHOME','VIRTUAL_ENV','PYTHONSTARTUP','PYTHONNOUSERSITE'}}
    env.update(PYTHONIOENCODING='utf-8',PYTHONUTF8='1',NO_COLOR='1',TERM='dumb')
    return env


def _pick_attachment_item(workflow,name,title='',*,now=None):
    found=course(workflow,name,now=now)
    if not found['matched']:return None,found['text']
    candidates=[x for x in workflow.inbox_items() if x.get('course') in found['matched'] and files_of(x) and not x.get('closed')]
    wanted=re.sub(r'[\s#＃【】「」]','',title or '').lower()
    norm=lambda text:re.sub(r'[\s#＃【】「」]','',text or '').lower()
    if wanted:
        candidates=[x for x in candidates if wanted in norm((x.get('title') or '')+' '.join(f['name'] for f in files_of(x)))]
        # "20260923 上課講義" also matches "20260923 上課講義 勘誤": the exact title, else the shortest, wins.
        candidates.sort(key=lambda x:(norm(x.get('title'))!=wanted,len(norm(x.get('title')))))
    else:
        # No title: the open homework due first, else the newest post with files.
        open_keys={x['key'] for x in workflow.agenda(now=now) if x.get('human_state')=='open'}
        homework=sorted((x for x in candidates if x.get('kind')=='homework' and x.get('key') in open_keys),key=lambda x:x.get('due_at') or '9999')
        candidates=homework[:1] or sorted(candidates,key=lambda x:x.get('published_at') or '',reverse=True)[:1]
    if not candidates:
        return None,'「'+(name or '')+(' '+title if title else '')+'」在 TronClass 紀錄裡沒有附件（未確認是否只在課堂發放）。'
    return candidates[0],''


def attachment(config,workflow,name,title='',*,run=None,now=None):
    """Download a course item's TronClass attachments (a homework's question sheet, lecture notes) and
    return their local paths. "傳題目給我" took over five minutes of searching files and a failed hand-off
    although the file name was already stored; the TronClass CLI fetches it in about three seconds."""
    import subprocess
    item,err=_pick_attachment_item(workflow,name,title,now=now)
    if item is None:return dict(text=err,files=[])
    folder=Path(config.get('state_dir') or workflow.root)/'attachments'/re.sub(r'[^0-9A-Za-z_-]','_',item.get('id') or item['key'])
    folder.mkdir(parents=True,exist_ok=True)
    cli=Path(config['tronclass_repo'])/'.venv/Scripts/fjumcp.exe'
    # The CLI prints "✓" with rich; under a cp950 console that crashes unless output is UTF-8.
    run=run or (lambda args:subprocess.run(args,capture_output=True,timeout=90,cwd=str(cli.parent.parent.parent),
        env=cli_env(),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
    errors=[]
    files,failed=[],[]
    for file in files_of(item):
        target=folder/Path(file['name']).name
        if not (target.exists() and (not file.get('size') or target.stat().st_size==file['size'])):
            try:
                done=run([str(cli),'download','upload',str(file['id']),'-d',str(folder)])
                code=getattr(done,'returncode',0)
                if code:errors.append(file['name']+': exit '+str(code)+' '+(getattr(done,'stderr',b'') or b'')[-300:].decode('utf-8','replace'))
            except Exception as exc:errors.append(file['name']+': '+type(exc).__name__+' '+str(exc)[:200])
        if target.exists() and target.stat().st_size>0:files.append(str(target))
        else:failed.append(file['name'])
    lines=['📎 '+(item.get('course') or '')+' '+(item.get('title') or '')+'：'+str(len(files))+' 個檔案']
    if failed:lines.append('⚠️ 下載失敗：'+'、'.join(failed)+'（TronClass 登入可能過期）')
    if failed and errors:
        import logging;logging.getLogger(__name__).warning('attachment download failed: %s',' | '.join(errors))
    return dict(text='\n'.join(lines),files=files,failed=failed,errors=errors if failed else [],item=item['key'],
        reply='回覆時每個檔案單獨一行寫 MEDIA:檔案路徑，檔案就會傳到 Telegram。')


def _extract_file_pages(path):
    """Return (pages: list[(page_label, text)], note: str) for PDF, DOCX, or plain text files."""
    p=Path(path);ext=p.suffix.lower()
    if ext=='.pdf':
        try:
            try:import pymupdf as fitz
            except ImportError:import fitz
            pages=[]
            with fitz.open(str(p)) as doc:
                for i,page in enumerate(doc,1):
                    pages.append((f'第 {i} 頁',page.get_text('text',sort=True) or ''))
            if not any(t.strip() for _,t in pages):
                return [],'此 PDF 為掃描圖檔，無法直接擷取文字，請改用 action=attachment 傳原檔。'
            return pages,''
        except Exception as exc:
            return [],f'讀取 PDF 失敗（{type(exc).__name__}）'
    if ext=='.docx':
        try:
            import zipfile,xml.etree.ElementTree as ET
            with zipfile.ZipFile(p) as zf:
                xml_bytes=zf.read('word/document.xml')
            root=ET.fromstring(xml_bytes)
            ns='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            paras=[''.join(t.text or '' for t in para.iter(ns+'t')) for para in root.iter(ns+'p')]
            body='\n'.join(ln for ln in paras if ln.strip())
            return ([('全文',body)],'') if body else ([],'此 DOCX 沒有可擷取文字。')
        except Exception as exc:
            return [],f'讀取 DOCX 失敗（{type(exc).__name__}）'
    if ext in {'.txt','.md','.csv','.json','.py','.c','.cpp','.h','.java','.sql'}:
        try:
            raw=p.read_bytes()[:200000].decode('utf-8','replace')
            return [('全文',raw)],''
        except Exception as exc:
            return [],f'讀取文字檔失敗（{type(exc).__name__}）'
    return [],f'不支援直接擷取 {ext or "此格式"} 內文，請改用 action=attachment 傳原檔。'


def _search_pages(fname,pages,q):
    """Search extracted document pages with exact-vs-partial warning so student ID/name lookups stay accurate."""
    q_low=(q or '').strip().lower()
    terms=[t for t in re.split(r'\s+',q_low) if t]
    matches=[]
    if not q_low:
        full='\n\n'.join(f'[{label}]\n{t.strip()}' for label,t in pages if t.strip())
        if len(full)>2500:full=full[:2500]+'\n…（內容較長，可帶 query 關鍵字精準搜尋）'
        return f'📄 {fname}（共 {len(pages)} 頁）：\n{full}',matches
    exact_hits=[];partial_hits=[];exact_count=0;partial_count=0
    for label,page_text in pages:
        plines=page_text.splitlines()
        matched_idx=[];is_partial=False
        for idx,ln in enumerate(plines):
            low=ln.lower()
            if q_low in low or (len(terms)>1 and all(t in low for t in terms)):
                matched_idx.append(idx)
        if not matched_idx and len(terms)>1:
            for idx,ln in enumerate(plines):
                if any(t in ln.lower() for t in terms):matched_idx.append(idx)
            if matched_idx:is_partial=True
        if matched_idx:
            seen=set();snippets=[]
            for idx in matched_idx[:5]:
                lo=max(0,idx-3);hi=min(len(plines),idx+4)
                block='\n'.join(plines[i] for i in range(lo,hi) if i not in seen)
                seen.update(range(lo,hi))
                if block.strip():snippets.append(block.strip())
            if snippets:
                hit_text=f'[{label}]\n'+'\n---\n'.join(snippets)
                if is_partial:
                    partial_hits.append(hit_text);partial_count+=len(matched_idx)
                else:
                    exact_hits.append(hit_text);exact_count+=len(matched_idx)
                matches.append(dict(file=fname,page=label,partial=is_partial,excerpt=hit_text))
    if exact_hits:
        joined='\n\n'.join(exact_hits)
        if len(joined)>2800:joined=joined[:2800]+'\n…（結果較長已截斷）'
        return f'📄 {fname}（共 {len(pages)} 頁，搜尋「{q}」命中 {exact_count} 筆）：\n{joined}',matches
    if partial_hits:
        joined='\n\n'.join(partial_hits)
        if len(joined)>2800:joined=joined[:2800]+'\n…（結果較長已截斷）'
        return f'📄 {fname}（共 {len(pages)} 頁，⚠️ 僅部分關鍵字符合，未確認為同一筆，請核對，共 {partial_count} 處）：\n{joined}',matches
    return f'📄 {fname}（共 {len(pages)} 頁）：找不到「{q}」。',matches


def _split_cached_pages(text):
    parts=re.split(r'(?m)^\[(第 \d+ 頁|投影片 \d+|全文)\]\s*$',text or '')
    if len(parts)>=3:
        out=[]
        for i in range(1,len(parts)-1,2):
            out.append((parts[i],parts[i+1].strip()))
        return out or [('全文',text or '')]
    return [('全文',text or '')]


def read_attachment(config,workflow,name,title='',query='',*,run=None,now=None,look_fn=None):
    """Read or search a course attachment (PDF/DOCX/PPTX/text/image), using SQLite cache first."""
    import attachment_index,vision
    q=(query or '').strip()
    if re.fullmatch(r'(?:我自己|我|本人|自己)的?(?:學號|姓名|名字|序號|座號|座位|組別|成績|分數)?|學號|序號|座號|座位',q):
        # "我的序號" is never printed in a roster; the owner's student number is, or in some group lists only the name.
        me=owner(workflow);first=None
        for own in (me.get('student_no'),me.get('name')):
            if not own:continue
            got=read_attachment(config,workflow,name,title,own,run=run,now=now,look_fn=look_fn)
            if got.get('matches') or got.get('error'):return got
            first=first or got
        if first:return first
    q_low=q.lower()
    primary_terms,expanded_terms=attachment_index.expand_search_terms(q)

    # Share the exact same item picker as attachment() so cache keys never mismatch.
    item,err=_pick_attachment_item(workflow,name,title,now=now)
    if item is None:
        return dict(error='no_attachment',text=err,files=[],matches=[])

    item_files=files_of(item)
    cached_by_id={}
    if hasattr(workflow,'get_attachment_index'):
        for f in item_files:
            rec=workflow.get_attachment_index(f['id'])
            if rec and rec.get('status')=='ok' and rec.get('content'):
                cached_by_id[str(f['id'])]=rec

    def _format_cached(fname,rec):
        txt=rec['content']
        if rec.get('kind')=='image':
            if q_low:
                snip=attachment_index.search_snippet(txt,primary_terms+expanded_terms,max_chars=1200)
                hit=any(t in txt.lower() for t in (primary_terms+expanded_terms))
                return f'🖼️ {fname}（本地索引快取）：\n{snip}',([dict(file=fname,page='快取索引',partial=False,excerpt=snip)] if hit else [])
            body=txt[:2500]+('\n…（內容較長，可帶 query 關鍵字精準搜尋）' if len(txt)>2500 else '')
            return f'🖼️ {fname}（本地索引快取）：\n{body}',[]
        return _search_pages(fname,_split_cached_pages(txt),q)

    if len(cached_by_id)==len(item_files):
        out_sections=[];all_matches=[];paths=[]
        for f in item_files:
            fname=Path(f['name']).name
            rec=cached_by_id[str(f['id'])]
            if rec.get('local_path'):paths.append(rec['local_path'])
            sec,m=_format_cached(fname,rec)
            out_sections.append(sec);all_matches.extend(m)
        return dict(text='\n\n'.join(out_sections),files=paths,item=item['key'],matches=all_matches,cached=True)

    dl=attachment(config,workflow,name,title,run=run,now=now)
    if not dl.get('files'):
        return dict(error='no_attachment',text=dl.get('text') or '找不到可讀取的附件。',files=[],matches=[])
    # Pair downloaded paths with item_files by order/filename safely.
    used_ids=set()
    def _match_meta(fname):
        for f in item_files:
            fid=str(f['id'])
            if fid not in used_ids and Path(f['name']).name==fname:
                used_ids.add(fid);return f
        return None
    out_sections=[];all_matches=[]
    for fpath in dl['files']:
        fname=Path(fpath).name
        fmeta=_match_meta(fname)
        fid=str(fmeta['id']) if fmeta else ''
        if fid and fid in cached_by_id:
            sec,m=_format_cached(fname,cached_by_id[fid])
            out_sections.append(sec);all_matches.extend(m)
            continue
        if Path(fpath).suffix.lower() in vision.IMAGE_EXT:
            # Always transcribe the FULL image so the cached entry answers all future queries too.
            reader=look_fn or (lambda p,ques:vision.look(p,ques,roots=[Path(p).parent],timeout=90))
            looked=reader(fpath,attachment_index.FULL_IMAGE_PROMPT)
            if looked and not looked.get('error') and looked.get('text'):
                txt=str(looked['text']).strip()
                if fmeta and hasattr(workflow,'set_attachment_index'):
                    workflow.set_attachment_index(fmeta['id'],item_key=item['key'],course=item.get('course') or '',
                        filename=fname,kind='image',status='ok',content=txt[:80000],local_path=fpath,indexed_at=now)
                shown_txt=attachment_index.search_snippet(txt,primary_terms+expanded_terms,max_chars=1200) if q_low else (txt[:2500]+('\n…（內容較長已截斷）' if len(txt)>2500 else ''))
                out_sections.append(f'🖼️ {fname}（看圖辨識）：\n{shown_txt}')
                if not q_low or any(t in txt.lower() for t in (primary_terms+expanded_terms)):
                    all_matches.append(dict(file=fname,page='圖片',partial=False,excerpt=shown_txt))
            else:
                msg=(looked or {}).get('message') or '看圖辨識失敗'
                out_sections.append(f'🖼️ {fname}：{msg}（可用 action=attachment 傳原圖直接看）')
            continue
        pages,note=_extract_file_pages(fpath)
        if note:
            out_sections.append(f'📄 {fname}：{note}')
            continue
        full_doc='\n\n'.join(f'[{label}]\n{t.strip()}' for label,t in pages if t.strip())
        if fmeta and full_doc and hasattr(workflow,'set_attachment_index'):
            workflow.set_attachment_index(fmeta['id'],item_key=item['key'],course=item.get('course') or '',
                filename=fname,kind=attachment_index.classify_ext(fname),status='ok',content=full_doc[:80000],local_path=fpath,indexed_at=now)
        sec,m=_search_pages(fname,pages,q)
        out_sections.append(sec);all_matches.extend(m)
    return dict(text='\n\n'.join(out_sections),files=dl['files'],item=dl.get('item'),matches=all_matches)


def _item_coords(item):
    ref=item.get('source_ref') if isinstance(item.get('source_ref'),dict) else {}
    kind=ref.get('kind') or item.get('kind') or ''
    cid=str(ref.get('course_id') or item.get('course_id') or '').strip()
    iid=str(ref.get('item_id') or '').strip()
    if (not cid or not iid) and isinstance(item.get('id'),str):
        m=re.match(r'^(homework|announcement|forum):(\d+):(\d+)$',item['id'])
        if m:kind,cid,iid=m.group(1),m.group(2),m.group(3)
    if kind in {'homework','announcement','forum'} and cid.isdigit() and iid.isdigit():
        return kind,cid,iid
    return None


PAGE_ALIASES=[
    ('score','成績頁',r'成績|分數|score'),
    ('exam','測驗頁',r'測驗|考試頁|exam'),
    ('rollcall','點名頁',r'點名頁|出缺勤|缺曠'),
    ('content','教材主頁',r'教材頁|課程主頁|課程內容|主頁'),
    ('homework','作業列表頁',r'作業列表|作業清單'),
    ('bulletin','公告列表頁',r'公告列表|公告頁'),
    ('forum','討論區頁',r'討論區頁|討論區列表'),
]


def course_id(items,course_name):
    """TronClass numeric course id from any collected item of that course; '' when none carries it."""
    for x in (i for i in items if i.get('course')==course_name):
        raw_cid=str(x.get('course_id') or (x.get('source_ref') or {}).get('course_id') or '')
        if raw_cid.isdigit():return raw_cid
        coords=_item_coords(x)
        if coords:return coords[1]
    return ''


NAME_SPLIT=re.compile(r'[\s,，、/／;；]+') # no 和／與: they appear inside names


def _name_score(wanted,name):
    """How well a (possibly misread handwritten) name matches a roster name: 3 exact, 2 one char off, 0 none."""
    if wanted==name:return 3
    if len(wanted)!=len(name) or len(name)<2:return 0
    same=sum(a==b for a,b in zip(wanted,name))
    return 2 if same>=len(name)-1 else 0


def members(config,workflow,name,names='',*,run=None,now=None):
    """Course roster (name, student number, department) from TronClass's member page.
    12/16: asked for three classmates' student numbers "在班級成員", the bot had no way to read that page,
    searched announcements again and said it had checked the member list. fjumcp reads it in ~3 seconds."""
    import subprocess
    found=course(workflow,name,now=now)
    if not found['matched']:return dict(error='course_not_found',text=found['text'],people=[])
    primary=found['matched'][0]
    cid=course_id(workflow.inbox_items(),primary)
    if not cid:return dict(error='course_id_not_found',text='找不到「'+primary+'」的 TronClass 課程代碼。',people=[])
    repo=Path(config['tronclass_repo'])
    cli=repo/'.venv/Scripts/fjumcp.exe'
    run=run or (lambda args:subprocess.run(args,capture_output=True,timeout=60,cwd=str(repo),env=cli_env(),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
    try:
        done=run([str(cli),'people','list',cid,'--json'])
        if getattr(done,'returncode',0):raise RuntimeError('exit '+str(done.returncode))
        out=done.stdout.decode('utf-8','replace') if isinstance(done.stdout,bytes) else str(done.stdout or '')
        data=json.loads(out)
        roster=data if isinstance(data,list) else data.get('items') if isinstance(data,dict) else None
        # An error object or an empty roster must never read as "not in this course".
        if not isinstance(roster,list) or not roster or not all(isinstance(p,dict) for p in roster):raise ValueError('no roster')
    except Exception as exc:
        return dict(error='members_failed',text='❌ 讀不到「'+primary+'」的班級成員（'+type(exc).__name__+'，TronClass 登入可能過期）。',people=[])
    role_label={'student':'學生','instructor':'老師','instructor_assistant':'助教'}
    def row(p):
        roles=p.get('roles') or ([p['role']] if p.get('role') else [])
        bits=[p.get('name',''),p.get('user_no') or '無學號',p.get('department',''),p.get('grade','')]
        tag=next((role_label[r] for r in roles if r!='student' and r in role_label),'')
        return ' '.join(b for b in bits if b)+('（'+tag+'）' if tag else '')
    wanted=[w for w in NAME_SPLIT.split(names or '') if len(w)>=2]
    lines=['👥 '+primary+' 班級成員（TronClass，'+str(len(roster))+' 人）']
    people=[]
    if wanted:
        for w in wanted:
            ranked=sorted(((_name_score(w,p.get('name','')),p) for p in roster),key=lambda x:-x[0])
            exact=[p for sc,p in ranked if sc==3]
            close=[p for sc,p in ranked if sc==2]
            if exact:
                lines+=['• '+row(p) for p in exact];people+=exact
            elif close:
                lines.append('• 「'+w+'」沒有完全相同的名字，最接近（差一個字，請本人確認）：')
                lines+=['  '+row(p) for p in close[:3]];people+=close[:3]
            else:lines.append('• 「'+w+'」不在這門課的成員名單裡')
    else:
        lines+=['• '+row(p) for p in roster];people=roster
    return dict(text='\n'.join(lines),people=[{k:p.get(k) for k in ('name','user_no','department','grade','roles')} for p in people])


def screenshot(config,workflow,name,title='',*,run=None,now=None):
    """Render a TronClass homework/announcement/forum card or live course page (grades/exams/materials/etc.) as PNG."""
    import subprocess
    found=course(workflow,name,now=now)
    if not found['matched']:return dict(error='course_not_found',text=found['text'],files=[])
    clock=datetime.fromisoformat(now) if isinstance(now,str) else (now or datetime.now().astimezone())
    course_items=[x for x in workflow.inbox_items() if x.get('course') in found['matched']]
    norm=lambda text:re.sub(r'[\s#＃【】「」]','',text or '').lower()
    wanted=norm(title)
    explicit_page=bool(title and re.search(r'(頁|列表|清單)$',title.strip()))
    page_match=next(((pk,pl) for pk,pl,pat in PAGE_ALIASES if title and re.search(pat,title,re.I)),None)
    item_candidates=[x for x in course_items if _item_coords(x)]
    if wanted:
        matched_items=[x for x in item_candidates if wanted in norm(x.get('title'))]
        matched_items.sort(key=lambda x:(bool(x.get('closed')),norm(x.get('title'))!=wanted,len(norm(x.get('title'))),x.get('due_at') or '9999'))
    else:
        open_keys={x['key'] for x in workflow.agenda(now=clock.isoformat()) if x.get('human_state')=='open'}
        hw=sorted((x for x in item_candidates if x.get('kind')=='homework' and x.get('key') in open_keys),key=lambda x:x.get('due_at') or '9999')
        open_cands=[x for x in item_candidates if not x.get('closed')]
        matched_items=hw[:1] or sorted(open_cands or item_candidates,key=lambda x:x.get('published_at') or x.get('due_at') or '',reverse=True)[:1]
    use_page=bool(page_match and (explicit_page or not matched_items))
    if use_page:
        primary_course=found['matched'][0]
        cid=course_id(course_items,primary_course)
        if not cid:return dict(error='item_not_found',text='找不到「'+(name or '')+'」的 TronClass 課程代碼。',files=[])
        kind,iid,item_course,item_title,item_key='page',page_match[0],primary_course,page_match[1],'tronclass|page:'+cid+':'+page_match[0]
        safe_id='page_'+cid+'_'+page_match[0]
    else:
        if not matched_items:
            return dict(error='item_not_found',text='「'+(name or '')+(' '+title if title else '')+'」在 TronClass 紀錄裡找不到可截圖的作業、公告或討論區貼文。',files=[])
        item=matched_items[0]
        kind,cid,iid=_item_coords(item)
        item_course,item_title,item_key=item.get('course') or '',item.get('title') or '',item['key']
        safe_id=re.sub(r'[^0-9A-Za-z_-]','_',item.get('id') or item_key)
    folder=Path(config.get('state_dir') or workflow.root)/'screenshots'
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(safe_id+'_'+clock.strftime('%Y%m%d%H%M%S')+'.png')
    repo=Path(config['tronclass_repo'])
    python=repo/'.venv/Scripts/python.exe'
    script=Path(__file__).with_name('tronclass_screenshot.py')
    cmd=[str(python),'-X','utf8',str(script),str(repo),kind,cid,iid,str(target),
        '--course',str(item_course),'--title',str(item_title)]
    run=run or (lambda args:subprocess.run(args,capture_output=True,timeout=90,cwd=str(repo),env=cli_env(),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
    try:
        done=run(cmd)
        out=done.stdout.decode('utf-8','replace') if isinstance(done.stdout,bytes) else str(done.stdout or '')
        lines_out=[ln for ln in out.strip().splitlines() if ln.strip()]
        result=json.loads(lines_out[-1]) if lines_out else dict(ok=False,error='empty_output',message='no json output')
    except Exception as exc:
        result=dict(ok=False,error=type(exc).__name__,message=str(exc)[:200])
    label=item_course+' '+item_title
    if not result.get('ok') or not target.exists() or target.stat().st_size<=0:
        msg=str(result.get('message') or result.get('error') or '未知錯誤')[:140]
        return dict(error='screenshot_failed',text='❌ '+label+' 截圖失敗（'+msg+'）。',files=[])
    notes=[]
    attachments=[a for a in (result.get('attachments') or []) if a]
    if attachments:notes.append('另含附件：'+'、'.join(attachments))
    failed_imgs=int(result.get('failed_images') or 0)
    if failed_imgs>0:notes.append('⚠️ 有 '+str(failed_imgs)+' 張圖片未能顯示，請到 TronClass 原頁確認')
    note=('（'+'；'.join(notes)+'）') if notes else ''
    return dict(text='📸 '+label+note,files=[str(target)],item=item_key,
        reply='回覆時單獨一行寫 MEDIA:檔案路徑，截圖就會傳到 Telegram。')


DRAFT_NOTE='⚠️ 只存成草稿，還沒正式繳交：請到 TronClass 作業頁確認檔案後按「繳交作業」。'


def draft(config,workflow,name,title,paths,*,roots=(),run=None,now=None):
    """Save photos the owner sent as the draft of an open homework.

    11/19: the owner sent a photo of a finished derivation and asked to hand it in. The TronClass
    tool only saves drafts by design (the owner presses 「繳交作業」 on the page), so this never submits."""
    import subprocess
    sys.path.insert(0,str(Path(__file__).parent))
    import vision
    paths=[p for p in (paths or []) if p]
    if not paths:return dict(error='no_files',text='沒有要上傳的圖片或檔案路徑。')
    bad=[p for p in paths if not vision.allowed(p,roots) and not allowed_file(p,roots)]
    if bad:return dict(error='file_not_allowed',text='只能上傳本人剛傳給機器人的檔案：'+'、'.join(Path(p).name for p in bad))
    found=course(workflow,name,now=now)
    if not found['matched']:return dict(error='course_not_found',text=found['text'])
    now=datetime.fromisoformat(now) if isinstance(now,str) else (now or datetime.now().astimezone())
    wanted=re.sub(r'[\s#＃【】「」]','',title or '').lower()
    norm=lambda text:re.sub(r'[\s#＃【】「」]','',text or '').lower()
    homework=[x for x in workflow.inbox_items() if x.get('course') in found['matched'] and x.get('kind')=='homework'
              and not x.get('closed') and not x.get('submitted') and re.match(r'homework:\d+:\d+$',x.get('id') or '')]
    if wanted:homework=[x for x in homework if wanted in norm(x.get('title'))]
    homework.sort(key=lambda x:(norm(x.get('title'))!=wanted,x.get('due_at') or '9999'))
    if not homework:
        return dict(error='homework_not_found',text='「'+(name or '')+' '+(title or '')+'」找不到還沒交的 TronClass 作業，未上傳。')
    if not wanted and len(homework)>1:
        return dict(error='ambiguous',text='這門課有 '+str(len(homework))+' 份未交作業，要交哪一份？'+'、'.join(x.get('title') or '' for x in homework))
    item=homework[0]
    due=datetime.fromisoformat(item['due_at']).astimezone(now.tzinfo) if item.get('due_at') else None
    if due and due<now:
        return dict(error='past_due',text=(item.get('course') or '')+' '+(item.get('title') or '')+' 已過截止時間，未上傳；請到 TronClass 確認是否還能補交。')
    activity=int(item['id'].split(':')[2])
    # Telegram names photos img_920d149bd7b2.jpg; the teacher sees the file name, so upload copies
    # named after the homework (HW3_1.jpg, HW3_2.jpg …).
    import shutil
    stem=re.sub(r'[^0-9A-Za-z一-鿿_-]+','',item.get('title') or 'homework') or 'homework'
    folder=Path(config.get('state_dir') or workflow.root)/'drafts'/str(activity)/datetime.now().strftime('%Y%m%d-%H%M%S')
    folder.mkdir(parents=True,exist_ok=True)
    named=[]
    for n,p in enumerate(paths,1):
        target=folder/(stem+('_'+str(n) if len(paths)>1 else '')+Path(p).suffix.lower())
        shutil.copyfile(p,target);named.append(target)
    repo=Path(config['tronclass_repo'])
    python=repo/'.venv/Scripts/python.exe'
    script=Path(__file__).with_name('tronclass_draft.py')
    run=run or (lambda args:subprocess.run(args,capture_output=True,timeout=240,cwd=str(repo),env=cli_env(),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
    try:
        done=run([str(python),'-X','utf8',str(script),str(repo),str(activity)]+[str(p) for p in named])
        out=done.stdout.decode('utf-8','replace') if isinstance(done.stdout,bytes) else str(done.stdout or '')
        result=json.loads(out.strip().splitlines()[-1])
    except Exception as exc:result=dict(ok=False,error=type(exc).__name__,message=str(exc)[:200])
    label=(item.get('course') or '')+' '+(item.get('title') or '')
    if not result.get('ok'):
        import logging;logging.getLogger(__name__).warning('draft upload failed: %s',result)
        return dict(error='upload_failed',text='❌ '+label+' 草稿上傳失敗（'+str(result.get('message') or result.get('error'))[:120]+'），TronClass 上沒有變更或只上傳了一部分，請到作業頁確認。')
    if not result.get('added') and result.get('already'):
        # A resent photo already in the draft is not uploaded again (it would become HW3(1).jpg …).
        head='✅ '+label+' 的草稿裡已經有這張，沒有重複上傳'
    else:head=('✅ 已存成 '+label+' 的草稿（'+str(len(result.get('added') or []))+' 個檔案'
           +('，保留原本草稿的 '+str(result['kept'])+' 個' if result.get('kept') else '')
           +('，換掉內容相同的舊檔 '+'、'.join(result['replaced']) if result.get('replaced') else '')+'）')
    lines=[head,
           # TronClass renames a clash with the owner's file storage (HW3.jpg -> HW3(1).jpg); show what it kept.
           *(['草稿裡的檔案：'+'、'.join(result['draft_files'])] if result.get('draft_files') else []),
           '截止：'+(when(due,now)+' '+due.strftime('%H:%M') if due and when(due,now)[-1]=='）' else when(due,now)) if due else '截止：未確認',DRAFT_NOTE]
    if item.get('url'):lines.append(item['url'])
    return dict(text='\n'.join(lines),item=item.get('id'),draft=result,submitted=False)


def allowed_file(path,roots):
    try:target=Path(path).resolve(strict=True)
    except (OSError,RuntimeError):return False
    return target.is_file() and target.suffix.lower() in {'.pdf','.docx','.doc','.zip','.txt','.md'} and any(target.is_relative_to(Path(r).resolve()) for r in roots)


def _run_sis(config,sub_args,*,run=None,timeout=180):
    import subprocess
    repo_raw=str(config.get('sis_repo') or '').strip()
    if not repo_raw or 'path/to' in repo_raw:
        return None,dict(error='sis_not_configured',text='尚未設定輔大學生資訊平台工具（config.json 的 sis_repo）。',files=[])
    repo=Path(repo_raw)
    cli=repo/'.venv/Scripts/fjusis.exe'
    cmd=[str(cli)] if cli.is_file() else [str(repo/'.venv/Scripts/python.exe'),'-m','fju_sis']
    runner=run or (lambda argv:subprocess.run(argv,capture_output=True,timeout=timeout,cwd=str(repo),env=cli_env(),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
    try:
        done=runner(cmd+sub_args)
        code=getattr(done,'returncode',0)
        out=done.stdout.decode('utf-8','replace') if isinstance(done.stdout,bytes) else str(done.stdout or '')
        err=done.stderr.decode('utf-8','replace') if isinstance(done.stderr,bytes) else str(done.stderr or '')
        if code:
            full_err=(err or out).strip()
            detail=full_err.splitlines()[-1] if full_err else ('exit '+str(code))
            auth_hint='（若尚未登入或權杖過期，請在電腦終端機執行 fjusis login）' if re.search(r'尚未登入|過期|失效|RefreshToken|\b401\b|unauthorized|not logged in|token expired',full_err,re.I) else ''
            return None,dict(error='sis_failed',text='⚠️ 學生資訊平台操作失敗：'+detail+auth_hint,files=[])
        return json.loads(out),None
    except Exception as exc:
        return None,dict(error=type(exc).__name__,text='⚠️ 學生資訊平台操作失敗：'+str(exc)[:180],files=[])


def transcript(config,workflow,query='',*,run=None):
    """Download official digital semester transcript PDF(s) via FJU-SIS-MCP (fjusis CLI)."""
    folder=Path(config.get('state_dir') or workflow.root)/'transcripts'
    folder.mkdir(parents=True,exist_ok=True)
    q=str(query or '')
    no_ranking=bool(re.search(r'不含排名|不要排名|無排名|no[-_ ]?ranking',q,re.I))
    force_refresh=bool(re.search(r'重新下載|重抓|強制更新',q))
    sems=[(int(a),int(b)) for a,b in re.findall(r'(\d{3})\s*(?:[-/－—]|學年度?第?)\s*([12])',q)]
    is_range=len(sems)==2 and bool(re.search(r'到|至|~|～|－',q))
    args=['transcript','download','--out',str(folder),'--json']
    if len(sems)==1 and not is_range:
        args+=['--hy',str(sems[0][0]),'--ht',str(sems[0][1])]
    else:
        args.append('--all')
    if no_ranking:args.append('--no-ranking')
    if force_refresh:args.append('--refresh')
    payload,err=_run_sis(config,args,run=run)
    if err:return err
    items=payload.get('files') or []
    if is_range:
        lo,hi=sorted(sems)
        items=[x for x in items if (int(x.get('hy',0)),int(x.get('ht',0)))>=lo and (int(x.get('hy',0)),int(x.get('ht',0)))<=hi]
    elif len(sems)>1:
        wanted=set(sems)
        items=[x for x in items if (int(x.get('hy',0)),int(x.get('ht',0))) in wanted]
    files=[str(x['path']) for x in items if x.get('path') and Path(x['path']).is_file()]
    if not files:
        return dict(text='目前在輔大學生資訊平台查無可下載的數位成績單。',files=[])
    mode='不含排名' if no_ranking else '含排名'
    sems_txt='、'.join(str(x.get('hy',''))+'-'+str(x.get('ht','')) for x in items if x.get('path'))
    lines=['📄 官方數位成績單（'+mode+'，共 '+str(len(files))+' 份）：'+sems_txt]
    return dict(text='\n'.join(lines),files=files,
        reply='回覆時每個檔案單獨一行寫 MEDIA:檔案路徑，檔案就會傳到 Telegram。')


def enrollment(config,workflow,query='',*,run=None):
    """Download official digital enrollment certificate PDF via FJU-SIS-MCP."""
    folder=Path(config.get('state_dir') or workflow.root)/'enrollment'
    folder.mkdir(parents=True,exist_ok=True)
    q=str(query or '')
    lang='en' if re.search(r'英文|english|\ben\b',q,re.I) else 'zh'
    sem=re.search(r'(\d{3})\s*(?:[-/－—]|學年度?第?)\s*([12])',q)
    args=['enrollment','download','--out',str(folder),'--lang',lang,'--json']
    if sem:args+=['--hy',sem.group(1),'--ht',sem.group(2)]
    payload,err=_run_sis(config,args,run=run)
    if err:return err
    path=str(payload.get('path') or '')
    if not path or not Path(path).is_file():
        return dict(text='目前查無可下載的數位在學證明。',files=[])
    label='英文版' if lang=='en' else '中文版'
    return dict(text='📄 官方數位在學證明（'+str(payload.get('hy',''))+'-'+str(payload.get('ht',''))+' '+label+'）',
        files=[path],reply='回覆時單獨一行寫 MEDIA:檔案路徑，檔案就會傳到 Telegram。')


SEARCH_HEAD=r'^(?:請|幫我|我想|想|查一下|查詢|查|看看|這學期|本學期|下學期|學校|全校|有哪些|哪些|有什麼|有開的|開的)+'
SEARCH_TAIL=r'(?:有哪些|哪些|有什麼|是什麼|有開嗎|有沒有開|的課|課|嗎|呢|？|\?|清單|列表)+$'
MY_COURSES=r'我的|我修|修過|修了|修課清單|修課紀錄|修課記錄|歷年修課|我的課'


def _course_key(name):
    return str(name or '').replace('（','(').replace('）',')').replace(' ','').replace('　','')


LEVEL_MARK=re.compile(r'\([一二三四五六七八九十上下0-9IVX]+\)$')


def _bare_key(name):
    """The name without a trailing level/part marker such as (一) or (二)."""
    return LEVEL_MARK.sub('',_course_key(name))


def _timetable(config,now=None):
    slots={}
    for s in calendar(config,'課表',now=now).get('courses') or []:
        key=_course_key(s.get('name'))
        if not key:continue
        row=slots.setdefault(key,dict(times=[],teacher=clean(s.get('instructor'))))
        when=(str(s.get('day') or '')+' '+str(s.get('time') or '')).strip()
        if when and when not in row['times']:row['times'].append(when)
    return slots


def _match(slots,name):
    key=_course_key(name)
    if not key:return None
    if key in slots:return slots[key]
    # One side may leave the level marker off (微積分 vs 微積分(一)); two different markers are two
    # courses (微積分(一) vs 微積分(二)), and a different word (普通物理 vs 普通物理實驗) never matches.
    marked=bool(LEVEL_MARK.search(key))
    bare=_bare_key(name)
    hits=[v for k,v in slots.items() if _bare_key(k)==bare and not (marked and LEVEL_MARK.search(k))]
    return hits[0] if len(hits)==1 else None


DAY_ORDER={'週一':1,'週二':2,'週三':3,'週四':4,'週五':5,'週六':6,'週日':7}


def _by_time(r):
    return (0,DAY_ORDER.get(r['times'][0].split()[0],9),r['times'][0]) if r['times'] else (1,9,r['name'])


def _credit(x):
    """A credit value, or None when SIS left it empty or unreadable (shown as 未確認, never as 0)."""
    if x is None or str(x).strip()=='':return None
    try:return float(x)
    except (TypeError,ValueError):return None


def _credit_text(x):
    c=_credit(x)
    return '學分未確認' if c is None else _fmt(c)+' 學分'


def _sum_text(total,unknown,count):
    """A credit subtotal: 學分未確認 when no course in it has a known credit, never a bare 0."""
    if count and unknown>=count:return '學分未確認'
    return _fmt(total)+' 學分'+('（'+str(unknown)+' 門學分未確認）' if unknown else '')


def _fmt(n):
    return str(int(n)) if n==int(n) else str(n)


def my_courses(config,workflow,query='',*,run=None,now=None):
    """The owner's own courses from 學生資訊平台 (SIS grades lists every term the owner took).
    12/19: "我的修課清單" was sent to the whole-school course search as a keyword and came back
    empty; the owner wants every course taken, by term. Every term is always returned, newest first;
    the newest term gets class times from the weekly timetable (not when SIS lags behind TronClass).
    `query` is accepted for the caller's convenience and does not narrow the list. SIS unreadable or
    empty → say so and fall back to TronClass + timetable, marked unconfirmed."""
    data,err=_run_sis(config,['grades','--json'],run=run)
    rows=[r for r in (data or []) if isinstance(r,dict) and r.get('couCNa') and r.get('couCNa')!='操行'] if not err and isinstance(data,list) else []
    catalog=[c for c in (workflow.get_meta('catalog',[]) or []) if isinstance(c,dict) and c.get('name')]
    sems=sorted({str(c.get('semester') or '') for c in catalog if c.get('semester')})
    if rows:
        def term(r):return (int(r.get('hy') or 0),int(r.get('htPeriod') or 0))
        terms=sorted({term(r) for r in rows})
        newest='%d-%d'%terms[-1]
        # 12/19: asked again in a chat that had been about this term, the bot passed text=這學期 on its
        # own and the owner got one term. Every term is always returned, newest first with class times.
        slots=_timetable(config,now)
        lines=['📘 我的修課紀錄（學生資訊平台）']
        stale=bool(sems and sems[-1]>newest)
        if stale:lines.append('⚠️ TronClass 已是 '+sems[-1]+'，學生資訊平台成績頁最新只到 '+newest+'，新學期的課未確認')
        total=0;total_credit=0.0;total_unknown=0;out=[]
        for t in reversed(terms):
            items=[r for r in rows if term(r)==t]
            taking=[r for r in items if '停修' not in str(r.get('scoreDisplay') or '')]
            credit=sum(_credit(r.get('credit')) or 0 for r in taking)
            unknown=sum(1 for r in taking if _credit(r.get('credit')) is None)
            total+=len(taking);total_credit+=credit;total_unknown+=unknown
            tag='%d-%d'%t+('（修課中）' if '%d-%d'%t==newest and any('未評定' in str(r.get('scoreDisplay') or '') for r in items) else '')
            lines.append('')
            gone=len(items)-len(taking)
            lines.append('【'+tag+'】'+str(len(taking))+' 門，'+_sum_text(credit,unknown,len(taking))+('（另 '+str(gone)+' 門停修）' if gone else ''))
            for r in items:
                kind=clean(r.get('reqSelCNa'))
                score=clean(r.get('scoreDisplay'))
                lines.append('• '+clean(r['couCNa'])+'｜'+(kind+' ' if kind else '')+_credit_text(r.get('credit'))+'｜'+(score or '成績未確認'))
                if '%d-%d'%t==newest and not stale and '停修' not in score:
                    slot=_match(slots,r['couCNa'])
                    if slot and slot.get('times'):lines.append('  '+'、'.join(slot['times'])+('｜'+slot['teacher'] if slot.get('teacher') else ''))
                out.append(dict(term='%d-%d'%t,name=clean(r['couCNa']),kind=kind,credit=r.get('credit'),score=score))
        lines.insert(1 if not stale else 2,'共 '+str(len(terms))+' 個學期、'+str(total)+' 門課、'+_sum_text(total_credit,total_unknown,total)+'（不含停修；學分是修課學分，不是已取得學分）')
        return dict(text='\n'.join(lines),term=newest,courses=out,source='sis',
            reply='一句結論後逐行照貼 text 全部學期，不要只挑這學期、不要刪課或改成績。')
    reason=(err or {}).get('text') or '學生資訊平台沒有回傳任何修課紀錄'
    if sems:catalog=[c for c in catalog if str(c.get('semester') or '')==sems[-1]]
    if not catalog:
        return dict(text=reason.strip()+'\n目前也讀不到 TronClass 課程清單，修課紀錄未確認。',courses=[],source='none')
    slots=_timetable(config,now)
    items=[]
    for c in catalog:
        slot=_match(slots,c['name']) or {}
        items.append(dict(name=clean(c['name']),teacher=clean(c.get('teacher_name')) or slot.get('teacher',''),times=list(slot.get('times') or [])))
    items.sort(key=_by_time)
    lines=[reason.strip(),'只能先給 '+(sems[-1] if sems else '這學期')+' 的 TronClass 課程清單（未經學生資訊平台確認，可能含已停修的課；以前學期的課要等學生資訊平台恢復）：']
    for x in items:
        lines.append('• '+x['name']+('｜'+x['teacher'] if x['teacher'] else ''))
        if x['times']:lines.append('  '+'、'.join(x['times']))
    return dict(text='\n'.join(lines),courses=items,source='tronclass')


def sis_query(config,workflow,kind='',query='',*,run=None):
    """Read-only queries against FJU SIS: registration status, courses/gen-edu search, leave list/stats."""
    k=str(kind or '').strip().lower()
    q=str(query or '').strip()
    if k in {'mine','my','我的','修課'} or (k in {'courses','course','開課',''} and re.search(MY_COURSES,q)):
        return my_courses(config,workflow,q,run=run)
    if k in {'registration','reg','註冊'}:
        data,err=_run_sis(config,['registration','--json'],run=run)
        if err:return err
        st='已完成註冊' if data.get('registerStatus')==1 else '目前非註冊查詢期間或未確認'
        lines=['📋 '+str(data.get('hy',''))+'-'+str(data.get('ht',''))+' 註冊狀況：'+st]
        for item in (data.get('errorFields') or [])[:10]:
            lines.append('• '+str(item.get('errCna') or '')+'：'+str(item.get('organizerNote') or ''))
        return dict(text='\n'.join(lines),data=data)
    if k in {'courses','course','開課','通識'}:
        gen=bool(k=='通識' or re.search(r'通識',q))
        args=['courses','--page-size','10','--json']
        if gen:args.append('--gen-edu')
        kw=re.sub(r'通識|課程|開課|查詢|查','',q).strip()
        if kw and not gen:args+=['--keyword',kw]
        data,err=_run_sis(config,args,run=run)
        if err:return err
        rows=(data.get('result') or [])[:10];first=''
        # A whole sentence sent as the keyword finds nothing (12/19 "我的修課清單"); retry with the
        # filler words removed, and never let a bare "查無" read like the owner has no courses.
        # Only question words at the start or end are trimmed: words inside a name stay (資料庫, 自我探索).
        short=kw
        while short:
            trimmed=re.sub(SEARCH_TAIL,'',re.sub(SEARCH_HEAD,'',short)).strip()
            if trimmed==short or not trimmed:break
            short=trimmed
        if not rows and short and short!=kw and '--keyword' in args:
            data2,err2=_run_sis(config,args[:args.index('--keyword')+1]+[short]+args[args.index('--keyword')+2:],run=run)
            if not err2 and (data2.get('result') or []):data,rows,first,kw=data2,(data2.get('result') or [])[:10],kw,short
        if not rows:
            return dict(text='全校開課查詢'+('用「'+kw+'」' if kw else '')+'查無課程。（這是全校開課查詢，不是本人修課；本人的課請用 key=mine）',data=data,hint='mine')
        lines=['🔎 查詢到 '+str(data.get('totalItemCount',len(rows)))+' 門課（顯示前 '+str(len(rows))+' 門）：']
        if first:lines.insert(0,'用「'+first+'」查無，改用「'+kw+'」查：')
        for c in rows:
            lines.append('• '+str(c.get('couCNa') or '')+'｜'+str(c.get('tchCNa') or '')+'｜'+_credit_text(c.get('credit')))
        return dict(text='\n'.join(lines),data=data)
    if k in {'leave','leaves','請假','缺曠'}:
        lst,err=_run_sis(config,['leave','list','--json'],run=run)
        if err:return err
        stat,err2=_run_sis(config,['leave','stat','--json'],run=run)
        lines=['🗓️ 請假紀錄與統計']
        if not err2 and isinstance(stat,dict):
            lines.append('本學期請假總計：'+str(stat.get('sumLeaveSect',0))+' 節（已核准 '+str(stat.get('sumLeaveSectYes',0))+'／未核准 '+str(stat.get('sumLeaveSectNo',0))+'）')
        rows=(lst.get('result') or [])[:8]
        if not rows:lines.append('本學期目前無請假紀錄。')
        for r in rows:
            lines.append('• #'+str(r.get('leaveApplySn',''))+' '+str(r.get('leaveNa',''))+'｜'+str(r.get('beginDate',''))+'（'+str(r.get('totalSect',''))+'節）｜'+str(r.get('applyStatusNa','')))
        return dict(text='\n'.join(lines),leaves=lst,stat=stat if not err2 else None)
    return dict(error='unknown_sis_kind',text='請指定要查詢的項目：registration（註冊狀況）、courses（開課／通識）、leave（請假紀錄與統計）。')


LEAVE_DRAFT_NOTE='⚠️ 目前為假單暫存草稿，尚未正式送出（輔大網頁不顯示未送出的暫存草稿）。請核對上述日期、節次與已勾選課程；若正確，直接回覆「確認送出」我就幫你正式送審。'


def leave_draft(config,workflow,*,leave_type='病假',begin_date='',end_date='',begin_section='',end_section='',reason='',paths=None,roots=(),run=None):
    """Create a leave draft in FJU SIS (never confirms/submits automatically)."""
    sys.path.insert(0,str(Path(__file__).parent))
    import vision
    if not (begin_date and begin_section and end_section and str(reason or '').strip()):
        return dict(error='missing_fields',text='建立請假草稿需要：開始日期（YYYY-MM-DD）、開始節次或時間、結束節次或時間，以及請假事由。')
    end_date=end_date or begin_date
    clean_paths=[p for p in (paths or []) if p]
    bad=[p for p in clean_paths if not vision.allowed(p,roots) and not allowed_file(p,roots)]
    if bad:
        return dict(error='file_not_allowed',text='只能附上本人剛傳給機器人的證明照片或檔案：'+'、'.join(Path(p).name for p in bad))
    args=['leave','draft','--type',str(leave_type or '病假'),
          '--begin-date',str(begin_date),'--end-date',str(end_date),
          '--begin-section',str(begin_section),'--end-section',str(end_section),
          '--reason',str(reason).strip(),'--json']
    for p in clean_paths:args+=['--file',str(p)]
    payload,err=_run_sis(config,args,run=run)
    if err:return err
    b_lbl=payload.get('beginSectLabel') or begin_section
    e_lbl=payload.get('endSectLabel') or end_section
    names='、'.join(payload.get('selected_course_names') or [])
    course_info=str(payload.get('selected_courses',0))+' 堂'+('（'+names+'）' if names else '')
    lines=[
        '✅ 已建立請假暫存草稿 #'+str(payload.get('leaveApplySn',''))+'（'+str(payload.get('leave_type',leave_type))+'，'+str(begin_date)+' '+str(b_lbl)+'–'+str(e_lbl)+'）',
        '已勾選課程：'+course_info+'｜佐證附件：'+str(payload.get('attachments',0))+' 份',
        LEAVE_DRAFT_NOTE,
    ]
    return dict(text='\n'.join(lines),draft=payload,submitted=False)


def leave_confirm(config,workflow,sn,*,run=None):
    """Explicitly confirm and submit a previously created leave draft after owner approval."""
    sn_raw=str(sn or '').strip()
    if not re.fullmatch(r'\d+',sn_raw):
        return dict(error='invalid_sn',text='假單編號必須是純數字（例如 302352），未送出。')
    payload,err=_run_sis(config,['leave','confirm',sn_raw,'--yes','--json'],run=run)
    if err:return err
    if payload.get('confirmed') is not True:
        return dict(error='unconfirmed',text='⚠️ 學校端回傳的送出結果未確認，請到請假列表核對：\nhttps://sis.fju.edu.tw/#/leave/leaveList',confirmed=False,sn=int(sn_raw),result=payload)
    return dict(
        text='✅ 假單 #'+sn_raw+' 已正式送出審核！現在點開請假列表就能看到進度：\nhttps://sis.fju.edu.tw/#/leave/leaveList',
        confirmed=True,sn=int(sn_raw),result=payload,
    )


GMAIL_DRAFT_NOTE='⚠️ 已存入你的 Gmail 草稿匣，還沒寄出：請打開 Gmail「草稿」確認收件人、內文與附件後再自行按傳送。'


def _pack_attachment_batches(paths,max_bytes=18*1024*1024):
    if not paths:return [[]]
    batches,current,total=[],[],0
    for p in paths:
        size=Path(p).stat().st_size
        if size>max_bytes:return None
        if current and total+size>max_bytes:
            batches.append(current);current,total=[p],size
        else:current.append(p);total+=size
    if current:batches.append(current)
    return batches


def mail_draft(config,workflow,*,to='',subject='',body='',paths=None,roots=(),run=None):
    """Create real draft(s) in Gmail Drafts (never sends). Automatically splits attachments if >18 MB."""
    import subprocess
    mailbox=str(config.get('mailbox') or '').strip()
    py=str(config.get('mail_python') or '').strip()
    if not mailbox or not py or 'path/to' in mailbox:
        return dict(error='mail_not_configured',text='尚未設定本機 Gmail 連接器（config.json 的 mailbox / mail_python），無法寫入 Gmail 草稿匣。')
    to=str(to or '').strip()
    if not re.fullmatch(r'[^@\s<>]+@[^@\s<>]+',to):
        return dict(error='invalid_recipient',text='請提供有效的收件人 Email 地址，再存入 Gmail 草稿匣。')
    state_root=Path(config.get('state_dir') or workflow.root)
    allowed_roots=list(roots)+[state_root/'transcripts',state_root/'enrollment',state_root/'attachments']
    clean_paths=[p for p in (paths or []) if p]
    bad=[p for p in clean_paths if not allowed_file(p,allowed_roots)]
    if bad:
        return dict(error='file_not_allowed',text='只能附上本機學業檔案（成績單、在學證明、課程附件或剛傳的檔案）：'+'、'.join(Path(p).name for p in bad))
    merged_note=''
    if len(clean_paths)>1 and all(Path(p).suffix.lower()=='.pdf' for p in clean_paths) and sum(Path(p).stat().st_size for p in clean_paths)>18*1024*1024:
        import mail_draft as md
        orig_mb=round(sum(Path(p).stat().st_size for p in clean_paths)/(1024*1024),1)
        mname=('歷年數位成績單_合併' if any('成績單' in Path(p).name for p in clean_paths) else '合併附件_')+str(len(clean_paths))+'份.pdf'
        target=state_root/'transcripts'/mname
        merged=md.merge_pdfs([Path(p) for p in clean_paths],target)
        if not merged and run is None:
            # Hermes venv may lack PyMuPDF while mail_python has it; delegate merge to mail_python.
            mcode=('import pathlib, sys; sys.path.insert(0, sys.argv[1]); import mail_draft as md; '
                   'out=md.merge_pdfs([pathlib.Path(x) for x in sys.argv[3:]], pathlib.Path(sys.argv[2])); '
                   'print(str(out) if out else "")')
            try:
                done=subprocess.run([py,'-X','utf8','-c',mcode,str(Path(__file__).parent),str(target)]+clean_paths,
                    capture_output=True,timeout=60,env=cli_env(),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                if done.returncode==0 and target.is_file() and target.stat().st_size>0:merged=target
            except Exception:pass
        if merged and merged.stat().st_size<=18*1024*1024:
            new_mb=round(merged.stat().st_size/(1024*1024),1)
            merged_note='（已將 '+str(len(clean_paths))+' 份 PDF 無損合併壓縮為 1 份：'+str(orig_mb)+' MB → '+str(new_mb)+' MB）'
            clean_paths=[str(merged)]
    batches=_pack_attachment_batches(clean_paths)
    if batches is None:
        return dict(error='single_file_too_large',text='單一附件超過 18 MB（編碼後超過 Gmail 25 MB 上限），無法存入 Gmail 草稿。')
    script=Path(__file__).with_name('mail_draft.py')
    runner=run or (lambda payload:subprocess.run([py,'-X','utf8',str(script)],input=json.dumps(payload,ensure_ascii=False).encode('utf-8'),
        capture_output=True,timeout=180,env=cli_env(),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
    created=[]
    for idx,batch in enumerate(batches,1):
        sub=(subject or '學業信件')+(f' ({idx}/{len(batches)})' if len(batches)>1 else '')
        req={'mailbox':mailbox,'to':to,'subject':sub,'body':body or '','attachments':batch}
        try:
            done=runner(req)
            out=done.stdout.decode('utf-8','replace') if isinstance(done.stdout,bytes) else str(done.stdout or '')
            res=json.loads(out.strip().splitlines()[-1])
        except Exception as exc:
            res={'ok':False,'error':type(exc).__name__,'message':str(exc)[:180]}
        if not res.get('ok'):
            return dict(error=res.get('error') or 'draft_failed',text='❌ 寫入 Gmail 草稿匣失敗：'+str(res.get('message') or res.get('error')),created=created)
        created.append(res)
    lines=['✅ 已實際存入你的 Gmail 草稿匣（共 '+str(len(created))+' 封草稿）']
    if merged_note:lines.append(merged_note)
    elif len(created)>1:
        lines.append('（因附件總大小超過 Gmail 單封 25 MB 上限，已自動拆成 '+str(len(created))+' 封草稿）')
    for c in created:
        names='、'.join(a['name'] for a in (c.get('attachments') or [])) or '無附件'
        lines.append('• 收件人：'+c['to']+'｜主旨：'+c['subject']+'｜附件：'+names)
    lines.append(GMAIL_DRAFT_NOTE)
    return dict(text='\n'.join(lines),drafts=created,sent=False)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser()
    parser.add_argument('--config');parser.add_argument('--days',type=int,default=14);parser.add_argument('--json',action='store_true')
    args=parser.parse_args()
    sys.path.insert(0,str(Path(__file__).parent))
    from academic import load
    config,workflow=load(args.config)
    result=build(config,workflow,days=args.days)
    print(json.dumps(result,ensure_ascii=False,indent=1) if args.json else result['text'])


if __name__=='__main__':main()
