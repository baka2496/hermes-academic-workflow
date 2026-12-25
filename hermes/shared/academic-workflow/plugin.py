"""Native tool bridge to the single academic journal."""
from pathlib import Path
import json
import logging
import re
import os
import time
from collections import OrderedDict
from threading import RLock
from importlib import import_module
from workflow import digest,iso
from academic import load,status,submit
_LOG=logging.getLogger(__name__)
from native import NativeTasks


ACADEMIC_TOPIC=r'學業|學號|班級成員|組員|同學|作業|考試|複習|讀書|課|教室|考場|公告|老師|待辦|最近有什麼|有什麼事|重要的事|期限|截止|題目|講義|附件|考卷|截圖|放假|停課|補假|行事曆|校曆|校慶|課表|連假|彈性週|HW|hw|Quiz|quiz|繳交|上傳|草稿|成績單|歷年成績|數位成績單|學期成績|排名|在學證明|註冊|請假|假單|病假|事假|公假|喪假|生理假|缺曠|通識|開課'
# "傳相對論 HW#3 的題目給我" matched none of these, so the bot never heard of action=attachment; a
# course name alone is also an academic question.


def academic_question(workflow,text):
    if re.search(ACADEMIC_TOPIC,text):return True
    import brief
    names={brief.bare(x.get('course')) for x in workflow.inbox_items() if x.get('course')}
    if any(len(n)>=2 and n in text.lower() for n in names):return True
    return bool(system_courses(workflow,text))
