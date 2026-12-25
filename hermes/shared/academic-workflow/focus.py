"""What an agenda item means to the student: is it an exam, on which day, where, and which notices are the same thing.

12/18 and 12/21: two final exams were announced only in course announcements and no reminder ever went out.
The first had a date without a time (stored as 00:00, shown as "the day before, 24:00", gone on the day
itself), the second had its date only in the title. 12/24: four of the five lines on the daily card were the
same exam (three announcements and a mail copy), and none said which room although every notice did.

Pure functions on agenda rows; the publisher, the brief and the overview all show the same result.
"""
from datetime import date,datetime,timedelta,timezone
import hashlib
import json
import re
import unicodedata

TAIPEI=timezone(timedelta(hours=8))
WEEKDAY='一二三四五六日'
NOTICE={'announcement','email','forum','material','manual'}

EXAM_WORD=r'期末考|期中考|期初考|小考|隨堂考|會考|筆試|考試|測驗'
EXAM=re.compile(EXAM_WORD)
# A title that is about an exam but is not one to attend: results, answers, leave, registration.
NOT_ATTENDING=re.compile(r'成績|分數|解答|答案|檢討|講評|評分|評量|請假|報名|考古題')
ATTEND=re.compile(r'(?:參加|應考|應試)[^。；;，,]{0,30}?(?:'+EXAM_WORD+r')|(?:'+EXAM_WORD+r')[^。；;]{0,40}?(?:應考|應試)')
MIDNIGHT=re.compile(r'24\s*[:：]\s*00|(?<!\d)0{1,2}\s*[:：]\s*00|24\s*時|零時|午夜|凌晨|半夜')
DATE=re.compile(r'(?<![\d/.])(?:(20\d\d|1[01]\d)[./年-])?(\d{1,2})([/.月])(\d{1,2})日?(?!\d|[./]\d)\s*(?:[（(](?:星期|週)?([一二三四五六日天])[）)])?')
# "期末考佔 1/3": a share of the grade, not the 3rd of January.
SHARE=re.compile(r'(?:佔|占|比例|比重|權重)[^，。,\s]{0,4}\s*$')
TODAY=re.compile(r'今天|今日|本日|當日')
# 輔大 rooms look like ES805 or ES1017; a building plus number ("積健樓106") also counts.
ROOM=re.compile(r'(?<![A-Za-z0-9])[A-Z]{2}\d{3,4}(?![0-9A-Za-z])|[\u4e00-\u9fff]{2,4}樓\s?[A-Z]{0,2}\d{3,4}')
MAIL_COPY=re.compile(r'^\s*\[公告\]\s*【(.+?)】\s*(.+)$',re.S)


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def local(raw):
    dt=raw if isinstance(raw,datetime) else datetime.fromisoformat(str(raw).replace('Z','+00:00'))
    return dt.replace(tzinfo=TAIPEI) if dt.tzinfo is None else dt.astimezone(TAIPEI)


def course_key(name):
    return re.sub(r'\s','',str(name or '')).replace('（','(').replace('）',')').lower()


def source_text(item):
    return str(item.get('title') or '')+'\n'+str(item.get('description') or '')


def split_mail_copy(item):
    """(course, title) of a TronClass notification mail "[公告]【課名】標題"; otherwise the item's own."""
    found=MAIL_COPY.match(str(item.get('title') or '')) if item.get('kind')=='email' and not item.get('course') else None
    if found:return found.group(1).strip(),re.sub(r'\s+',' ',found.group(2)).strip()
    return item.get('course') or '',item.get('title') or ''


def is_exam(item):
    if item.get('kind')=='exam':return True
    if item.get('kind') not in NOTICE:return False
    title=split_mail_copy(item)[1]
    if ATTEND.search(str(item.get('action') or '')):return True
    return bool(EXAM.search(title)) and not NOT_ATTENDING.search(title)


def exam_name(item):
    """期末考 time-and-room notice, third edition -> 期末考. A native exam keeps the teacher's own title."""
    if item.get('kind')=='exam':return ''
    for text in (split_mail_copy(item)[1],item.get('action'),item.get('description')):
        found=EXAM.search(str(text or ''))
        if found:return found.group(0)
    return ''


