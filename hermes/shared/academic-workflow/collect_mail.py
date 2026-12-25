"""Read-only, bounded deeper academic scan using existing local Gmail authorization."""
from datetime import datetime,timedelta,timezone
import importlib.util
import json
import re
import sys
import time

PROGRESS={'stage':'load_existing_authorization','started':time.monotonic()}
BODY_BATCH=25


def from_school_box(row):
    """True for mail the school mailbox passed on, whoever wrote it: a company or another school writing to
    the school address shows no fju.edu.tw in From and often no course word in the subject. Delivered-To is
    written by Gmail (the forward goes to the owner's "+school" address), Resent-From by the school server."""
    message=row.get('message')
    if message is None:return False
    def header(name):return ' '.join(str(value) for value in message.get_all(name) or [])
    return bool(re.search(r'\+school@',header('Delivered-To'),re.I) or re.search(r'[@.]fju\.edu\.tw\b',header('Resent-From'),re.I))


def uids_by_id(mailbox,client,uids):
    """{message id: uid} as Gmail states it, so that no private mail is opened because of a guessed position."""
    found={}
    try:
        for row in mailbox.imap_result(client.uid('FETCH',b','.join(uids),'(UID X-GM-MSGID)')):
            line=row[0] if isinstance(row,tuple) else row
            if not isinstance(line,bytes):continue
            uid=re.search(rb'\bUID (\d+)',line);number=re.search(rb'\bX-GM-MSGID (\d+)',line)
            if uid and number:found[number[1].decode()]=uid[1]
    except Exception:return {}
    return found


def read_bodies(mailbox,client,uids):
    """{message id: row with body}, many per request; whatever is missing is read one by one by the caller."""
    found={}
    for offset in range(0,len(uids),BODY_BATCH):
        try:rows=mailbox.gmail_fetch(client,uids[offset:offset+BODY_BATCH],'BODY.PEEK[]<0.36000>')
        except Exception:break
        found.update((row['id'],row) for row in rows)
    return found


def collect(path,header_budget=1000,body_budget=200,course_names=()):
    spec=importlib.util.spec_from_file_location('academic_existing_mailbox',path)
    mailbox=importlib.util.module_from_spec(spec);spec.loader.exec_module(mailbox)
    errors=[];messages=[]
    with mailbox.gmail() as (client,_):
        PROGRESS['stage']='select_readonly_all_mail'
        mailbox.imap_result(client.select(mailbox.folder(client,'All'),readonly=True))
        cutoff=(datetime.now(timezone.utc)-timedelta(days=30)).strftime('%d-%b-%Y')
        PROGRESS['stage']='search_last_30_days'
        identifiers=mailbox.search(client,'SINCE',cutoff)
        selected=identifiers[-header_budget:]
        candidates=[];school=set();uids={}
        for offset in range(0,len(selected),100):
            PROGRESS.update(stage='read_message_headers',batch=offset//100+1,selected=len(selected))
            batch=selected[offset:offset+100]
            rows=mailbox.gmail_fetch(client,batch,'BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE DELIVERED-TO RESENT-FROM)]')
            known=len(candidates)
            for row in rows:
                if from_school_box(row):school.add(row['id'])
                preview=mailbox.describe_gmail(row,12000)
                text=preview.get('from','')+' '+preview.get('subject','')+' '+preview.get('body','')
                if row['id'] in school or re.search(r'fju\.edu\.tw|TronClass|學校|系辦|助教|繳交|作業|期中|期末|課程|實驗報告|專題',text,re.I) or any(name and name in text for name in course_names):
                    candidates.append(row)
            if len(candidates)>known:uids.update(uids_by_id(mailbox,client,batch))
        # Body-only academic mail is a fixed scan limitation, reported in coverage rather than as a
        # failure; otherwise Gmail could never be marked complete and every digest would warn.
        body_reads=0
        PROGRESS['stage']='read_academic_candidate_bodies'
        bodies=read_bodies(mailbox,client,[uids[row['id']] for row in candidates[::-1][:body_budget] if row['id'] in uids])
        for row in reversed(candidates):
            value=mailbox.describe_gmail(row,12000)
            if body_reads<body_budget:
                PROGRESS['stage']='read_academic_candidate_body'
                try:
                    value=mailbox.describe_gmail(bodies.get(row['id']) or mailbox.gmail_message(client,row['id']),12000)
                    body_reads+=1;value['body_read']=True
                    if len(value.get('body',''))>=12000:errors.append('message_body_excerpt')
                except Exception as exc:
                    errors.append('candidate_body_'+type(exc).__name__)
                    # Preserve every candidate header and end body reads on a broken socket.
                    body_reads=body_budget
            else:errors.append('candidate_body_budget_reached')
            messages.append(dict(value,body_read=bool(value.get('body_read')),school_box=row['id'] in school))
        return {'gmail':{'messages':messages,'truncated':len(identifiers)>header_budget or len(candidates)>body_budget,
                         'errors':sorted(set(errors)),'coverage':{'folder':'All Mail','days':30,'matched_headers':len(identifiers),'inspected_headers':len(selected),'academic_candidates':len(candidates),'school_box':len(school),'read_messages':len(messages),'scan':'sender_subject_and_course_names_then_candidate_body','body_prefix_bytes':36000,'header_filter_only':True,'body_only_mail_may_be_missed':True}},
                'outlook':{'error':'not_authorized_or_unavailable','messages':[]}}


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        names=json.loads(__import__('pathlib').Path(sys.argv[2]).read_text(encoding='utf-8')) if len(sys.argv)>2 else []
        result=collect(sys.argv[1],course_names=names)
    except Exception as exc:result={'gmail':{'error':type(exc).__name__,'messages':[],'diagnostic':dict(stage=PROGRESS['stage'],elapsed_seconds=round(time.monotonic()-PROGRESS['started'],1),batch=PROGRESS.get('batch'))},'outlook':{'error':'not_authorized_or_unavailable','messages':[]}}
    print(json.dumps(result,ensure_ascii=False))