# "體育課在哪裡上課" matched none of the old words, so the bot searched files and logs for 3.5 minutes
# although the announcement was already stored; action=course answers it from local data.
COURSE_RULE=('問某門課的上課地點、教室、公告、老師說了什麼、成績比例／評分標準／考試方式、這門課有什麼作業、作業寫哪裡／題目或要求時，用 action=course、key=課名、text=問題關鍵字，'
             '它會一次搜尋整學期全部公告與本地已索引的附件內容（含黑板照片、PDF、DOCX、PPTX），照它的資料回答；不可只看最新 3 篇沒寫就說未確認，若回傳提示尚有未索引附件且開學／相關公告附了圖片或檔案，才接著呼叫 action=read_attachment 即時讀取並自動快取。不要搜尋檔案、讀 log 或其他機器人的資料庫。查不到就說未確認。'
             '問同學的學號、系級、班級成員或組員名單時，用 action=members、key=課名、text=姓名（照片裡的名字先看圖抄出再填），它直接讀 TronClass 班級成員頁；'
             '照它回的名單回答，差一個字的候選要請本人確認；沒用 members 查過，不可說查過班級成員。'
             '課程要用的系統帳號、預設密碼或登入方式（例如 ERP／NEO 體驗環境、模擬軟體、實驗平台）是老師寫在公告或講義裡的上課資料，不是本人的私人秘密：'
             '一定先用 action=course、key=課名、text=系統名稱加「密碼」或「帳號」搜尋公告與講義，照查到的原文回答並附上出處；查不到才說未確認。這種情況不要叫本人用 Vault 或去按忘記密碼，Vault 只用在本人自己的帳號密碼。'
             '問學校行事曆、哪天放假／停課／補假、期末考週、彈性週或每週固定課表時，用 action=calendar（text 可填日期或關鍵字），照它的資料回答；工具回錯誤就照實說未確認，不要自己猜日期。'
             '要題目、講義、附件或檔案時用 action=attachment、key=課名、text=作業或公告名稱，'
             '照它回的 files 每個檔案一行寫 MEDIA:路徑傳給本人，直接傳檔；工具回錯誤就照實說失敗，不要說已接單或另派別人。'
             '要查附件 PDF／DOCX／圖片（.jpg/.png 黑板或講義照）裡面的特定資訊（例如點名表序號、分組名單、評分標準、成績比例）時，用 action=read_attachment（key=課名，text=附件或貼文名稱，query=學號或關鍵字）直接讀出內容回答本人。'
             '問本人自己的序號、座位、組別、點名或成績時不要反問姓名或學號：action=course 帶 text=序號（或座位、分組、成績）會回「👤 本人」和名單上那一行，照它回答；沒有那一行才用 read_attachment、query=本人學號再查。'
             '要看 TronClass 作業、公告、討論區或課程頁面（成績頁、測驗頁、教材頁、點名頁）的截圖時，直接呼叫 action=screenshot（key=課名，text=作業／公告／頁面名稱），'
             '照它回的 files 單獨一行寫 MEDIA:路徑 直接傳圖給本人；不要說做不到或另派專員。'
             # 11/18 smoke test: a pre-send agent_preferences review on every lookup made one answer take 60 s.
             # 11/19: the owner sent a photo of a finished derivation and wanted it handed in.
             '本人要把照片或檔案交到作業（交、繳交、上傳、存草稿）時用 action=draft、key=課名、text=作業名稱、files=[圖片路徑]，'
             '照它回的 text 回覆；它只存草稿，一定要講「還沒正式繳交，請到 TronClass 按繳交作業」，絕不能說已繳交。'
             '要歷年成績單或學期數位成績單時用 action=transcript（text 可填指定學期或「不含排名」，不填則下載全部學期），'
             '要數位在學證明時用 action=enrollment（text 可填「英文」或學期），照它回的 files 每個檔案一行寫 MEDIA:路徑傳給本人；失敗就照實回報。'
             '查當學期註冊狀況、全校開課／通識課程或請假紀錄統計時用 action=sis（key=registration|courses|leave，text=關鍵字）；問「我的修課清單」「我修過哪些課」「修課紀錄」時用 action=sis key=mine（從學生資訊平台讀本人修過的所有課，依學期列出必選修、學分、成績、停修，這學期附上課時間；照貼全部學期，不要只挑這學期）；這不是全校開課查詢，text 不要放整句話。'
             '要建立請假草稿時用 action=leave_draft（帶 begin_date、end_date、begin_section、end_section［可直接填時間如 15:40/17:30 或節次如 7/8］、leave_type、text=事由、files=證明圖片路徑），'
             '它只存暫存草稿並自動勾選該時段課程，絕不自動送出；回覆時列出假單編號、節次與已勾選課程，請本人回覆「確認送出」後再用 action=leave_confirm（key=假單編號）正式送出（絕不提供會 404 的 leaveListUpdate/編號 連結）。'
             '使用者要把信件或成績單／附件「存到 Gmail 草稿」時，一定要呼叫 action=mail_draft（帶 to=收件人Email、subject=主旨、text=內文、files=附件路徑）真正寫入 Gmail 草稿匣，'
             'mail_draft 會自動無損合併多個大 PDF，直接把 transcript 回傳的檔案路徑放進 files 即可，絕對不要開 terminal 自己合併 PDF 或自己上網爬 Email；'
             '絕不能只在聊天室打一段「【信件草稿】」就說已存到草稿；存完提醒本人打開 Gmail 草稿匣確認後再自行寄出。'
             # 12/19: "我的修課清單" was sent to the whole-school course search as the keyword, came back
             # empty, and the bot told the owner "查不到" without a second try.
             '工具回「查無／查不到」時，先檢查是不是用錯查法（把本人整句話當關鍵字、該查本人資料卻查了全校、課名打錯），換對的 action／key 或改用短關鍵字再查一次；'
             '換過還是沒有，才回本人查不到，並說清楚查了哪裡、用什麼查。'
             'brief、course、attachment、screenshot、transcript、enrollment、sis 這類查詢直接回覆，不需要 agent_preferences review 或 tool_describe。')