def _title_day(item):
    """The single date an exam notice gives in its title (or, failing that, its text), as (date, quote)."""
    if not item.get('published_at'):return None
    try:published=local(item['published_at']).date()
    except ValueError:return None
    # In the text only a sentence about the exam counts; another date there may be some other deadline.
    exam_lines=' '.join(s for s in re.split(r'[。；;！!\n]',str(item.get('description') or '')) if EXAM.search(s))
    for text in (split_mail_copy(item)[1],exam_lines):
        found={}
        for m in DATE.finditer(text):
            written,month,mark,number,weekday=m.groups()
            # "期末考 1.5 小時", "範圍 1.2 節": a point alone is a decimal, not a date.
            bare=not written and not weekday
            if bare and (mark=='.' or mark=='/' and not m.group(0).rstrip().endswith('日') and SHARE.search(text[:m.start()])):continue
            years=(int(written)+(1911 if int(written)<1000 else 0),) if written else (published.year,published.year+1)
            for year in years:
                try:day=date(year,int(month),int(number))
                except ValueError:continue
                if not -1<=(day-published).days<=60:continue
                # "12/21(一)" whose weekday does not match is a typo or another year: do not guess.
                if weekday and WEEKDAY[day.weekday()]!=weekday.replace('天','日'):continue
                found.setdefault(day,m.group(0).strip())
        if len(found)==1:
            day,quote=next(iter(found.items()))
            # The day it was posted is usually just the post's own date.
            if day<=published and not TODAY.search(source_text(item)):return None
            return day,quote
        if found:return None
    return None


# "每週五" comes back every week, so it names no last day; 原則上週五 and 線上週三 are not last week.
# 如下週五 and 以下週五為準 are next week (read as this week they ended a task early), 線下下週五 too; 以下週期 is no week.
RELATIVE=re.compile(r'(?<!每)(?<!每個)(?:(今天|今日|本日|明天|明日|後天)|((?<![線底])下下?|(?<![早晚線堂則本以加馬際實路])上上?|本|這)?個?(?:[週周](?!期(?![中末限]))|星期|禮拜)([一二三四五六日天])?)')
AHEAD={'明天':1,'明日':1,'後天':2}


def day_in(quote,written):
    """The last calendar day a quoted phrase names, read on the day it was written; None when it names none.

    Dates are worked out here, not by the model: it called "本週五" over on the Thursday before."""
    quote=unicodedata.normalize('NFKC',str(quote or ''));days=[]
    for m in DATE.finditer(quote):
        year,month,mark,number,weekday=m.groups()
        if mark=='.' and not year and not weekday:continue
        for value in ((int(year)+(1911 if int(year)<1000 else 0),) if year else (written.year,written.year+1)):
            try:day=date(value,int(month),int(number))
            except ValueError:continue
            if not year and not -1<=(day-written).days<=200:continue
            if weekday and WEEKDAY[day.weekday()]!=weekday.replace('天','日'):continue
            days.append(day)
    if days or DATE.search(quote):return max(days,default=None)
    monday=written-timedelta(days=written.weekday())
    for m in RELATIVE.finditer(quote):
        word,week,weekday=m.groups()
        if word:days.append(written+timedelta(days=AHEAD.get(word,0)));continue
        if not week and not weekday:continue
        day=monday+timedelta(days=7*{'下':1,'下下':2,'上':-1,'上上':-2}.get(week,0)+(WEEKDAY.index(weekday.replace('天','日')) if weekday else 6))
        days.append(day+timedelta(days=7) if not week and day<written else day)
    return max(days,default=None)


def same_topic(one,other,course=''):
    """Whether two titles of a course name the same thing: 趣味賽報名連結 and 全系趣味賽規程, not two 上課公告."""
    def core(text):
        text=unicodedata.normalize('NFKC',str(text or '')).replace(str(course or '\n'),' ')
        # 海文課 for 海洋文化 is the course's own nickname, not a topic: it tied two unrelated notices together.
        own=''.join(set(re.findall(r'[\u4e00-\u9fff]',str(course or ''))))
        if own:text=re.sub('['+own+']{1,3}課',' ',text)
        return re.sub(r'上課|公告|通知|提醒|須知|說明|時間|地點|注意|事項|報名|期[中末]|考試|作業|[^\u4e00-\u9fffA-Za-z]',' ',text)
    one,other=core(one),core(other)
    return any(' ' not in one[n:n+3] and one[n:n+3] in other for n in range(len(one)-2))


