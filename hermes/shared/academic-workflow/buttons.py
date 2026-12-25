"""「做完了」「不用管」「晚點提醒」 under the academic messages.

The scheduler sends a card with a keyboard; the gateway's plugin receives the tap (Hermes checks first that
the owner pressed it) and calls press(). A tap only changes our own list of marks: nothing is submitted,
read or ticked in TronClass.

Button data is "acad:<card>:<action>[:<item>[:<time>]]", well under Telegram's 64 bytes. What a card listed is
stored under "keyboard:<card>", so a button keeps meaning the same item after the agenda changes.
"""
from datetime import datetime,timedelta
from uuid import uuid4
import focus

PREFIX='acad'
KEEP_DAYS=45
VERB={'d':('done','✅ 做完了'),'x':('ignored','🙅 不用管'),'s':('later','⏰ 晚點提醒')}
SAID={'done':'做完了','ignored':'不用管','later':'晚點提醒'}
LATER=(('3h','3 小時後'),('pm','今晚 8 點'),('am','明早 8 點'))


def store(workflow,rows,label,*,now):
    """Remember what a card lists and return its id; '' when nothing on it can be marked."""
    # An exam is marked by course and time, never by notice: when the teacher edits the same notice to a new
    # time, the exam has to come back.
    items=[dict(label=label(x),ids=[x['id']] if x['id'].startswith('exam:') else list(dict.fromkeys(x['keys']+[x['id']])),due_at=x.get('due_at'),starts=x.get('class_start') or x.get('due_at')) for x in rows][:8]
    if not items:return ''
    limit=(datetime.fromisoformat(now)-timedelta(days=KEEP_DAYS)).isoformat()
    for key,old in workflow.meta_items('keyboard:').items():
        if str(old.get('at') or '')<limit:workflow.delete_meta(key)
    card=uuid4().hex[:10]
    workflow.set_meta('keyboard:'+card,dict(at=now,items=items))
    return card


def _button(text,*parts):return dict(text=text,callback_data=':'.join((PREFIX,)+tuple(map(str,parts))))


def _open(record):return [(n,x) for n,x in enumerate(record['items']) if x.get('state') not in {'done','ignored'}]


def keyboard(card,record,view='',choice=None,clock=None):
    """Telegram inline keyboard for one card: the three buttons, "which one?", or "when?" (only times still possible)."""
    items=_open(record);rows=[]
    if view in VERB and view!='s' or view=='s' and choice is None:
        rows=[[_button(x['label'],card,view,n)] for n,x in items]+[[_button('‹ 返回',card,'b')]]
    elif view=='s':
        times=[(code,text) for code,text in LATER if not clock or remind_at(code,clock,record['items'][choice])]
        rows=([[_button(text,card,'s',choice,code) for code,text in times]] if times else [])+[[_button('‹ 返回',card,'b')]]
    else:
        if items:rows.append([_button(text,card,verb) for verb,(_,text) in VERB.items()])
        rows+=[[_button('↩️ 復原：'+x['label']+' '+SAID[x['state']],card,'u',n)] for n,x in enumerate(record['items']) if x.get('state')]
    return dict(inline_keyboard=rows)


def remind_at(code,clock,item):
    """When to remind again: never at night, and never after the thing itself."""
    if code=='3h':at=clock+timedelta(hours=3)
    elif code=='pm':at=clock.replace(hour=20,minute=0,second=0,microsecond=0)
    elif code=='am':at=(clock+timedelta(days=0 if clock.hour<7 else 1)).replace(hour=8,minute=0,second=0,microsecond=0)
    else:raise ValueError('Unsupported time')
    if at<=clock or at.hour>=23 or at.hour<7:return None
    raw=item.get('starts')
    return None if raw and at>=focus.local(raw) else at


def press(workflow,payload,*,now):
    """(text shown on the phone, new keyboard or None) for one tap."""
    clock=datetime.fromisoformat(now)
    parts=str(payload or '').split(':')
    card,action=(parts+['',''])[:2]
    name='keyboard:'+card
    record=workflow.get_meta(name) if card.isalnum() else None
    if not record:return '這則訊息太舊了，傳「最近有什麼事」給我看最新的。',None
    if action=='b':return '',keyboard(card,record)
    if action not in {'d','x','s','u'}:return '看不懂這個按鈕，請用最新的訊息。',None
    items=record['items'];left=_open(record)
    if len(parts)>2:
        n=int(parts[2]) if parts[2].isdigit() else -1
        if not 0<=n<len(items):return '找不到這一項，請用最新的訊息。',keyboard(card,record)
    elif len(left)==1 and action!='u':n=left[0][0]
    elif not left:return '這則訊息的項目都處理完了。',keyboard(card,record)
    else:return '是哪一項？',keyboard(card,record,action)
    item=items[n];label=item['label']
    if action=='u':
        workflow.mark(item['ids'],None,now=now);item.pop('state',None);text='↩️ 改回來了：'+label
    elif action=='s':
        code=parts[3] if len(parts)>3 else ''
        choices=keyboard(card,record,'s',n,clock)
        if len(choices['inline_keyboard'])==1:return '快到了，來不及晚點再提醒。',keyboard(card,record)
        if not code:return '什麼時候提醒？',choices
        at=remind_at(code,clock,item)
        if at is None:return '那時候已經過了或來不及，換一個時間。',choices
        workflow.mark(item['ids'],'later',until=at.isoformat(),now=now);item['state']='later'
        text='⏰ '+('今天' if at.date()==clock.date() else '明天')+' '+at.strftime('%H:%M')+' 再提醒：'+label
    else:
        state=VERB[action][0];workflow.mark(item['ids'],state,now=now);item['state']=state
        text=('✅ 記下了，不再提醒：' if state=='done' else '🙅 好，不再提：')+label+('（TronClass 沒有更動）' if state=='done' else '')
    workflow.set_meta(name,record)
    return text[:190],keyboard(card,record)