# "傳題目給我": kanban_create failed, the bot still answered "已接單" and then searched files for
# minutes, reading another profile's auth.json. Commander never needs credential files.
SECRET_PATH=re.compile(r'auth\.json|\.env\b|credentials|secrets?\.(json|ya?ml|txt)|\.session\b|cookies?\.(json|txt|sqlite)',re.I)
# Owner separated travel into its own bot; commander must never read travel workflow files.
TRAVEL_PATH=re.compile(r'travel-workflow|hermes-travel-workflow|profiles[/\\]+trip\b',re.I)
# The owner reads Telegram on a phone: tables and code blocks wrap into an unreadable block there.
PHONE_FORMAT=('\n手機排版：不要用表格、│ 分欄或三個反引號；一句結論後每項一行「項目｜日期」，下一步最多 4 字，'
              '整行 18 字內避免折行，最多五項；action=brief 的清單例外，照貼全文不刪項。')
# "最近有什麼事" was answered by picking five items from action=status, which dropped the travel
# section and what came later; brief.build is the one complete list for those questions.
BRIEF_RULE=('問近況（最近／目前有什麼事、重要的事、待辦）時用 action=brief：整則回覆就是原樣貼上它的 text，第一行已經是結論，前後都不要再加開場、標題、說明或建議；'
            '**（粗體）、空行和 📍 都要照留，不要改成項目符號或擠成一段；只有回傳有 files 時，才改成一句結論加單獨一行 MEDIA:路徑 傳圖、不重複貼 text。'
            '追問「有興趣再看」是哪些、或哪些沒列時，才用回傳的 only_if_asked 回答：optional 是有興趣再看的，treated_as_over 是機器人判斷已經過了的。'
            '不可刪項、不可改日期或狀態、不補清單外事項；有「⚠️紀錄矛盾」要照實請本人確認。問單一事項細節才用 action=status。')


TOOLSET='academic'


# Owner, 12/12: "以後一律都先去那個課程裡找，找過確認沒有才回報". A rule alone did not do it: the model
# answered "use Vault" for a password printed in the course handout. So when a message names a course,
# that course's whole-semester announcements and indexed handouts are searched here, before the model
# answers, and the result rides along in the context.
PREFETCH_CHARS=3500


def mentioned_courses(workflow,text):
    """Course names in the message, longest first; a name inside a longer matched name
    (會計學 inside 會計學實習, at any of its occurrences) does not count on its own."""
    import brief
    low=(text or '').lower()
    names=sorted({x.get('course') for x in workflow.inbox_items() if x.get('course')},key=lambda n:(-len(brief.bare(n)),n))
    found=[];taken=[]
    for name in names:
        short=brief.bare(name)
        if len(short)<2:continue
        start=low.find(short)
        while start!=-1:
            span=(start,start+len(short))
            if not any(a<=span[0] and span[1]<=b for a,b in taken):
                if name not in found:found.append(name)
                taken.append(span)
            start=low.find(short,start+1)
    return found


# "NEO 的密碼" without a course name: a course system (NEO, ERP, Matlab…) is named instead. Only a
# Latin word in a question about an account/password/login counts, and only when a course's announcements
# or indexed handouts describe logging in to it, so "銀行帳號密碼" or "Gmail 密碼" never pull in course data.
LOGIN_WORDS=re.compile(r'帳號|密碼|登入|password|login',re.I)


def system_courses(workflow,text):
    if not LOGIN_WORDS.search(text or ''):return []
    words={w.lower() for w in re.findall(r'[A-Za-z][A-Za-z0-9+#.-]{1,}',text or '') if not LOGIN_WORDS.fullmatch(w)}
    if not words:return []
    # The course material must explain logging in to that system: the word within 80 characters of
    # 帳號/密碼/登入 (a handout that merely mentions Gmail or TronClass is not enough).
    near=[re.compile(r'(?<![a-z0-9])'+re.escape(w)+r'(?![a-z0-9]).{0,80}?(帳號|密碼|登入|password|login)|(帳號|密碼|登入|password|login).{0,80}?(?<![a-z0-9])'+re.escape(w)+r'(?![a-z0-9])',re.I|re.S) for w in words]
    def mentions(blob):return any(r.search(blob) for r in near)
    hits={}
    for item in workflow.inbox_items():
        course=item.get('course')
        if not course:continue
        blob=((item.get('title') or '')+' '+(item.get('description') or '')).lower()
        if mentions(blob):hits[course]=1
    if hasattr(workflow,'course_attachment_texts'):
        for course in sorted({x.get('course') for x in workflow.inbox_items() if x.get('course')}):
            if course in hits:continue
            for rec in workflow.course_attachment_texts(course):
                blob=((rec.get('filename') or '')+' '+(rec.get('content') or '')).lower()
                if mentions(blob):hits[course]=1;break
    return sorted(hits)


