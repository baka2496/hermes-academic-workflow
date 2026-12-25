from datetime import datetime
import unittest
from collect_tronclass import paged,current_semester
from operations import interpret_pending,import_mail,run_json
from workflow import AcademicWorkflow
from test_workflow import fixture_root


class SourceTests(unittest.IsolatedAsyncioTestCase):
    def test_timed_out_source_does_not_leave_an_orphan_python_worker(self):
        import sys,time,psutil
        root=fixture_root();pid_file=root/'source-child.pid'
        code='import subprocess,sys,time;from pathlib import Path;p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]);Path('+repr(str(pid_file))+').write_text(str(p.pid));time.sleep(60)'
        with self.assertRaises(TimeoutError):run_json([sys.executable,'-c',code],timeout=1)
        child=int(pid_file.read_text())
        deadline=time.monotonic()+3
        while psutil.pid_exists(child) and time.monotonic()<deadline:time.sleep(0.05)
        self.assertFalse(psutil.pid_exists(child))

    def test_tronclass_candidate_survives_mail_import(self):
        workflow=AcademicWorkflow(fixture_root())
        import_mail(workflow,{'gmail':{'messages':[{'id':'123','subject':'TronClass','from':'noreply@example.com','body':'New item available'}],'truncated':False}})
        self.assertEqual(len(workflow.inbox_items()),1)
        self.assertEqual(workflow.inbox_items()[0]['title'],'TronClass')

    async def test_repeated_school_page_is_partial_and_retains_first_page(self):
        class HTTP:
            async def get_json(self,*args,**kwargs):return {'exams':[{'id':1}],'total':2,'page':1}
        items,complete,errors=await paged(HTTP(),'/exams','exams')
        self.assertEqual(items,[{'id':1}]);self.assertFalse(complete)
        self.assertIn('pagination_not_advancing',errors)

    async def test_empty_school_page_without_total_is_not_proof_of_completeness(self):
        class HTTP:
            async def get_json(self,*args,**kwargs):return {'exams':[]}
        _,complete,_=await paged(HTTP(),'/exams','exams')
        self.assertFalse(complete)

    def test_january_belongs_to_previous_first_semester(self):
        self.assertEqual(current_semester(datetime(2027,1,10)),'1151')
        self.assertEqual(current_semester(datetime(2027,2,10)),'1152')

    def test_extraction_failure_stays_parked_after_three_attempts(self):
        workflow=AcademicWorkflow(fixture_root())
        workflow.ingest('user','academic',[dict(id='u1',kind='manual',title='考試',needs_interpretation=True)],complete=True)
        class Broken:
            count=0
            def json(self,*args):self.count+=1;raise RuntimeError('unavailable')
        model=Broken()
        for at in ['2026-11-09T08:00:00+08:00','2026-11-09T09:00:00+08:00','2026-11-09T11:00:00+08:00','2026-11-10T08:00:00+08:00']:
            result=interpret_pending(workflow,model,now=at)
        self.assertEqual(model.count,3)
        self.assertEqual(result['remaining'],1)
        self.assertEqual(workflow.agenda(),[])

    def test_collect_course_forums_includes_topic_attachments_and_flags_errors(self):
        import asyncio,collect_tronclass
        class FakeHttp:
            async def get_json(self,path,params=None):
                if path=='/api/courses/c1/topic-categories':
                    return {'topic_categories':[{'id':1,'topics':[
                        {'id':101,'created_at':'2026-11-02T00:00:00Z'},
                        {'id':102,'created_at':'2026-11-01T00:00:00Z'},
                    ]}]}
                if path=='/api/topics/101':
                    return {'id':101,'title':'座號名單','content':'<p>請查看附件</p>',
                            'created_at':'2026-11-02T00:00:00Z',
                            'created_by':{'name':'王老師'},
                            'uploads':[{'id':9001,'name':'roster.pdf','size':1024}]}
                if path=='/api/topics/102':
                    return {'id':102,'title':'無附件貼文','content':'hi','uploads':None}
                raise AssertionError(path)
        snap=asyncio.run(collect_tronclass.collect_course_forums(FakeHttp(),'c1','測試課程','https://example.edu','1151'))
        self.assertTrue(snap['complete'])
        self.assertEqual(len(snap['items']),2)
        self.assertEqual(snap['items'][0]['kind'],'forum')
        self.assertEqual(snap['items'][0]['source_requirements']['author'],'王老師')
        self.assertEqual(snap['items'][1]['source_requirements']['author'],'未確認')
        self.assertEqual(snap['items'][0]['source_requirements']['attachments'][0]['name'],'roster.pdf')
        self.assertEqual(snap['items'][1]['source_requirements']['attachments'],[])
        self.assertFalse(snap['items'][0]['needs_interpretation'])
        # Non-dict category response or non-list topic_categories must fail with forum_categories_bad_response.
        for bad_resp in (None,{'topic_categories':'oops'}):
            class BadCatHttp:
                async def get_json(self,path,params=None):return bad_resp
            bad_snap=asyncio.run(collect_tronclass.collect_course_forums(BadCatHttp(),'c1','測試課程','https://example.edu','1151'))
            self.assertFalse(bad_snap['complete'])
            self.assertIn('forum_categories_bad_response',bad_snap['errors'])
        # Real HTTP 404 means no forum enabled -> complete=True, errors=[].
        class NotFoundErr(RuntimeError):
            def __init__(self):self.response=type('R',(),{'status_code':404})()
        class NotFoundHttp:
            async def get_json(self,path,params=None):raise NotFoundErr()
        nf_snap=asyncio.run(collect_tronclass.collect_course_forums(NotFoundHttp(),'c1','測試課程','https://example.edu','1151'))
        self.assertTrue(nf_snap['complete']);self.assertEqual(nf_snap['errors'],[])
        # Timeout whose message happens to contain "404" (e.g. course ID 384041) must NOT be treated as 404.
        class FailHttp:
            async def get_json(self,path,params=None):raise TimeoutError('GET /api/courses/384041/topic-categories timed out')
        err_snap=asyncio.run(collect_tronclass.collect_course_forums(FailHttp(),'384041','測試課程','https://example.edu','1151'))
        self.assertFalse(err_snap['complete'])
        self.assertIn('forum_categories_TimeoutError',err_snap['errors'])
        # pages > 1 must mark forum_categories_truncated; non-dict topic detail must record bad_response.
        class PagedAndBadTopicHttp:
            async def get_json(self,path,params=None):
                if 'topic-categories' in path:return {'pages':2,'topic_categories':[{'id':1,'topics':[{'id':55}]}]}
                return None
        pb=asyncio.run(collect_tronclass.collect_course_forums(PagedAndBadTopicHttp(),'c1','測試課程','https://example.edu','1151'))
        self.assertFalse(pb['complete'])
        self.assertIn('forum_categories_truncated',pb['errors'])
        self.assertIn('topic_55_bad_response',pb['errors'])
        # More than 20 topics (returned oldest-first) must keep newest 20 and mark forum_topics_truncated.
        fetched=[]
        class ManyHttp:
            async def get_json(self,path,params=None):
                if 'topic-categories' in path:
                    return {'topic_categories':[{'id':1,'topics':[
                        {'id':i,'created_at':f'2026-10-{i+1:02d}T00:00:00Z'} for i in range(25)
                    ]}]}
                tid=int(path.rsplit('/',1)[-1]);fetched.append(tid)
                return {'id':tid,'title':f't{tid}','content':'c','uploads':[]}
        trunc=asyncio.run(collect_tronclass.collect_course_forums(ManyHttp(),'c1','測試課程','https://example.edu','1151'))
        self.assertFalse(trunc['complete'])
        self.assertIn('forum_topics_truncated',trunc['errors'])
        self.assertEqual(fetched,list(range(24,4,-1)))

    def test_collect_course_materials_collects_pages_and_files_and_skips_homework(self):
        import asyncio,collect_tronclass
        class MatHttp:
            async def get_json(self,path,params=None):
                return {'activities':[
                    {'id':1,'type':'homework','title':'HW1','uploads':[{'id':10,'name':'hw1.pdf'}]},
                    {'id':2,'type':'online_video','title':'V1','uploads':[]},
                    {'id':3,'type':'page','title':'課程教材','data':{'description':'<p>原文書第10版</p>'},'uploads':[]},
                    {'id':4,'type':'material','title':'Ch1 講義','uploads':[{'id':11,'name':'ch1.pdf'}]},
                ]}
        snap=asyncio.run(collect_tronclass.collect_course_materials(MatHttp(),'c1','測試課程','https://example.edu','1151'))
        self.assertTrue(snap['complete'])
        self.assertEqual([x['id'] for x in snap['items']],['material:c1:3','material:c1:4'])
        self.assertEqual(snap['items'][0]['kind'],'material')
        self.assertEqual(snap['items'][0]['description'],'原文書第10版')
        self.assertEqual(snap['items'][1]['source_requirements']['attachments'][0]['name'],'ch1.pdf')
        class BadMatHttp:
            async def get_json(self,path,params=None):return {'activities':'bad'}
        bad=asyncio.run(collect_tronclass.collect_course_materials(BadMatHttp(),'c1','測試課程','https://example.edu','1151'))
        self.assertFalse(bad['complete']);self.assertIn('material_bad_response',bad['errors'])

    def test_unpaged_exams_endpoint_is_complete_for_empty_and_populated_lists(self):
        import asyncio,collect_tronclass
        class EmptyExamsHttp:
            async def get_json(self,path,params=None):return {'exams':[]}
        raws,complete,errors=asyncio.run(collect_tronclass.unpaged(EmptyExamsHttp(),'/api/courses/c1/exams','exams'))
        self.assertTrue(complete);self.assertEqual(raws,[]);self.assertEqual(errors,[])
        class PopulatedExamsHttp:
            async def get_json(self,path,params=None):return {'exams':[{'id':1,'title':'期中考'},{'id':1,'title':'期中考'},{'id':2,'title':'期末考'}]}
        raws2,complete2,errors2=asyncio.run(collect_tronclass.unpaged(PopulatedExamsHttp(),'/api/courses/c1/exams','exams'))
        self.assertTrue(complete2);self.assertEqual([x['id'] for x in raws2],[1,2]);self.assertEqual(errors2,[])
        class PagedExamsHttp:
            async def get_json(self,path,params=None):return {'exams':[{'id':1}],'total':5}
        raws3,complete3,errors3=asyncio.run(collect_tronclass.unpaged(PagedExamsHttp(),'/api/courses/c1/exams','exams'))
        self.assertFalse(complete3);self.assertEqual(errors3,['possibly_paginated']);self.assertEqual(len(raws3),1)
        class BadExamsHttp:
            async def get_json(self,path,params=None):return {'exams':'oops'}
        with self.assertRaises(ValueError):
            asyncio.run(collect_tronclass.unpaged(BadExamsHttp(),'/api/courses/c1/exams','exams'))
        class MissingIdHttp:
            async def get_json(self,path,params=None):return {'exams':[{'title':'no-id'}]}
        with self.assertRaises(ValueError):
            asyncio.run(collect_tronclass.unpaged(MissingIdHttp(),'/api/courses/c1/exams','exams'))