def normalize(item):
    """A date without a time means that whole day. Changes the row in place.

    Only dates read out of text: TronClass itself writes "end of 12/01" as 12/02 00:00, and that stays."""
    if item.get('due_at'):
        due=local(item['due_at'])
        if item.get('confidence')=='needs_check' and due.strftime('%H:%M')=='00:00' and not MIDNIGHT.search(str(item.get('due_quote') or '')):
            item['due_at']=due.replace(hour=23,minute=59,second=0,microsecond=0).isoformat();item['all_day']=True
    elif is_exam(item) and item.get('kind')!='exam':
        found=_title_day(item)
        if found:
            day,quote=found
            item.update(due_at=datetime(day.year,day.month,day.day,23,59,tzinfo=TAIPEI).isoformat(),all_day=True,
                due_quote=quote,confidence='needs_check')
    return item


def due_day(item):
    """The calendar day an item is due; 00:00 is the end of the day before."""
    due=local(item['due_at'])
    return (due-timedelta(minutes=1) if due.strftime('%H:%M')=='00:00' else due).date()


def same_deadline(item,annotation):
    """Whether a related notice's date agrees with the item's own; "12/14" without a time agrees with 12/14 15:40."""
    other=normalize(dict(annotation,confidence='needs_check',kind=item.get('kind')))
    if not item.get('due_at') or not other.get('due_at'):return False
    if other.get('all_day') or item.get('all_day'):return due_day(other)==due_day(item)
    return local(other['due_at'])==local(item['due_at'])


def exam_id(item):
    """One id for every notice of the same exam. It includes the time, so a moved exam is a new one."""
    course=course_key(split_mail_copy(item)[0])
    if not (course and item.get('due_at') and is_exam(item)):return ''
    return 'exam:'+_digest([course,due_day(item).isoformat() if item.get('all_day') else local(item['due_at']).isoformat()])[:24]


def place(item):
    """Where to go, only as written in the notice itself."""
    text=source_text(item)
    given=str(item.get('place') or '').strip()
    if given and given in text:return given
    def rooms(value):return list(dict.fromkeys(re.sub(r'\s','',m.group(0)) for m in ROOM.finditer(str(value or ''))))
    # The quoted line is this course's own; the same notice often lists other classes' rooms as well.
    found=rooms(item.get('due_quote'))
    if not found:
        squeezed=re.sub(r'\s','',text)
        found=[r for r in rooms(item.get('action')) if r in squeezed]
    if not found:
        only=rooms(text)
        found=only if len(only)==1 else []
    return '、'.join(found[:4])


def starts(item):
    """When the student has to be there or be done: the class time for an exam day without a stated time."""
    if item.get('class_start'):return local(item['class_start'])
    due=local(item['due_at'])
    if item.get('all_day') and item.get('exam'):return due.replace(hour=9,minute=0)
    return due


def _slot(slots,course,day):
    """The timetable row of that course on that day, or None."""
    for s in slots or ():
        if course_key(s.get('name'))!=course_key(course) or not meets(s,day):continue
        return s
    return None


def meets(slot,day,exceptions=True):
    """Whether a weekly class takes place on that date (weekday, semester range, listed exceptions)."""
    iso=day.isoformat()
    return (slot.get('day')=='週'+WEEKDAY[day.weekday()] and (not slot.get('from') or slot['from']<=iso)
        and (not slot.get('until') or iso<=slot['until']) and not (exceptions and iso in (slot.get('except') or ())))


def _published(item):
    try:return local(item['published_at']).timestamp()
    except (KeyError,TypeError,ValueError):return 0.0


def _shown_title(text):
    return re.sub(r'\s','',str(text or '')).lower()


def _groups(rows):
    groups={};order=[]
    def put(key,row):
        if key not in groups:groups[key]=[];order.append(key)
        groups[key].append(row)
    exams={}
    for row in rows:
        if row['exam'] and row.get('due_at') and course_key(row.get('course')):
            exams.setdefault((course_key(row['course']),due_day(row)),[]).append(row)
    exam_key={}
    for (course,day),members in exams.items():
        times=sorted({local(x['due_at']) for x in members if not x.get('all_day')})
        for x in members:
            # "12/18" next to "12/18 10:10" is the same exam; two different times are two exams.
            when=times[0] if x.get('all_day') and times else local(x['due_at'])
            exam_key[x['key']]=('exam',course,when.isoformat())
    posts=[x for x in rows if x.get('kind')=='announcement' and x['key'] not in exam_key]
    for row in rows:
        if row['key'] in exam_key:put(exam_key[row['key']],row);continue
        if row.get('kind')=='email' and course_key(row.get('course')):
            # The mail copy of an announcement: same course, same title, posted within two days.
            twin=next((p for p in posts if course_key(p.get('course'))==course_key(row['course'])
                and _shown_title(p.get('title'))==_shown_title(row.get('title')) and abs(_published(p)-_published(row))<=172800),None)
            if twin:put(('one',twin['key']),row);continue
        put(('one',row['key']),row)
    return [groups[k] for k in order]