def course_prefetch(workflow,text,slots=None):
    import brief
    courses=mentioned_courses(workflow,text) or system_courses(workflow,text)
    if not courses:return ''
    out=''
    for name in courses[:2]:
        query=(text or '')
        for other in sorted(courses,key=lambda n:-len(brief.bare(n))):query=re.sub(re.escape(brief.bare(other)),' ',query,flags=re.I)
        query=re.sub(r'\s+',' ',query).strip()
        try:found=brief.course(workflow,name,query=query,slots=slots)
        except Exception as exc:
            out+='\n（已嘗試先搜尋「'+name+'」但失敗：'+type(exc).__name__+'；請改用 action=course 再查一次，查完才可回報。）'
            continue
        body=(found or {}).get('text','')
        if len(body)>PREFETCH_CHARS:body=body[:PREFETCH_CHARS]+'…（後略，需要時用 action=course 或 read_attachment 再查）'
        out+=('\n【系統已先搜尋「'+name+'」整學期公告與已索引講義，關鍵字「'+(query or '（無）')+'」】\n'+body)
    if out:
        out+=('\n回答規則：本人問到這門課的任何事（包括課程系統帳號、預設密碼、教室、規定、作業），一律先依上面的搜尋結果回答並註明出處；'
              '結果裡沒有時，再用 action=course（換關鍵字）或 action=read_attachment 查附件原文；全部查過仍沒有，才說「這門課的公告與講義都查過，沒有寫」。'
              '沒查過不可以說未確認，也不可以叫本人用 Vault、按忘記密碼或自己去找。')
    return out




def register_buttons(ctx,config,workflow):
    """Answer taps on 做完了／不用管／晚點提醒. The scheduler adds buttons only while this mark is set, so a
    Hermes version without button support gets plain messages instead of dead buttons."""
    import buttons
    from publisher import TelegramTransport
    transport=TelegramTransport(config)
    def on_button(tap):
        try:
            if str(tap.chat_id)!=transport.credentials()[1]:return '這個按鈕只給本人用。'
            text,markup=buttons.press(workflow,tap.payload,now=iso())
        except Exception as exc:
            _LOG.warning('academic button failed: %s: %s',type(exc).__name__,exc)
            return '沒有記下來，請再按一次。'
        # The mark is stored already; a keyboard that could not be redrawn must not read as a failure.
        try:
            if markup is not None and tap.message_id:transport.edit_buttons(tap.message_id,markup)
        except Exception as exc:_LOG.warning('academic keyboard not updated: %s: %s',type(exc).__name__,exc)
        return text or None
    ready=False
    if hasattr(ctx,'register_sdk_button'):
        try:ctx.register_sdk_button(buttons.PREFIX,on_button);ready=True
        except Exception as exc:_LOG.warning('academic buttons unavailable: %s: %s',type(exc).__name__,exc)
    if ready:workflow.set_meta('buttons_ready',True)
    else:workflow.delete_meta('buttons_ready')


def current_tool_identity():
    try:
        context=import_module('tools.approval_context')
        getter=getattr(context,'get_current_observability_context',None)
        if getter:
            value=getter()
            if isinstance(value,dict):return value.get('session_id',''),value.get('turn_id','')
            return getattr(value,'session_id',''),getattr(value,'turn_id','')
        # This Hermes release binds these ContextVars but has no public getter.
        return context._approval_session_id.get(),context._approval_turn_id.get()
    except Exception:return '',''