# A stand-in for the local Gmail connector: same functions, same row shape, invented mail.
CONNECTOR='''
import email,email.policy
from contextlib import contextmanager
from pathlib import Path
MAILS=[];FAIL=set()
def opened(how,uids):
    with Path(__file__).with_suffix('.opened').open('a') as log:log.write(how+' '+','.join(str(MAILS[int(u)]['id']) for u in uids)+chr(10))
class Client:
    def select(self,name,readonly=False):return 'OK',[b'1']
    def uid(self,command,uids,part):
        if 'uid' in FAIL:raise OSError('closed')
        rows=[('%d (X-GM-MSGID %s UID %s)'%(int(u)+1,MAILS[int(u)]['id'],u.decode())).encode() for u in uids.split(b',')]
        return 'OK',rows[::-1] if 'order' in FAIL else rows
@contextmanager
def gmail():yield Client(),'student@gmail.com'
def folder(client,role):return role
def imap_result(response):return response[1]
def search(client,*query):return [str(i).encode() for i in range(len(MAILS))]
def gmail_fetch(client,uids,part):
    whole='HEADER' not in part
    if whole and 'batch' in FAIL:raise OSError('closed')
    if whole:opened('batch',uids)
    rows=[]
    for uid in uids:
        mail=MAILS[int(uid)]
        wanted=part.split('(')[1].split(')')[0].split() if not whole else None
        text=''.join(k+': '+v+'\\r\\n' for k,v in mail['headers'] if whole or k.upper() in wanted)+'\\r\\n'+(mail['body'] if whole else '')
        msg=email.message_from_bytes(text.encode('utf-8'),policy=email.policy.default)
        rows.append({'id':mail['id'],'conversation':mail['id'],'subject':str(msg.get('Subject','')),'from':str(msg.get('From','')),'date':'2026-12-26T01:00:00+00:00','unread':True,'message':msg})
    return rows[::-1] if 'order' in FAIL else rows
def describe_gmail(row,length):
    return dict({k:v for k,v in row.items() if k!='message'},body=row['message'].get_content().strip()[:length])
def gmail_message(client,message_id):
    if 'one' in FAIL:raise OSError('closed')
    uid=str(next(i for i,m in enumerate(MAILS) if m['id']==message_id)).encode();keep=set(FAIL);FAIL.clear()
    opened('one',[uid])
    try:return gmail_fetch(None,[uid],'BODY.PEEK[]')[0]
    finally:FAIL.update(keep)
'''