def _over(row):return row.get('human_complete') or row.get('human_state') in {'closed','past_exam','completed'}


def tidy(items,*,slots=None,now=None):
    """Agenda rows with every notice of the same exam (and mail copies) merged into one row.

    Added fields: exam, place, keys (all merged item keys), notices, id (stable across new notices),
    and for an exam day without a stated time class_start/class_time/usual_place from the timetable."""
    clock=local(now) if now else datetime.now(TAIPEI)
    rows=[]
    for n,item in enumerate(items):
        course,title=split_mail_copy(item)
        rows.append(dict(item,key=item.get('key') or 'row:'+str(n),course=course,title=title,exam=is_exam(item),place=place(item) if is_exam(item) else ''))
    result=[]
    for group in _groups(rows):
        marked=next((x for x in group if x.get('owner_mark') in {'done','ignored'}),None)
        # TronClass's own exam entry decides (also that the exam is over or done), then an open notice, one with a
        # time, a record over its mail copy, the newest.
        best=sorted(group,key=lambda x:(x.get('kind')!='exam',bool(_over(x)),bool(x.get('all_day')),x.get('kind')=='email',-_published(x)))[0]
        row=dict(best)
        if marked:row.update({k:marked.get(k) for k in ('owner_mark','human_complete','human_state','next_action')})
        newest=sorted(group,key=lambda x:-_published(x))
        row['place']=next((x['place'] for x in newest if x.get('place')),'')
        row['snooze_until']=max((x['snooze_until'] for x in group if x.get('snooze_until')),default=None)
        row['keys']=[x['key'] for x in group];row['notices']=len(group)
        conflicts=sorted({c for x in group for c in x.get('deadline_conflicts') or ()})
        if conflicts:row['deadline_conflicts']=conflicts
        if row['exam'] and row.get('due_at'):
            name=exam_name(row)
            if name:row['title']=name
            row['id']=exam_id(row) or row['key']
            slot=_slot(slots,row['course'],due_day(row))
            if slot:
                row['usual_place']=slot.get('location') or ''
                if row.get('all_day') and slot.get('time'):
                    begin,_,end=slot['time'].partition('–');day=due_day(row).isoformat()
                    row.update(class_time=slot['time'],class_start=local(day+'T'+begin+':00+08:00').isoformat())
                    if end and local(day+'T'+end+':00+08:00')<clock and not _over(row):row['human_state']='past_exam'
        else:row['id']=row['key']
        result.append(row)
    return result


def visible(rows,clock):
    """What still needs the student: not done, not dismissed, not long past."""
    return [x for x in rows if not _over(x) and not (x.get('human_state')=='overdue'
        and (x.get('confidence')=='needs_check' or x.get('due_at') and local(x['due_at'])<clock-timedelta(days=7)))]


def day_label(day,clock):
    today=clock.date()
    return '今天' if day==today else '明天' if day==today+timedelta(days=1) else day.strftime('%m/%d')+'（'+WEEKDAY[day.weekday()]+'）'


def when_text(item,clock):
    """今天 15:40 / 12/28（一）09:10 / 明天，時間沒公告 / 12/15（二）24:00."""
    due=local(item['due_at']);label=day_label(due_day(item),clock)
    if item.get('all_day'):return label+('，時間沒公告' if item.get('exam') else '')
    hhmm=due.strftime('%H:%M')
    return label+('' if label.endswith('）') else ' ')+('24:00' if hhmm=='00:00' else hhmm)


def place_text(item):
    """ES805、ES806, or the usual classroom when the notice names none (said as such)."""
    if not item.get('exam'):return ''
    if item.get('place'):return item['place']
    usual=item.get('usual_place') or ''
    if item.get('class_time'):return '平常 '+item['class_time']+('・'+usual if usual else '')
    return '沒寫地點（平常：'+usual+'）' if usual else ''