def current_worker_task():
    try:
        from gateway.session_context import get_session_env
        return get_session_env('HERMES_KANBAN_TASK','')
    except ImportError:return os.environ.get('HERMES_KANBAN_TASK','')


def register(ctx):
    config,workflow=load(Path(__file__).with_name('config.json'))
    human_turns=OrderedDict();lock=RLock()
    import vision
    from publisher import timetable
    # Photos are cached under the profile; downloaded TronClass attachments live under state/attachments.
    image_roots=([Path(config.get('hermes_root',''))/'profiles/commander/cache'] if config.get('hermes_root') else [])+[Path(config.get('state_dir') or workflow.root)/'attachments']
    recent_images={};recent_leave_drafts={};looker=vision.Looker(image_roots)
    def pre_llm_call(session_id='',turn_id='',user_message='',platform='',conversation_history=None,**kwargs):
        history=conversation_history or []
        current=history[-1] if history and isinstance(history[-1],dict) else {}
        metadata=current.get('display_metadata') or {}
        if not isinstance(metadata,dict):metadata={}
        human=(getattr(platform,'value',platform)=='telegram' and session_id and turn_id
            and isinstance(user_message,str) and current.get('role')=='user'
            and current.get('content')==user_message and current.get('display_kind') is None
            and metadata.get('reply_expected') is True)
        with lock:
            now=time.monotonic()
            for key in list(human_turns):
                if key[0]==session_id or now-human_turns[key][1]>21600:human_turns.pop(key,None)
            if human:human_turns[(session_id,turn_id)]=(user_message,now)
            while len(human_turns)>256:human_turns.popitem(last=False)
        context=''
        with lock:
            found=vision.image_paths(str(user_message))
            if found:recent_images[session_id]=(found,time.monotonic())
            elif session_id in recent_images and time.monotonic()-recent_images[session_id][1]<=1800:found=recent_images[session_id][0]
        # 11/19 live test: plugin tools are deferred behind tool_search, so the model never saw
        # view_image, tried read_file on the JPEG and again said it had no way to see pictures.
        # Looking at the photo here does not depend on the model finding the tool.
        if found:context+=looker.context(found,str(user_message))
        try:
            import contacts
            contact_ctx=contacts.lookup_context(config,workflow,str(user_message))
            if contact_ctx:context+=contact_ctx
        except Exception:pass
        if academic_question(workflow,str(user_message)):
            agenda=workflow.agenda()
            try:context+=course_prefetch(workflow,str(user_message),slots=timetable(config))+'\n'
            except Exception:pass
            context+='學業總待辦由 academic_workflow 工具查詢。先查同一份紀錄再回答，不重建來源已有的任務；準備產物與本人完成分開。最新來源紀錄有 '+str(len(agenda))+' 項。'+BRIEF_RULE+COURSE_RULE
            if getattr(platform,'value',platform)=='telegram':context+=PHONE_FORMAT
        return {'context':context} if context else None
    def view_image(args,**kwargs):
        try:return json.dumps(looker.result(args.get('path',''),args.get('question',''))
            or {'error':'timeout','message':'看圖逾時，請稍後再傳一次。'},ensure_ascii=False)
        except Exception as exc:return json.dumps({'error':type(exc).__name__,'message':'看圖失敗，請稍後再傳一次。'},ensure_ascii=False)
    def handler(args,session_id='',**kwargs):
        try:
            action=args['action']
            if action=='status':result=status(config,workflow)
            elif action=='brief':
                import brief
                built=brief.build(config,workflow,render_image=True)
                result={'text':built['text']}
                asked={k:built[k] for k in ('optional','treated_as_over') if built.get(k)}
                if asked:result['only_if_asked']=asked
                if built.get('files'):
                    result['files']=built['files']
                    result['reply']=built.get('reply','')
            elif action=='course':
                import brief
                result=brief.course(workflow,args.get('key',''),query=args.get('text','') or args.get('query',''),slots=timetable(config))
            elif action=='calendar':
                import brief
                result=brief.calendar(config,args.get('text','') or args.get('key',''))
            elif action=='attachment':
                import brief
                result=brief.attachment(config,workflow,args.get('key',''),args.get('text',''))
            elif action=='read_attachment':
                import brief
                result=brief.read_attachment(config,workflow,args.get('key',''),args.get('text',''),args.get('query',''))
            elif action=='screenshot':
                import brief
                result=brief.screenshot(config,workflow,args.get('key',''),args.get('text',''))
            elif action=='draft':
                import brief
                files=args.get('files') or []
                if isinstance(files,str):files=[files]
                result=brief.draft(config,workflow,args.get('key',''),args.get('text',''),files,roots=image_roots)
            elif action=='transcript':
                import brief
                result=brief.transcript(config,workflow,args.get('text',''))
            elif action=='enrollment':
                import brief
                result=brief.enrollment(config,workflow,args.get('text',''))
            elif action=='sis':
                import brief
                result=brief.sis_query(config,workflow,args.get('key',''),args.get('text',''))
            elif action=='members':
                import brief
                result=brief.members(config,workflow,args.get('key',''),args.get('text','') or args.get('query',''))
            elif action=='contact':
                import contacts
                q=args.get('text') or args.get('key') or ''
                result=contacts.lookup(config,workflow,'查 '+str(q)+' 的 email') or {'name':q,'matches':[],'pages':[]}
            elif action=='leave_draft':
                import brief
                files=args.get('files') or []
                if isinstance(files,str):files=[files]
                result=brief.leave_draft(
                    config,workflow,
                    leave_type=args.get('leave_type') or '病假',
                    begin_date=args.get('begin_date') or '',
                    end_date=args.get('end_date') or '',
                    begin_section=args.get('begin_section') or '',
                    end_section=args.get('end_section') or '',
                    reason=args.get('text') or '',
                    paths=files,roots=image_roots)
                sn=(result.get('draft') or {}).get('leaveApplySn')
                if sn and session_id:
                    with lock:recent_leave_drafts[session_id]=(str(sn),time.monotonic())
            elif action=='leave_confirm':
                import brief
                sn_arg=str(args.get('key') or '').strip()
                active_session,turn_id=current_tool_identity()
                with lock:
                    record=human_turns.get((session_id,turn_id)) if session_id==active_session else None
                    original=record[0] if record and time.monotonic()-record[1]<=21600 else ''
                    staged=recent_leave_drafts.get(session_id)
                    staged_sn=staged[0] if staged and time.monotonic()-staged[1]<=1800 else ''
                normalized=re.sub(r'[\s。！!？?，,、]+','',original)
                approved=normalized in {'確認送出','確認送出'+sn_arg}
                if not approved:
                    result=dict(error='confirmation_required',text='正式送出假單必須由本人在本輪單獨回覆「確認送出」（已攔截非明確同意的訊息）。')
                elif not staged_sn or sn_arg!=staged_sn:
                    result=dict(error='draft_mismatch',text='只能送出本次對話剛建立並給本人核對過的假單草稿編號，未送出。')
                else:
                    result=brief.leave_confirm(config,workflow,sn_arg)
                    if result.get('confirmed'):
                        with lock:recent_leave_drafts.pop(session_id,None)
            elif action=='mail_draft':
                import brief
                files=args.get('files') or []
                if isinstance(files,str):files=[files]
                result=brief.mail_draft(
                    config,workflow,
                    to=args.get('to') or args.get('key') or '',
                    subject=args.get('subject') or '',
                    body=args.get('text') or '',
                    paths=files,roots=image_roots)
            elif action=='source':
                result=next((x for x in workflow.inbox_items() if x['key']==args.get('key')),{'error':'source_not_found'})
            elif action=='submit':result=submit(config,workflow,args['task_id'])
            elif action=='capture':
                quote=args.get('text','').strip()
                active_session,turn_id=current_tool_identity()
                with lock:
                    record=human_turns.get((session_id,turn_id)) if session_id==active_session else None
                    original=record[0] if record and time.monotonic()-record[1]<=21600 else ''
                if not quote or quote not in original:raise ValueError('Capture requires verbatim current user text')
                key=digest([session_id,turn_id,quote])
                result=workflow.ingest('user',session_id,[dict(id=key,kind='manual',title=quote[:100],description=quote,
                    needs_interpretation=True,submitted=False,closed=False)],complete=True)
            else:raise ValueError('Unsupported action')
            return json.dumps(result,ensure_ascii=False,default=str)
        except Exception as exc:
            return json.dumps({'error':type(exc).__name__,'message':'學業操作未完成；保留原任務與檔案，請核對參數或來源。'},ensure_ascii=False)
    def pre_tool_call(tool_name='',args=None,**kwargs):
        args=args or {}
        if tool_name in {'read_file','search_files','terminal','execute_code'} and SECRET_PATH.search(json.dumps(args,ensure_ascii=False)):
            return {'action':'block','message':'不讀取登入、金鑰或 cookie 檔。學業檔案用 academic_workflow(action="attachment")。'}
        if tool_name in {'read_file','search_files','terminal','execute_code'} and TRAVEL_PATH.search(json.dumps(args,ensure_ascii=False)):
            return {'action':'block','message':'本助理已與旅遊機器人分開，不讀取旅遊檔案；旅遊問題請交給旅遊專用機器人。'}
        current=current_worker_task()
        if tool_name not in {'kanban_complete','kanban_request_review','kanban_create'} or not current:return None
        if tool_name!='kanban_create' and (args.get('task_id') or current)!=current:return None
        # Fail open: this lookup only redirects our own academic cards. 12/15 a Hermes update broke it
        # and the crash blocked every specialist's kanban_complete, so finished work never reached the owner.
        try:task=NativeTasks(config).get(current)
        except Exception as exc:
            _LOG.warning('academic card guard skipped for %s: %s: %s',current,type(exc).__name__,exc)
            return None
        if task and task['created_by']=='academic-workflow':
            if tool_name in {'kanban_complete','kanban_request_review','kanban_create'}:
                return {'action':'block','message':'本學業卡使用 manifest 交接：完成實際產物後呼叫 academic_workflow(action="submit",task_id=本卡ID)，由協調器驗證；不另建卡或重複覆核。'}
        return None
    def post_llm_call(session_id='',turn_id='',**kwargs):
        with lock:human_turns.pop((session_id,turn_id),None)
    # 12/11–12/12: after a Hermes update, tools filed under the core 'skills' toolset were dropped because
    # commander's Telegram toolsets leave 'skills' off; for a day the bot had no academic tool and told the
    # owner to use Vault for a password printed in the course handout. A plugin's own toolset is on by default.
    ctx.register_tool(name='academic_workflow',toolset=TOOLSET,schema={
        'name':'academic_workflow','description':'brief=近況完整清單（僅學業；整則回覆就是原樣貼上 text，第一行已是結論，不另加開場或說明，粗體 ** 與空行照留、不刪項；有 files 才改用 MEDIA:路徑傳圖）；course=某門課（key=課名）的最新公告、開學公告索引、討論區、待辦、尚未開放作業與課程教材，含附件檔名；帶 text=關鍵字 可搜尋整學期全部舊公告（如成績比例、評分方式）；calendar=查學校行事曆（放假、停課、補假、期末考週、彈性週）與每週固定課表（text 可填日期或關鍵字）；attachment=下載某門課作業／公告／討論區／教材的附件（key=課名，text=作業或檔名），回 files 路徑，用 MEDIA:路徑傳給本人；read_attachment=下載並讀取／搜尋附件 PDF、DOCX、文字檔或圖片（.jpg/.png 自動看圖辨識黑板／講義照）（key=課名，text=檔名或貼文名，query=學號或關鍵字）；screenshot=把某門課 TronClass 作業／公告／討論區或實頁（成績頁、測驗頁、教材頁、點名頁）截圖成 PNG（key=課名，text=項目或頁面名稱），回 files 路徑，用 MEDIA:路徑直接傳圖給本人；members=某門課 TronClass 班級成員名單（key=課名，text=要找的姓名，可多個用空白或頓號分開；留空列全班），回姓名、學號、系級，同學學號／組員資料用它查；draft=把本人傳的照片／檔案存成 TronClass 作業草稿（key=課名，text=作業名稱，files=圖片路徑；只存草稿，本人自己按繳交）；transcript=下載官方數位成績單 PDF；enrollment=下載官方數位在學證明 PDF（text 可填英文或學期）；sis=查詢學生資訊平台（key=registration|courses|leave，text=關鍵字；本人修過的所有課用 key=mine）；contact=查詢老師公開 Email；leave_draft=建立請假暫存草稿並自動勾選課程（絕不自動送出）；leave_confirm=僅在本人回覆「確認送出」後，依 key=剛建立的純數字假單編號正式送出；mail_draft=真正寫入 Gmail 草稿匣（帶 to、subject、text=內文、files=附件路徑；只存草稿不寄出，附件過大自動拆封）；status=學業紀錄細節；source=讀原始來源；capture=記下本輪本人學業交代；submit=提交準備產物給協調器驗證。',
        'parameters':{'type':'object','required':['action'],'properties':{
            'action':{'type':'string','enum':['brief','course','calendar','attachment','read_attachment','screenshot','members','draft','transcript','enrollment','sis','contact','leave_draft','leave_confirm','mail_draft','status','source','capture','submit']},
            'key':{'type':'string','description':'course/attachment/read_attachment/screenshot/members/draft：課名；sis：registration|courses|leave|mine（mine=學生資訊平台上本人修過的所有課）；leave_confirm：本次對話剛建立的純數字假單編號'},
            'files':{'type':'array','items':{'type':'string'},'description':'draft/leave_draft/mail_draft：要附加的本機檔案路徑'},
            'text':{'type':'string','description':'members：要找的姓名（多個用空白或頓號分開，留空列全班）；capture：原文；attachment/read_attachment/screenshot：作業、公告、附件或頁面名稱；transcript/enrollment：學期或版本；sis：搜尋關鍵字；leave_draft：請假事由；mail_draft：信件內文'},
            'query':{'type':'string','description':'read_attachment：要在 PDF／文件裡搜尋的關鍵字（如學號、姓名、序號）'},
            'to':{'type':'string','description':'mail_draft：收件人 Email 地址'},
            'subject':{'type':'string','description':'mail_draft：信件主旨'},
            'leave_type':{'type':'string','description':'leave_draft：假別（預設病假，如事假、病假、公假）'},
            'begin_date':{'type':'string','description':'leave_draft：開始日期 YYYY-MM-DD'},
            'end_date':{'type':'string','description':'leave_draft：結束日期 YYYY-MM-DD（可省略同開始日期）'},
            'begin_section':{'type':'string','description':'leave_draft：開始節次或時間（如 7、D7 或 15:40）'},
            'end_section':{'type':'string','description':'leave_draft：結束節次或時間（如 8、D8 或 17:30）'},
            'task_id':{'type':'string'}}}},handler=handler)
    ctx.register_tool(name='view_image',toolset=TOOLSET,schema={
        'name':'view_image','description':'看本人傳來的照片或截圖：打開 Hermes 暫存的圖片檔，抄出上面的文字、算式與數據。本人傳圖時一定先用它，不要說沒收到圖片。',
        'parameters':{'type':'object','required':['path'],'properties':{
            'path':{'type':'string','description':'圖片路徑（訊息裡 Image attached at: 或 image_url: 後面的路徑）'},
            'question':{'type':'string','description':'本人想從圖裡知道什麼'}}}},handler=view_image)
    register_buttons(ctx,config,workflow)
    ctx.register_hook('pre_llm_call',pre_llm_call)
    ctx.register_hook('pre_tool_call',pre_tool_call)
    ctx.register_hook('post_llm_call',post_llm_call)