class SchoolBoxTests(unittest.TestCase):
    """12/25: 「要讓校外寄件人寄到學校信箱的信也一定會讀嗎？」「要，補上」"""
    def scan(self,mails,fail=(),**budget):
        import collect_mail
        code=CONNECTOR.replace('MAILS=[]','MAILS='+repr(mails),1).replace('FAIL=set()','FAIL=set('+repr(list(fail))+')',1)
        path=fixture_root()/'connector.py';path.write_text(code,encoding='utf-8')
        try:return collect_mail.collect(str(path),**budget)
        finally:
            log=path.with_suffix('.opened')
            self.opened=[line.split(' ') for line in log.read_text().splitlines()] if log.exists() else []

    def mail(self,number,sender,subject,body,school=True,resent=True):
        headers=[('Delivered-To','student+school@gmail.com' if school else 'student@gmail.com')]
        if resent:headers.append(('Resent-From','<400000000@cloud.fju.edu.tw>'))
        return dict(id=str(1000+number),headers=headers+[('From',sender),('To','someone@example.com'),('Subject',subject)],body=body)

    def test_outside_sender_to_the_school_address_is_read_and_stored(self):
        mails=[self.mail(1,'Lin <hr@company.example>','Interview slots','Please reply by 1/5.'),
               self.mail(2,'Lin <hr@company.example>','Interview slots again','Sent to Gmail itself.',school=False,resent=False),
               self.mail(3,'Lin <hr@company.example>','Forward without the resent header','Room 3.',resent=False),
               self.mail(4,'Lin <hr@company.example>','Resent to the plain address','Room 4.',school=False)]
        bundle=self.scan(mails)
        self.assertEqual({m['id'] for m in bundle['gmail']['messages']},{'1001','1003','1004'})
        self.assertEqual(bundle['gmail']['coverage']['school_box'],3)
        workflow=AcademicWorkflow(fixture_root());import_mail(workflow,bundle)
        self.assertEqual({(i['title'],i['description']) for i in workflow.inbox_items()},
            {('Interview slots','Please reply by 1/5.'),('Forward without the resent header','Room 3.'),
             ('Resent to the plain address','Room 4.')})

    def test_a_month_of_school_mail_is_read_whole(self):
        # Forwarding brings about four mails a day: with 40 bodies the scan was "incomplete" after ten days.
        import json
        mails=[self.mail(n,'elearn@mail.fju.edu.tw','Notice '+str(n),'Body of '+str(n)) for n in range(130)]
        private=[self.mail(500+n,'friend@example.com','Dinner '+str(n),'Private '+str(n),school=False,resent=False) for n in range(90)]
        mixed=[m for pair in zip(mails,private) for m in pair]+mails[90:]
        for fail in ((),('order',),('uid',),('batch',)):
            with self.subTest(fail=fail):
                bundle=self.scan(mixed,fail);gmail=bundle['gmail']
                self.assertEqual(gmail['errors'],[]);self.assertFalse(gmail['truncated'])
                self.assertEqual({m['id']:m['body'] for m in gmail['messages']},{str(1000+n):'Body of '+str(n) for n in range(130)})
                json.dumps(bundle)
                ways=[how for how,_ in self.opened if how=='one'] or ['batch']
                self.assertEqual(set(ways),{'one'} if fail in (('uid',),('batch',)) else {'batch'})
                if ways==['batch']:self.assertEqual(len(self.opened),6)
                # Nobody's private mail is opened on the way.
                self.assertEqual({i for _,ids in self.opened for i in ids.split(',')},{m['id'] for m in mails})

    def test_a_body_not_reached_this_time_does_not_wipe_the_one_read_before(self):
        mails=[self.mail(n,'elearn@mail.fju.edu.tw','Notice '+str(n),'Due 1/'+str(n+1)) for n in range(4)]
        workflow=AcademicWorkflow(fixture_root());import_mail(workflow,self.scan(mails))
        before={i['key']:(i['source_revision'],i['description']) for i in workflow.inbox_items()}
        import_mail(workflow,self.scan(mails,body_budget=1))
        import_mail(workflow,self.scan(mails,fail=('batch','one')))
        self.assertEqual({i['key']:(i['source_revision'],i['description']) for i in workflow.inbox_items()},before)
        self.assertEqual(len(before),4);self.assertTrue(all(d.startswith('Due 1/') for _,d in before.values()))


if __name__=='__main__':unittest.main()
