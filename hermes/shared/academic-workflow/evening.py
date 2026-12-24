"""The evening before: what tomorrow looks like, so the student does not have to ask.

Exams first (when and where), then classes, then what is due. Says "放假" or "停課" when the school calendar
does, and says "未確認" for a class in exam week that nobody announced. A day with nothing in it gets no message.
"""
from datetime import datetime,timedelta
import focus

UNSURE={'exam_period':'考試週，有沒有課未確認','flexible_learning_period':'彈性週，要不要到校未確認'}


def _covers(event,day):return event['start_date']<=day.isoformat()<=event['end_date']


def plan(rows,calendar,clock):
    """dict(day, exams, classes, due, off) for tomorrow. rows: focus.tidy output; calendar: brief.calendar output."""
    day=clock.date()+timedelta(days=1)
    open_rows=[x for x in focus.visible(rows,clock) if x.get('due_at') and focus.due_day(x)==day]
    open_rows.sort(key=focus.starts)
    exams=[x for x in open_rows if x['exam']];due=[x for x in open_rows if not x['exam']]
    events=[e for e in calendar.get('events') or [] if _covers(e,day)]
    off=next((e for e in events if e['type']=='school_holiday' and not e.get('start_time')),None) or \
        next((e for e in events if e['type']=='class_suspension' and not e.get('start_time')),None)
    partly=[e for e in events if e['type']=='class_suspension' and e.get('start_time')]
    unsure=next((UNSURE[e['type']] for e in events if e['type'] in UNSURE),'')
    tested={focus.course_key(x.get('course')) for x in exams}
    classes=[];missed=[]
    for slot in calendar.get('courses') or []:
        # The timetable already leaves out holidays; a class that would have met is what makes a day off news.
        if off and focus.meets(slot,day,exceptions=False):missed.append(slot)
        if off or not focus.meets(slot,day):continue
        if focus.course_key(slot['name']) in tested:continue
        begin,_,end=slot.get('time','').partition('–')
        cut=next((e for e in partly if begin and e['start_time']<end and begin<e['end_time']),None)
        classes.append(dict(slot,note='停課：'+cut['name'] if cut else unsure,cancelled=bool(cut)))
    return dict(day=day,exams=exams,classes=classes,due=due,off=off['name'] if off and missed else '',calendar_error=calendar.get('error',''))


def worth_sending(p):return bool(p['exams'] or p['classes'] or p['due'] or p['off'])


def header(p):
    return '🌙 明天 '+p['day'].strftime('%m/%d')+'（'+focus.WEEKDAY[p['day'].weekday()]+'）'


def _exam_time(x):
    if x.get('all_day'):return '時間沒公告'
    return focus.local(x['due_at']).strftime('%H:%M')


def _doubt(x):
    return '（日期矛盾，待核對）' if x.get('deadline_conflicts') else '（待核對）' if x.get('confidence')=='needs_check' else ''


def _until(x):
    if x.get('all_day'):return '明天，沒寫幾點'
    hhmm=focus.local(x['due_at']).strftime('%H:%M')
    return ('24:00' if hhmm=='00:00' else hhmm)+' 截止'


def message(p,label,short_course):
    lines=[header(p)]
    if p['off']:lines.append('🎉 '+p['off']+'，不用上課')
    if p['exams']:
        lines.append('📝 考試')
        for x in p['exams']:
            lines+=['• '+label(x),'  '+_exam_time(x)+_doubt(x)]
            if focus.place_text(x):lines.append('  📍 '+focus.place_text(x))
    if p['classes']:
        lines.append('🏫 上課')
        for c in p['classes']:
            lines+=['• '+c['time'].partition('–')[0]+' '+short_course(c['name']),'  '+(c['note'] or '📍 '+(c.get('location') or '教室未確認'))]
    if p['due']:
        lines.append('📌 明天截止')
        for x in p['due']:lines+=['• '+label(x),'  '+_until(x)+_doubt(x)]
    if p['calendar_error']:lines.append('ℹ️ 課表讀不到，有沒有課未確認')
    return lines


def caption(p,label,short_course):
    """The line shown in the phone's notification: the first thing tomorrow."""
    parts=[]
    if p['off']:parts.append(p['off']+'，不用上課')
    if p['exams']:
        x=p['exams'][0];where='，'.join(t for t in (focus.place_text(x),_doubt(x).strip('（）')) if t)
        parts.append(('考試 '+str(len(p['exams']))+' 場，最早 ' if len(p['exams'])>1 else '考試 ')+_exam_time(x)+' '+label(x)+('（'+where+'）' if where else ''))
    sure=[c for c in p['classes'] if not c['note']]
    if sure:parts.append(('有 '+str(len(sure))+' 堂課，' if len(sure)>1 else '')+sure[0]['time'].partition('–')[0]+' '+short_course(sure[0]['name'])+(' '+sure[0]['location'] if sure[0].get('location') else ''))
    elif p['classes']:
        notes=list(dict.fromkeys(c['note'] for c in p['classes']));cancelled={bool(c['cancelled']) for c in p['classes']}
        parts.append('平常有 '+str(len(p['classes']))+' 堂課，'+(notes[0] if len(notes)==1 else '有的停課、有的未確認' if len(cancelled)==2
            else '全部停課' if True in cancelled else '有沒有課未確認'))
    if p['due']:parts.append(str(len(p['due']))+' 項明天截止')
    return header(p)+'\n'+'\n'.join('• '+x for x in parts)


def card(p,clock,due_parts,short_course):
    sections=[]
    if p['exams']:
        items=[]
        for x in p['exams']:
            row=due_parts(x);row.update(due_text=_exam_time(x),countdown='',kind='urgent');items.append(row)
        sections.append(dict(kind='urgent',label='考試',items=items))
    if p['classes']:
        sections.append(dict(kind='upcoming',label='上課',items=[dict(course=c['time'],title=short_course(c['name']),
            due_text=c['note'],place='' if c['cancelled'] else (('平常 ' if c['note'] and c.get('location') else '')+(c.get('location') or '教室未確認')),countdown='',
            tentative=bool(c['note']) and not c['cancelled'],tentative_label='未確認',conflict=False,kind='later' if c['cancelled'] else 'upcoming') for c in p['classes']]))
    if p['due']:
        items=[]
        for x in p['due']:
            row=due_parts(x);row.update(due_text=_until(x),countdown='',kind='urgent');items.append(row)
        sections.append(dict(kind='urgent',label='明天截止',items=items))
    notes=[]
    if p['off']:notes.append('🎉 '+p['off']+'，不用上課')
    if any(x.get('confidence')=='needs_check' for x in p['exams']+p['due']):notes.append('＊標記「待核對」的日期由公告推導，請以原公告為準')
    if p['calendar_error']:notes.append('ℹ️ 課表讀不到，有沒有課未確認')
    bits=[(len(p['exams']),'場考試'),(len([c for c in p['classes'] if not c['cancelled']]),'堂課'),(len(p['due']),'項截止')]
    return dict(title=header(p),subtitle='、'.join(str(n)+' '+t for n,t in bits if n),date_label=clock.strftime('%m/%d %H:%M'),
        tone='urgent' if p['exams'] else 'default',sections=sections,empty_text=(p['off']+'，不用上課') if p['off'] else '明天沒有安排',notes=notes if sections else [n for n in notes if '不用上課' not in n],footer_hint='')
