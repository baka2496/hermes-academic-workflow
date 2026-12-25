"""Exam reminders, merged notices, rooms and the evening message.

12/18 and 12/21: two final exams passed without any reminder. 12/24: one exam filled four of the five lines."""
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import json
import unittest

import brief,buttons,evening,focus,publisher
from operations import import_school,interpret_pending,rate_undated
from publisher import prepare_digest,prepare_evening,prepare_health,scheduler_outcome
from test_workflow import Transport,fixture_root
from workflow import AcademicWorkflow

CONFIG={'daily_hour':8,'preparation_enabled':False,'always_send_daily':True}
T=lambda day,hhmm:'2026-12-'+day+'T'+hhmm+':00+08:00'


class Phone(Transport):
    def __init__(self):super().__init__();self.retry_file=False;self.keyboards=[]
    def send_text(self,text,buttons=None):self.keyboards.append(buttons);return super().send_text(text)


def course_row(name,byday,start,end,room,**rec):
    return dict(type='course',name=name,location='輔仁大學 '+room,start='2026-09-14T'+start+':00+08:00',end='2026-09-14T'+end+':00+08:00',
        recurrence=dict(rrule='FREQ=WEEKLY;BYDAY='+byday+';UNTIL=20270116T155959Z',**rec))


def calendar_file(root,events):
    path=root/'calendar.json';path.write_text(json.dumps(dict(events=events),ensure_ascii=False),encoding='utf-8');return str(path)


TIMETABLE=[course_row('固態物理導論','MO','09:10','12:00','ES407',excluded_dates=['2026-12-07']),
    course_row('體育','MO','13:40','15:30','PE014 籃球場'),course_row('作業系統','TU','13:40','16:30','BS440'),
    course_row('電磁學（三）','TH','18:40','20:30','PH116'),
    course_row('國際關係與亞太現勢','FR','10:10','12:00','ES517',excluded_dates=['2026-12-25'])]
SCHOOL=[dict(type='school_holiday',name='校慶補假',start='2026-12-07T00:00:00+08:00',end='2026-12-07T23:59:59+08:00',all_day=True),
    dict(type='school_holiday',name='行憲紀念日（放假一日）',start='2026-12-25T00:00:00+08:00',end='2026-12-25T23:59:59+08:00',all_day=True),
    dict(type='class_suspension',name='子夜彌撒晚上停課',start='2026-12-24T17:40:00+08:00',end='2026-12-24T22:30:00+08:00',all_day=False),
    dict(type='exam_period',name='學期考試',date_range=dict(start_date='2026-12-28',end_date='2026-12-31'))]


class Case(unittest.TestCase):
    def setUp(self):
        self.w=AcademicWorkflow(fixture_root())
        self.config=dict(CONFIG,annual_calendar=calendar_file(self.w.root,TIMETABLE+SCHOOL))
        self.posts={}

    def post(self,id,title,course='固態物理導論',*,due=None,quote='',action='參加期末考',text='',published='2026-12-13T18:00:00+08:00',kind='announcement',actionable=True,**extra):
        """One announcement (or mail) as the reader stored it."""
        source='mail:gmail' if kind=='email' else 'tronclass'
        rows=self.posts.setdefault(kind,[]);rows.append(dict(id=id,kind=kind,title=title,course=course,description=text,published_at=published,needs_interpretation=True))
        self.w.ingest(source,kind,rows,complete=True)
        item=next(x for x in self.w.inbox_items() if x['key']==source+'|'+id)
        note=dict(actionable=actionable,action=action,confidence='needs_check' if due else 'verified',**extra)
        if due:note.update(due_at=due,due_quote=quote)
        self.w.annotate(item['key'],item['source_revision'],note)
        return item['key']

    def homework(self,id,title,due,course='作業系統',**extra):
        rows=self.posts.setdefault('homework',[]);rows.append(dict(id=id,kind='homework',title=title,course=course,due_at=due,submitted=False,closed=False,**extra))
        self.w.ingest('tronclass','homework',rows,complete=True);return 'tronclass|'+id

    def rows(self,now):
        return focus.tidy(self.w.agenda(now=now),slots=publisher.timetable(self.config,now),now=now)

    def digest(self,now):
        state=prepare_digest(self.w,self.config,now=now)['state'];phone=Phone()
        self.w.publish(phone,now=now,kinds={'digest'},limit=2)
        return state,phone

    def night(self,now):
        state=prepare_evening(self.w,self.config,now=now)['state'];phone=Phone()
        self.w.publish(phone,now=now,kinds={'digest'},limit=2)
        return state,phone.texts[0] if phone.texts else ''


class ExamReminderTests(Case):
    def test_exam_announced_in_a_notice_is_reminded_the_day_before_and_that_morning(self):
        self.post('a1','期末考 時間及試場教室',due=T('28','09:10'),quote='12/28(一) 固態物理導論 >>借用ES805、ES806')
        self.digest(T('26','08:00'))
        _,phone=self.digest(T('27','08:00'))
        self.assertIn('今天、明天\n**固態物理｜期末考**\n明天 09:10・待核對\n📍 ES805、ES806',phone.texts[0])
        self.assertEqual(self.digest(T('27','09:15'))[1].texts,[]) # the morning card was the day-before reminder
        self.assertEqual(self.digest(T('28','03:15'))[1].texts,[]) # never at 03:10
        _,phone=self.digest(T('28','07:00'))
        self.assertIn('今天 09:10',phone.texts[0])

    def test_exam_with_only_a_date_stays_on_that_day(self):
        # 12/18: stored as 12/18 00:00, it read "12/17 24:00" and was gone from the card on 12/18 itself.
        self.post('a1','再提醒12/18期末考筆試 注意事項','國際關係與亞太現勢',due=T('18','00:00'),quote='12/18期末考')
        row=self.rows(T('17','20:00'))[0]
        self.assertEqual((row['title'],focus.when_text(row,focus.local(T('17','20:00')))),('期末考','明天，時間沒公告'))
        text=self.digest(T('18','07:00'))[1].texts[0]
        self.assertIn('**國際關係｜期末考**\n今天，時間沒公告・待核對\n📍 平常 10:10–12:00・ES517',text)
        self.assertNotIn('24:00',text)
        self.assertEqual(focus.visible(self.rows(T('18','12:30')),focus.local(T('18','12:30'))),[]) # over once that class ended

    def test_exam_date_written_only_in_the_title_is_used(self):
        # 12/20 22:44: "12/21(一)上課通知 … 提前進行期末考" had no date field and was only counted, never shown.
        self.post('a1','12/21(一)上課通知','體育',action='於 12/21 上體育課參加期末考',text='本週會提前進行期末考，測驗項目見附件。',published=T('20','22:29'))
        row=self.rows(T('20','22:50'))[0]
        self.assertTrue(row['all_day']);self.assertEqual((focus.due_day(row).isoformat(),row['confidence']),('2026-12-21','needs_check'))
        self.assertIn('時間沒公告',self.night(T('20','22:50'))[1])

    def test_a_date_that_is_not_the_exam_day_is_not_guessed(self):
        self.post('a1','12/21(三)期末考通知','體育',published=T('20','22:29')) # 12/21 is a Monday
        self.post('a2','12/13 期末考公告','作業系統',published=T('13','09:00')) # the day it was posted
        self.post('a3','期末考範圍','相對論',text='期末考考第一到五章。講義請在12/20前領取。') # another deadline
        self.post('a4','12/21、12/22 期末考','電磁學（三）',published=T('20','09:00')) # two days
        self.assertEqual([x.get('due_at') for x in self.rows(T('20','23:00'))],[None]*4)

    def test_numbers_that_only_look_like_dates_are_ignored(self):
        # Review 12/24: in December "1.5 小時" became an exam on 1/5.
        texts=('期末考 1.5 小時','期末考範圍 1.2 節','期末考佔 1/3','期末考 2025/12/28','期末考 114/12/28','期末考 1/2/3')
        for n,title in enumerate(texts):self.post('a'+str(n),title,'課'+str(n),published=T('20','09:00'))
        self.assertEqual({x['title']:x.get('due_at') for x in self.rows(T('20','23:00')) if x.get('due_at')},{})
        for n,title in enumerate(('期末考 115/12/28','期末考 2026.12.28','期末考 12.28(一)','期末考 12月28日')):self.post('b'+str(n),title,'乙'+str(n),published=T('20','09:00'))
        self.assertEqual([focus.due_day(x).isoformat() for x in self.rows(T('20','23:00')) if x.get('due_at')],['2026-12-28']*4)

    def test_around_a_date_is_still_a_date(self):
        # Review 12/24: 「約」 before a date is "around", not a share of the grade.
        for n,title in enumerate(('期末考約 12/28','期末考約在12/28','期末考約 12月28日','期末考約 2026/12/28')):self.post('d'+str(n),title,'丁'+str(n),published=T('20','09:00'))
        self.post('e1','期末考約佔 1/3','戊',published=T('20','09:00'))
        self.assertEqual([focus.due_day(x).isoformat() for x in self.rows(T('20','23:00')) if x.get('due_at')],['2026-12-28']*4)

    def test_notice_does_not_reopen_an_exam_that_is_over_or_done(self):
        # Review 12/24: a date-only notice (until 23:59) replaced the finished TronClass exam.
        native=dict(id='e1',kind='exam',title='第九次考試',course='中華服飾設計與文化',due_at=T('28','15:40'),submitted=False,closed=False)
        self.w.ingest('tronclass','exam',[native],complete=True)
        self.post('a1','12/28 考試提醒','中華服飾設計與文化',due=T('28','00:00'),quote='12/28')
        row=self.rows(T('28','12:00'))
        self.assertEqual([(x['title'],x['due_at'],x['notices']) for x in row],[('第九次考試',T('28','15:40'),2)])
        self.assertEqual(focus.visible(self.rows(T('28','16:00')),focus.local(T('28','16:00'))),[])
        self.w.ingest('tronclass','exam',[dict(native,submitted=True)],complete=True)
        self.assertEqual(focus.visible(self.rows(T('28','12:00')),focus.local(T('28','12:00'))),[])

    def test_date_only_notice_is_compared_on_its_own_day(self):
        self.homework('h1','作業5',T('15','00:00')) # TronClass writes "end of 12/14" this way
        self.post('a2','補充','作業系統',due=T('14','00:00'),quote='12/14',alias_of='tronclass|h1',action='交作業')
        self.assertNotIn('deadline_conflicts',self.w.agenda(now=T('10','08:00'))[0])
        self.post('a3','更正','作業系統',due=T('13','00:00'),quote='12/13',alias_of='tronclass|h1',action='交作業')
        self.assertIn('deadline_conflicts',self.w.agenda(now=T('10','08:00'))[0])

    def test_overview_file_agrees_with_the_card(self):
        from operations import export_agenda
        self.post('a1','再提醒12/18期末考筆試','國際關係與亞太現勢',due=T('18','00:00'),quote='12/18');self.homework('h1','作業4',T('19','00:00'))
        page=lambda now:export_agenda(self.w,now=now,slots=publisher.timetable(self.config,now)).read_text(encoding='utf-8')
        text=page(T('18','09:00'))
        self.assertIn('12/18（沒寫幾點）',text);self.assertIn('12/18 24:00',text);self.assertIn('平常 10:10–12:00・ES517',text)
        after=page(T('18','12:30')).split('## 過期／已關閉項目')[1];self.assertIn('期末考：12/18（沒寫幾點）；考試時間已過',after);self.assertNotIn('23:59',after)

    def test_course_view_and_notification_show_the_same_class_time_and_room(self):
        self.post('a1','再提醒12/18期末考筆試','國際關係與亞太現勢',due=T('18','00:00'),quote='12/18')
        now=T('16','08:00');clock=focus.local(now);where='📍 平常 10:10–12:00・ES517'
        self.assertIn(where,brief.course(self.w,'國際關係與亞太現勢',now=now,slots=publisher.timetable(self.config,now))['text'])
        self.assertIn(where,publisher.digest_caption(self.rows(now),clock,header='x',shown=5)) # only in 接下來
        self.assertIn(where,publisher.digest_message(self.rows(now),clock,header='x',shown=5))
        self.assertEqual(publisher.digest_card_spec(self.rows(now),clock,header='x',shown=5)['sections'][0]['items'][0]['place'],where[2:].strip())

    def test_explicit_midnight_and_tronclass_midnight_are_kept(self):
        self.post('a1','線上測驗','體育',due=T('19','00:00'),quote='12/18 24:00 前',action='完成線上測驗')
        self.homework('h1','作業4',T('19','00:00'))
        self.assertEqual({focus.when_text(x,focus.local(T('10','08:00'))) for x in self.rows(T('10','08:00'))},{'12/18（五）24:00'})

    def test_notice_without_time_does_not_contradict_the_exam_entry(self):
        self.w.ingest('tronclass','exam',[dict(id='e1',kind='exam',title='1214第九次考試',course='中華服飾設計與文化',due_at=T('14','15:40'),submitted=False,closed=False)],complete=True)
        self.post('a1','下週考試','中華服飾設計與文化',due=T('14','00:00'),quote='12/14',alias_of='tronclass|e1')
        self.assertNotIn('deadline_conflicts',self.w.agenda(now=T('10','08:00'))[0])
        self.post('a2','考試改期','中華服飾設計與文化',due=T('15','00:00'),quote='12/15',alias_of='tronclass|e1')
        self.assertIn('deadline_conflicts',self.w.agenda(now=T('10','08:00'))[0])

    def test_no_reminder_rings_during_another_exam(self):
        self.post('a1','期末考',due=T('28','09:10'),quote='x');self.post('a2','期末考試','中華服飾設計與文化',due=T('28','15:40'),quote='x')
        self.digest(T('28','07:00'))
        self.assertEqual(self.digest(T('28','09:45'))[0],'waiting_exam_over')
        self.assertIn('今天 15:40',self.digest(T('28','11:05'))[1].texts[0])

    def test_unknown_deadline_before_dawn_still_rings(self):
        self.digest(T('27','08:00')) # nothing yet
        self.homework('h1','作業7',T('28','07:30'))
        self.assertEqual(self.digest(T('28','02:00'))[0],'prepared')


class MergeTests(Case):
    def four_notices(self):
        line='12/28(一) D2-D4 固態物理導論 >>借用ES805、ES806'
        body='期中考借用教室如下： '+line+' 12/29(二) D2-D4 電磁學(一) ES408(原教室) 、ES407'
        for n,(title,day) in enumerate([('期末考 時間及試場教室','13'),('期末考 時間及試場教室--第二次公告','18'),('期末考 時間及試場教室 第三次公告','24')]):
            self.post('a'+str(n),title,due=T('28','09:10'),quote=line,text=body,published=T(day,'15:00'))
        self.post('m1','[公告]【固態物理導論】期末考 時間及試場教室 第三次公告','',due=T('28','09:10'),quote=line,text=body,kind='email',published=T('24','07:37'))

    def test_every_notice_of_one_exam_is_one_line_with_its_own_room(self):
        self.four_notices()
        rows=self.rows(T('24','21:00'))
        self.assertEqual([(x['title'],x['place'],x['notices'],x['kind']) for x in rows],[('期末考','ES805、ES806',4,'announcement')])
        # Another notice of the same exam is not a new reminder; a moved exam is.
        before=rows[0]['id'];self.post('a9','期末考 時間及試場教室 第四次公告',due=T('28','09:10'),quote='x',published=T('25','15:00'))
        self.assertEqual([x['id'] for x in self.rows(T('25','21:00'))],[before])
        self.post('a10','期末考改時間',due=T('28','13:40'),quote='x',published=T('26','15:00'))
        self.assertEqual(len(self.rows(T('26','21:00'))),2)

    def test_brief_course_view_and_overview_show_the_same_single_line(self):
        self.four_notices()
        built=brief.build(self.config,self.w,now=T('24','21:00'))
        self.assertEqual(built['text'].count('期末考'),1);self.assertIn('**固態物理｜期末考**\n12/28（一）09:10・待核對\n📍 ES805、ES806',built['text']) # an exam says what time
        self.assertIn('• 期末考｜12/28（一）09:10\n  📍 ES805、ES806',brief.course(self.w,'固態物理導論',now=T('24','21:00'))['text'])
        self.digest(T('25','08:00'))
        overview=(self.w.root/'exports/學業總覽.md').read_text(encoding='utf-8')
        self.assertEqual(overview.count('| 12/28 09:10'),1);self.assertIn('地點 ES805、ES806',overview)

    def test_mail_copy_joins_its_announcement_but_other_mail_does_not(self):
        self.post('a1','期末展覽與心得報告說明','中華服飾設計與文化',due='2027-01-15T23:59:00+08:00',quote='1月15日',action='寫心得',published=T('23','20:34'))
        self.post('m1','[公告]【中華服飾設計與文化】期末展覽與心得報告說明','',kind='email',action='寫心得',published=T('24','00:25'))
        self.post('m2','[公告]【中華服飾設計與文化】期末展覽與心得報告說明','',kind='email',action='寫心得',published=T('05','00:25'))
        self.assertEqual(sorted(x['notices'] for x in self.rows(T('24','21:00'))),[1,2])

    def test_room_is_never_taken_from_another_class(self):
        self.post('a1','期末考',due=T('28','09:10'),quote='12/28 期末考',text='12/28 期末考。電磁學在 ES408，力學在 ES407。')
        row=self.rows(T('24','21:00'))[0]
        self.assertEqual((row['place'],focus.place_text(row)),('','沒寫地點（平常：ES407）'))
        self.assertEqual(focus.place(dict(kind='announcement',title='期末考',description='在 ES1017 考',due_quote='')),'ES1017')
        self.assertEqual(focus.place(dict(kind='announcement',title='期末考',description='在中美堂前集合',place='中美堂前')),'中美堂前')

    def test_what_counts_as_an_exam(self):
        yes=[('期末考試與補考相關規定',''),('提醒12/18日 國關課期末考注意事項',''),('12/21(一)上課通知','於 12/21 參加期末考')]
        no=[('關於11/6期中考的請假和補考',''),('期中考成績公告',''),('國關課 期中報告 評分標準 公告','可在期末考當天重新繳交新的期中報告'),('10/5上課公告','今天未完成測驗須補繳')]
        for title,action in yes:self.assertTrue(focus.is_exam(dict(kind='announcement',title=title,action=action)),title)
        for title,action in no:self.assertFalse(focus.is_exam(dict(kind='announcement',title=title,action=action)),title)

    def test_reader_keeps_only_a_place_printed_in_the_notice(self):
        self.w.ingest('tronclass','announcement',[dict(id=n,kind='announcement',title='期末考',description='12/28 在 ES805 考',course='固態物理導論',needs_interpretation=True) for n in 'ab'],complete=True)
        class Model:
            def json(self,prompt,data):
                assert '當天 00:00' in prompt and 'place' in prompt
                return dict(items=[dict(key=x['key'],actionable=True,action='應考',due_at=T('28','00:00'),due_quote='12/28',alias_of=None,confidence='verified',
                    place='ES805' if x['key'].endswith('a') else 'ES999') for x in data['items']])
        interpret_pending(self.w,Model(),now=T('20','08:00'))
        self.assertEqual({x['id']:x['annotation'].get('place') for x in self.w.inbox_items()},{'a':'ES805','b':None})


class EveningTests(Case):
    def test_tomorrow_lists_exam_class_and_deadline_once(self):
        self.post('a1','期末考',due=T('28','09:10'),quote='12/28 ES805');self.homework('h1','作業6',T('29','00:00'))
        state,text=self.night(T('27','21:00'))
        self.assertEqual(state,'prepared')
        self.assertEqual(text,'**🌙 明天 12/28（一）**\n1 場考試、1 堂課未確認、1 項截止\n📝 考試\n**固態物理｜期末考**\n09:10・待核對\n📍 ES805\n\n'
            '🏫 上課\n**13:40–15:30｜體育**\n考試週，有沒有課未確認\n📍 平常 PE014 籃球場\n\n📌 明天截止\n**作業系統｜作業6**\n24:00 截止')
        self.assertEqual(self.night(T('27','21:05'))[1],'')
        self.assertEqual(self.digest(T('27','21:10'))[1].texts,[]) # already told

    def test_only_conflicting_dates_get_a_closing_note(self):
        clock=focus.local(T('27','21:00'));base=dict(course='資料庫',kind='homework',due_at=T('28','23:59'))
        def notes(*rows):
            plan=dict(day=focus.local(T('28','09:00')).date(),exams=[],classes=[],due=list(rows),off='',calendar_error='')
            return evening.card(plan,clock,lambda x:publisher._card_due_parts(x,clock),brief.short_course)['notes']
        conflict=dict(base,title='專題',confidence='needs_check',deadline_conflicts=[T('28','23:59'),T('30','23:59')]);unchecked=dict(base,title='心得',confidence='needs_check')
        self.assertEqual(notes(conflict),['⚠️ 日期矛盾：請核對原公告'])
        self.assertEqual(notes(unchecked),[]) # 待核對 is already on the item
        self.assertEqual(notes(conflict,unchecked),['⚠️ 日期矛盾：請核對原公告'])
        self.assertEqual(notes(dict(base,title='作業',confidence='verified')),[])

    def test_holiday_is_said_and_an_empty_day_is_silent(self):
        self.assertEqual(self.night(T('24','21:00'))[1],'**🌙 明天 12/25（五）**\n🎉 行憲紀念日（放假一日），不用上課')
        self.assertEqual(self.night(T('25','21:00')),('nothing_tomorrow','')) # Saturday
        self.assertEqual(self.night(T('26','20:55'))[0],'waiting_evening')

    def test_notification_marks_an_unchecked_exam_and_mixed_classes(self):
        self.post('a1','期末考',due=T('28','09:10'),quote='12/28 ES805')
        def caption(now):
            calendar=brief.calendar(self.config,'',now=now);plan=evening.plan(self.rows(now),calendar,focus.local(now))
            return evening.caption(plan,publisher.item_label,brief.short_course)
        self.assertIn('考試 09:10 固態物理｜期末考（ES805，待核對）',caption(T('27','21:00')))
        plan=dict(day=focus.local(T('28','09:00')).date(),exams=[],due=[],off='',classes=[dict(name='甲',time='09:10–10:00',note='停課：x',cancelled=True),dict(name='乙',time='13:40–15:30',note=evening.UNSURE['exam_period'],cancelled=False)])
        said=lambda *classes:evening.caption(dict(plan,classes=[dict(plan['classes'][0],note=n,cancelled=c) for n,c in classes]),publisher.item_label,brief.short_course)
        self.assertIn('平常有 2 堂課，有的停課、有的未確認',said(('停課：甲',True),('考試週未確認',False)))
        self.assertIn('平常有 2 堂課，全部停課',said(('停課：甲',True),('停課：乙',True)))
        self.assertIn('平常有 2 堂課，有沒有課未確認',said(('考試週未確認',False),('彈性週未確認',False)))
        self.assertIn('平常有 2 堂課，停課：甲',said(('停課：甲',True),('停課：甲',True)))

    def test_partial_suspension_and_ordinary_day(self):
        self.assertIn('**18:40–20:30｜電磁學**\n停課：子夜彌撒晚上停課',self.night(T('23','21:00'))[1])
        self.assertIn('｜作業系統**\n📍 BS440',self.night(T('21','21:00'))[1])

    def test_classes_end_with_the_semester(self):
        self.assertEqual(prepare_evening(self.w,self.config,now='2027-01-17T21:00:00+08:00')['state'],'nothing_tomorrow')

    def test_late_start_reports_an_exam_but_not_an_ordinary_day(self):
        self.assertEqual(self.night(T('21','23:30'))[0],'too_late')
        self.post('a1','期末考','作業系統',due=T('22','13:40'),quote='x')
        self.assertEqual(self.night(T('21','23:35'))[0],'prepared')

    def test_phone_width_and_failed_send_is_retried(self):
        self.post('a1','期末考',due=T('28','09:10'),quote='12/28 ES805、ES806')
        class Down(Phone):
            def send_text(self,text,buttons=None):raise ValueError('rejected')
        prepare_evening(self.w,self.config,now=T('27','21:00'));self.w.publish(Down(),now=T('27','21:00'),kinds={'digest'})
        self.assertEqual(self.night(T('27','21:10'))[0],'delivery_backoff')
        text=self.night(T('27','21:35'))[1];self.assertIn('期末考',text)
        for line in text.splitlines():self.assertLessEqual(publisher.width(line.replace('**','')),publisher.PHONE_LINE,line)

    def test_unreadable_timetable_is_named_not_hidden(self):
        self.config['annual_calendar']=str(self.w.root/'missing.json')
        self.assertEqual(self.night(T('27','21:00'))[0],'nothing_tomorrow')
        self.post('a1','期末考',due=T('28','09:10'),quote='x')
        self.assertIn('課表讀不到',self.night(T('27','21:05'))[1])


class SetupCheckTests(Case):
    def test_doctor_names_a_missing_or_finished_timetable_and_missing_buttons(self):
        import academic
        def failed():
            with patch('publisher.hermes_compat',return_value=([],{'problems':[],'checked':60})):
                checks=academic.doctor(dict(self.config,hermes_root=str(self.w.root)),self.w,probe=False)['checks']
            return {c['name'] for c in checks if not c['ok']}&{'timetable','card_buttons'}
        with patch('academic.iso',lambda *a:T('24','12:00')):
            self.assertEqual(failed(),{'card_buttons'});self.w.set_meta('buttons_ready',True);self.assertEqual(failed(),set())
        with patch('academic.iso',lambda *a:'2027-02-20T12:00:00+08:00'):self.assertEqual(failed(),{'timetable'})
        self.config['annual_calendar']=str(self.w.root/'missing.json')
        with patch('academic.iso',lambda *a:T('24','12:00')):self.assertEqual(failed(),{'timetable'})

    def test_notification_text_names_the_room_and_how_many(self):
        self.post('a1','期末考',due=T('28','09:10'),quote='ES805');self.homework('h1','作業6',T('28','23:59'))
        clock=focus.local(T('27','08:00'));text=publisher.digest_caption(focus.visible(self.rows(T('27','08:00')),clock),clock,header='📚 今日學業',shown=5)
        self.assertTrue(text.startswith('📚 今日學業｜最近：固態物理｜期末考（明天 09:10，日期待核對）\n📍 ES805\n今天、明天共 2 項'),text)


class ButtonTests(Case):
    def setUp(self):
        super().setUp();self.w.set_meta('buttons_ready',True)
        self.post('a1','期末考',due=T('28','09:10'),quote='ES805');self.homework('h1','作業6',T('28','23:59'))

    def tap(self,board,text,now):
        data=next(b['callback_data'] for row in board['inline_keyboard'] for b in row if text in b['text'])
        self.assertLessEqual(len(data.encode()),64)
        return buttons.press(self.w,data.partition(':')[2],now=now)

    def card(self,now):return self.digest(now)[1].keyboards[0]

    def titles(self,now):return [x['title'] for x in focus.visible(self.rows(now),focus.local(now))]

    def test_done_asks_which_one_then_hides_it_everywhere_and_can_be_undone(self):
        now=T('27','08:00');board=self.card(now)
        self.assertEqual([b['text'] for b in board['inline_keyboard'][0]],['✅ 做完了','🙅 不用管','⏰ 晚點提醒'])
        said,board=self.tap(board,'做完了',now);self.assertEqual(said,'是哪一項？')
        said,board=self.tap(board,'作業6',now);self.assertIn('TronClass 沒有更動',said)
        self.assertEqual(self.titles(now),['期末考']);self.assertNotIn('作業6',brief.build(self.config,self.w,now=now)['text'])
        self.assertNotIn('作業6',self.night(T('27','21:00'))[1])
        self.homework('h2','新作業',T('30','23:59')) # a refreshed source does not bring it back
        self.assertNotIn('作業6',self.titles(now))
        self.tap(board,'復原：作業系統｜作業6',now);self.assertIn('作業6',self.titles(now))

    def test_dismissed_exam_covers_later_notices_but_not_a_new_time(self):
        now=T('26','08:00');board=self.card(now)
        _,board=self.tap(board,'不用管',now);self.tap(board,'期末考',now)
        self.post('a2','期末考 第二次公告',due=T('28','09:10'),quote='x',published=T('26','15:00'))
        self.assertEqual(self.titles(now),['作業6'])
        self.post('a3','期末考改時間',due=T('28','13:40'),quote='x',published=T('26','16:00'))
        self.assertEqual(sorted(self.titles(now)),['作業6','期末考'])

    def test_dismissed_exam_returns_when_the_teacher_edits_the_same_notice(self):
        now=T('26','08:00');board=self.card(now)
        _,board=self.tap(board,'不用管',now);self.tap(board,'期末考',now);self.assertEqual(self.titles(now),['作業6'])
        self.posts['announcement'][0].update(description='改到 12/28 13:40');self.w.ingest('tronclass','announcement',self.posts['announcement'],complete=True)
        item=next(x for x in self.w.inbox_items() if x['key']=='tronclass|a1')
        self.w.annotate(item['key'],item['source_revision'],dict(actionable=True,action='參加期末考',confidence='needs_check',due_at=T('28','13:40'),due_quote='12/28 13:40'))
        self.assertEqual(sorted(self.titles(now)),['作業6','期末考'])

    def test_later_is_quiet_until_then_and_rings_once(self):
        now=T('28','08:00');board=self.card(now)
        _,board=self.tap(board,'晚點提醒',now);said,board=self.tap(board,'作業6',now);self.assertEqual(said,'什麼時候提醒？')
        said,_=self.tap(board,'今晚 8 點',now);self.assertEqual(said,'⏰ 今天 20:00 再提醒：作業系統｜作業6')
        self.assertEqual(self.digest(T('28','18:30'))[1].texts,[]) # its 6-hour reminder waits
        text=self.digest(T('28','20:00'))[1].texts[0];self.assertTrue(text.startswith('**⏰ 你要我提醒的**'));self.assertIn('作業6',text)
        self.assertEqual(self.digest(T('28','20:10'))[1].texts,[])

    def test_later_never_falls_at_night_or_after_the_deadline(self):
        at=lambda code,now,due:buttons.remind_at(code,focus.local(now),dict(starts=due))
        self.assertEqual(at('3h',T('20','19:59'),T('28','09:10')).isoformat(),T('20','22:59'))
        for asked in ('20:00','20:30','23:00'):self.assertIsNone(at('3h',T('20',asked),T('28','09:10')),asked) # 23:00 or later
        self.assertIsNone(at('am',T('27','21:00'),'2026-12-28')) # a bare date is that day's start
        self.assertIsNone(at('am',T('27','21:00'),T('28','07:30')));self.assertIsNone(at('pm',T('27','21:00'),None))

    def test_only_times_still_possible_are_offered(self):
        # Live 12/24 22:02: 「今晚 8 點」 was offered although it had passed.
        now=T('27','08:00');row=[x for x in self.rows(now) if x['exam']];card=buttons.store(self.w,row,publisher.item_label,now=now)
        offered=lambda at:[b['text'] for r in buttons.press(self.w,card+':s:0',now=at)[1]['inline_keyboard'] for b in r]
        self.assertEqual(offered(T('27','12:00')),['3 小時後','今晚 8 點','明早 8 點','‹ 返回'])
        self.assertEqual(offered(T('27','22:00')),['明早 8 點','‹ 返回'])
        self.assertEqual(offered(T('28','08:30')),['✅ 做完了','🙅 不用管','⏰ 晚點提醒']) # nothing left to choose: keep the buttons
        self.assertIn('來不及',buttons.press(self.w,card+':s:0',now=T('28','08:30'))[0])

    def test_single_item_needs_no_question_and_old_or_broken_buttons_answer(self):
        now=T('27','08:00')
        row=[x for x in self.rows(now) if x['exam']];card=buttons.store(self.w,row,publisher.item_label,now=now)
        self.assertIn('記下了',buttons.press(self.w,card+':d',now=now)[0])
        self.assertIn('都處理完了',buttons.press(self.w,card+':x',now=now)[0])
        for bad in ('nope:d','',card+':d:99',card+':zz','keyboard:'):self.assertTrue(buttons.press(self.w,bad,now=now)[0],bad)

    def test_no_buttons_until_the_gateway_can_answer_them(self):
        import plugin
        tools=dict(register_hook=lambda s,n,h:None,register_tool=lambda s,**k:None)
        with patch.object(plugin,'load',return_value=({},self.w)):
            plugin.register(type('Old',(),tools)());self.assertIsNone(self.card(T('27','08:00')))
            seen={};new=type('New',(),dict(tools,register_sdk_button=lambda s,prefix,press:seen.update({prefix:press})))
            with patch.object(publisher.TelegramTransport,'credentials',lambda s:('t','42')),patch.object(publisher.TelegramTransport,'edit_buttons',lambda s,m,b:1/0):
                plugin.register(new());self.assertTrue(self.w.get_meta('buttons_ready'))
                card=buttons.store(self.w,[x for x in self.rows(T('27','08:00')) if x['exam']],publisher.item_label,now=T('27','08:00'))
                tap=lambda chat:seen['acad'](type('Tap',(),dict(chat_id=chat,payload=card+':x',message_id='7'))())
                self.assertIn('只給本人',tap('99'));self.assertEqual(self.w.owner_marks(),{})
                self.assertIn('不再提',tap('42')) # stored, although the keyboard could not be redrawn
            taken=type('Taken',(),dict(tools,register_sdk_button=lambda s,p,f:1/0));plugin.register(taken())
            self.assertIsNone(self.w.get_meta('buttons_ready')) # tools still registered, only the buttons are off

    def test_keyboard_reaches_telegram_with_text_and_photo(self):
        transport=publisher.TelegramTransport({});transport._credentials=('t','42');sent=[]
        transport.request=lambda method,data,kind='application/json':sent.append((method,data.decode('utf-8','replace'))) or dict(message_id=1,photo=[1])
        board=dict(inline_keyboard=[[dict(text='✅ 做完了',callback_data='acad:x:d')]])
        png=self.w.root/'p.png';png.write_bytes(b'x')
        transport.send_text('a',buttons=board);transport.send_photo(png,'b',buttons=board);transport.edit_buttons('5',board);transport.send_text('plain')
        self.assertEqual(['acad:x:d' in d for _,d in sent],[True,True,True,False]);self.assertIn('name="reply_markup"',sent[1][1])


class OwnerTests(Case):
    ROSTER='座號　學號　姓名\n26           400000009 陳大文\n27           400000001 王小明\n    三'

    def setUp(self):
        super().setUp()
        import_school(self.w,dict(observed_at=T('18','08:00'),courses=[],snapshots=[],owner=dict(name='王小明',student_no='400000001')))
        self.homework('h1','報告',T('30','23:59'),'國際關係與亞太現勢')
        self.w.set_attachment_index('f1',item_key='x',course='國際關係與亞太現勢',filename='點名計分簿.pdf',kind='pdf',status='ok',content=self.ROSTER)

    def test_serial_question_is_answered_without_asking_who_you_are(self):
        # 12/18 10:19–11:30: three messages, because the bot asked for the name of the person it belongs to.
        text=brief.course(self.w,'國際關係與亞太現勢',query='我的序號是幾號',now=T('18','10:19'))['text']
        self.assertIn('👤 本人：王小明、學號 400000001',text);self.assertIn('點名計分簿.pdf：序號 27',text)
        for about_the_course in ('上課地點','成績比例','分數怎麼算','評分標準'):
            self.assertNotIn('👤',brief.course(self.w,'國際關係與亞太現勢',query=about_the_course,now=T('18','10:19'))['text'],about_the_course)
        self.assertIn('👤',brief.course(self.w,'國際關係與亞太現勢',query='成績',now=T('18','10:19'))['text'])

    def test_file_search_for_my_line_uses_the_student_number(self):
        self.post('a1','點名簿','國際關係與亞太現勢')
        asked=[]
        with patch('attachment_index.expand_search_terms',lambda q:(asked.append(q),([q],[]))[1]):
            for q in ('我的序號','序號','本人','成績','成績比例','第八章'):brief.read_attachment(self.config,self.w,'國際關係與亞太現勢','點名簿',q,run=lambda *a,**k:{},now=T('18','10:19'))
        self.assertEqual([x for x in asked if x],['400000001']*3+['成績','成績比例','第八章'])

    def test_table_row_shows_its_header_and_no_invented_serial(self):
        self.w.set_attachment_index('f2',item_key='x',course='量子物理(一)',filename='座位.jpg',kind='image',status='ok',content='| 排 | 左 | 右 |\n|---|---|---|\n| **1** | 400000001 | 400000002 |')
        self.assertEqual(brief.owner_rows(self.w,'量子物理(一)'),[dict(file='座位.jpg',row='| **1** | 400000001 | 400000002 |',head='| 排 | 左 | 右 |',serial='',by_number=True)])

    def test_group_or_seat_number_is_not_called_a_serial(self):
        # Review 12/24: the first number of a group list is the group.
        self.w.set_attachment_index('g1',item_key='x',course='體育',filename='分組名單.pdf',kind='pdf',status='ok',content='組別 學號 姓名\n3   400000001 王小明')
        self.w.set_attachment_index('g2',item_key='x',course='體育',filename='期中考.pdf',kind='pdf',status='ok',content='3   400000001 王小明\n甲\n7   400000001 王小明')
        self.assertEqual([(x['serial'],x['row']) for x in brief.owner_rows(self.w,'體育')],[('','3 400000001 王小明'),('','7 400000001 王小明'),('','3 400000001 王小明')])

    def test_file_with_only_the_name_is_searched_by_name(self):
        self.posts['announcement']=[dict(id='a1',kind='announcement',title='分組',course='體育',description='見附件',source_requirements=dict(attachments=[dict(id='f9',name='分組.pdf')]))]
        self.w.ingest('tronclass','announcement',self.posts['announcement'],complete=True)
        self.w.set_attachment_index('f9',item_key='tronclass|a1',course='體育',filename='分組.pdf',kind='pdf',status='ok',content='第三組 王小明 李四')
        found=brief.read_attachment(self.config,self.w,'體育','分組','我的組別',now=T('18','10:19'))
        self.assertTrue(found['matches'],found);self.assertIn('第三組 王小明',found['text'])

    def test_same_name_without_the_number_is_marked_and_absence_is_said(self):
        self.w.set_attachment_index('f3',item_key='x',course='體育',filename='分組.pdf',kind='pdf',status='ok',content='第三組 王小明 李四')
        self.homework('h2','分組作業',T('30','23:59'),'體育');self.homework('h3','作業',T('30','23:59'),'相對論')
        self.assertIn('只對到姓名，請核對',brief.course(self.w,'體育',query='我在哪一組',now=T('18','10:19'))['text'])
        self.assertIn('沒有出現本人',brief.course(self.w,'相對論',query='我的座位',now=T('18','10:19'))['text'])

    def test_failed_profile_read_keeps_the_identity_and_unknown_owner_adds_nothing(self):
        import_school(self.w,dict(observed_at=T('19','08:00'),courses=[],snapshots=[],owner={}))
        self.assertEqual(brief.owner(self.w),dict(name='王小明',student_no='400000001'))
        self.assertEqual(brief.owner_lines(AcademicWorkflow(fixture_root()),'體育'),[])

    def test_bot_is_told_not_to_ask(self):
        import plugin
        self.assertIn('不要反問姓名或學號',plugin.COURSE_RULE)


class TickTests(Case):
    def test_failed_evening_message_does_not_stop_the_daily_card_and_is_not_hidden(self):
        import academic,contextlib,sys,types
        order=[];done=lambda name,value=None:lambda *a,**k:(order.append(name),value)[1]
        estop=types.ModuleType('agent.estop');estop.is_engaged=lambda:False
        with patch.dict(sys.modules,{'agent':types.ModuleType('agent'),'agent.estop':estop}),patch('academic.commander_scope',lambda c:contextlib.nullcontext()),\
            patch('academic.sis_keepalive',done('sis')),patch('academic.collect_sources',done('collect')),patch('attachment_index.index_pending_attachments',done('index')),\
            patch('academic.Model'),patch('academic.NativeTasks'),patch('academic.interpret_pending',done('read')),patch('academic.export_agenda',done('export','x')),\
            patch('publisher.prepare_evening',side_effect=KeyError('broken')),patch('publisher.prepare_digest',done('digest',{})),\
            patch('publisher.prepare_health',done('health',{})),patch('publisher.TelegramTransport'),patch.object(self.w,'publish',done('publish',[])):
            with self.assertRaises(KeyError):academic.tick(dict(self.config,delivery_enabled=True),self.w)
        self.assertEqual(order[-3:],['digest','health','publish'])
        self.assertEqual(self.w.get_meta('last_tick')['evening'],{'state':'failed','error':'KeyError'})


class Rater:
    """Stands in for the model: answers by title, optionally differently the second time."""
    def __init__(self,answers,second=None):self.answers=answers;self.second=second or {};self.calls=[]
    def json(self,prompt,data):
        self.calls.append(data);table={**self.answers,**(self.second if len(self.calls)%2==0 else {})};items=[]
        for x in data['items']:
            importance,quote,label=table[x['title']]
            items.append(dict(key=x['key'],importance=importance,last_day_quote=quote,label=label,reason='理由'))
        return dict(items=items)


class UndatedTests(Case):
    """12/25 the owner on "9 項沒日期": "到底是什麼", "他能判斷哪些是重要的嗎"."""
    def brief(self,now):return brief.build(self.config,self.w,now=now)

    def test_names_what_matters_counts_the_rest_and_drops_what_is_over(self):
        self.homework('h1','作業6',T('30','23:59'))
        self.post('a1','課堂公告','桌球',action='補量基本動作',text='今日量基本動作，沒量的人之後要補繳。',published='2026-10-05T11:00:00+08:00')
        self.post('a2','分組時段調查','班級活動',action='填分組時段調查',text='請大家填時段',published=T('24','13:00'))
        self.post('a3','校園健走報名','桌球',action='報名校園健走',text='舉辦日期：115年12月16日(星期三) 17:00',published='2026-11-03T15:00:00+08:00')
        self.post('a4','志工招募','桌球',action='報名志工',text='歡迎參加',published=T('20','09:00'))
        model=Rater({'課堂公告':('must','今日','補量基本動作'),'分組時段調查':('should','','填分組時段調查'),'校園健走報名':('optional','舉辦日期：115年12月16日','報名校園健走'),'志工招募':('optional','','報名志工')})
        self.assertEqual(rate_undated(self.w,model,now=T('25','08:00')),{'rated':4,'over':1})
        out=self.brief(T('25','09:00'))
        self.assertEqual(out['text'],'14 天內 1 項，有興趣再看 1 項\n\n**作業系統｜作業6**\n12/30（三）・還有 5 天\n\n📝 沒寫期限\n**桌球｜補量基本動作**\n重要\n\n**班級活動｜填分組時段調查**')
        self.assertEqual([x['title'] for x in out['optional']],['報名志工'])
        self.homework('h2','作業9','2027-01-20T23:59:00+08:00');first=self.brief(T('25','09:00'))['text'].split('\n')[0]
        self.assertEqual(first,'14 天內 1 項，較晚 1 項、有興趣再看 1 項');self.assertLessEqual(brief.width(first),brief.PHONE_LINE)
        self.homework('h3','作業5',T('24','23:59')) # with something overdue the line is longer: break it where it reads well
        late=self.brief(T('25','09:00'))['text'].split('\n');self.assertEqual(late[:3],['14 天內 1 項、過期 1 項','較晚 1 項、有興趣再看 1 項',''])
        self.assertEqual(late[3:5],['⛔ 已過期・還沒完成','**作業系統｜作業5**'])
        none=self.brief('2027-01-01T09:00:00+08:00')['text'].split('\n')
        for line in late[:2]+none[:2]:self.assertLessEqual(brief.width(line),brief.PHONE_LINE,line)
        self.assertEqual(out['treated_as_over'],[dict(course='桌球',title='報名校園健走',why='2026-12-16 就結束了')])
        phone=self.digest(T('25','09:00'))[1];self.assertIn('另有 3 項，',phone.texts[0]) # the finished run no longer counts
        overview=(self.w.root/'exports/學業總覽.md').read_text(encoding='utf-8')
        self.assertIn('校園健走報名：待確認；機器人判斷已經過了：2026-12-16 就結束了',overview)

    def test_unrated_or_failed_leaves_everything_listed(self):
        self.post('a1','時段調查','導師時間',action='填表單',published=T('24','13:55'))
        class Down:
            count=0
            def json(self,*a):self.count+=1;raise RuntimeError('unavailable')
        down=Down()
        self.assertEqual(rate_undated(self.w,down,now=T('25','08:00'))['error_type'],'RuntimeError')
        self.assertEqual(rate_undated(self.w,down,now=T('25','08:05'))['state'],'waiting_retry');self.assertEqual(down.count,1)
        self.assertIn('📝 沒寫期限\n**導師時間｜時段調查**',self.brief(T('25','09:00'))['text'])
        self.assertEqual(rate_undated(self.w,Rater({'時段調查':('should','','填時段調查')}),now=T('25','08:16'))['rated'],1)
        self.assertIsNone(self.w.get_meta('rating_retry'))

    def test_this_friday_is_not_over_on_thursday(self):
        # Replay of 10/29: asked directly, the model said the purchase was closed one day early.
        self.post('a1','團購須知','海洋文化與現代社會',action='買圖冊',text='想買圖冊的人，本週五前找小老師登記。',published='2026-10-29T01:00:00+08:00')
        model=Rater({'團購須知':('optional','本週五','買圖冊')})
        for day,over in (('29',False),('30',False),('31',True)):
            rate_undated(self.w,model,now='2026-10-'+day+'T12:00:00+08:00')
            self.assertEqual(bool(self.w.agenda(now='2026-10-'+day+'T12:00:00+08:00')[0].get('moot')),over,day)
        self.assertEqual(len(model.calls),3) # nothing to ask on the 30th; on the 31st two separate answers

    def test_nothing_is_hidden_on_a_single_answer_an_invented_quote_or_a_make_up(self):
        def listed(title,text,answer,second=None):
            self.setUp();self.post('a1',title,'體育',action='參加',text=text,published='2026-11-03T15:00:00+08:00')
            rate_undated(self.w,Rater({title:answer},second and {title:second}),now=T('25','08:00'))
            return '沒寫期限' in self.brief(T('25','09:00'))['text']
        date='活動日期：12/16(三)'
        self.assertFalse(listed('路跑',date,('should','12/16(三)','路跑')))
        self.assertTrue(listed('路跑',date,('should','12/16(三)','路跑'),('should','','路跑')))
        self.assertFalse(listed('路跑','12/2 09:10 出發',('should','12/2 09:10 出發','路跑'))) # not 12/20
        self.assertTrue(listed('路跑','上週二發過單子',('should','上週二','路跑')))
        self.assertTrue(listed('路跑','歡迎參加',('should','12/16(三)','路跑')))
        self.assertTrue(listed('路跑',date+'，沒跑的人要補測',('must','12/16(三)','路跑')))
        self.assertTrue(listed('路跑','12/16(四)',('should','12/16(四)','路跑'))) # that day is a Wednesday: do not guess

    def test_last_day_may_come_from_the_sibling_notice(self):
        self.post('a1','趣味賽報名連結','桌球',action='報名趣味賽',text='1.個人 2.團體',published='2026-11-09T12:00:00+08:00')
        self.post('a2','全系趣味賽規程公告','桌球',action='',actionable=False,text='報名至115年11月13日（週五）17時為止',published='2026-10-30T19:00:00+08:00')
        self.post('a3','12/14上課公告','桌球',action='',actionable=False,text='今天換一間教室',published=T('14','12:00'))
        model=Rater({'趣味賽報名連結':('optional','115年11月13日','報名趣味賽')})
        self.assertEqual(rate_undated(self.w,model,now=T('25','08:00'))['over'],1)
        self.assertEqual([x['title'] for x in model.calls[0]['items'][0]['related']],['全系趣味賽規程公告'])

    def test_last_day_may_be_the_deadline_of_a_sibling_without_a_posting_day(self):
        self.post('a1','趣味賽報名連結','桌球',action='報名趣味賽',text='1.個人 2.團體',published='2026-11-09T12:00:00+08:00')
        self.homework('h1','趣味賽心得','2026-12-05T23:59:00+08:00','桌球')
        model=Rater({'趣味賽報名連結':('optional','2026/12/05','報名趣味賽')})
        self.assertEqual(rate_undated(self.w,model,now=T('05','08:00'))['over'],0)
        self.assertEqual((model.calls[0]['items'][0]['related'][0]['date'],model.calls[0]['items'][0]['related'][0]['written_on']),('2026/12/05',None))
        self.assertEqual(rate_undated(self.w,model,now=T('06','08:00'))['over'],1)

    def test_the_model_sees_short_numbers_and_may_join_two_sentences(self):
        # Replay 12/25: two sign-ups with near-identical keys got each other's answer, and a joined quote was "not found".
        text='報名日期：(一)桌球即日起至115年11月11日16時截止。(二)跳繩至115年11月13日16時截止。'
        self.post('9001:1358656','趣味賽報名連結','桌球',action='報名趣味賽',text=text,published='2026-11-03T15:00:00+08:00')
        self.post('9001:1361845','校園健走報名','桌球',action='報名校園健走',text='活動日期：115年12月16日',published='2026-11-03T15:00:00+08:00')
        model=Rater({'趣味賽報名連結':('optional','桌球即日起至115年11月11日16時截止。跳繩至115年11月13日16時截止。','報名趣味賽'),'校園健走報名':('optional','115年12月16日。115年12月30日','報名校園健走')})
        self.assertEqual(rate_undated(self.w,model,now=T('25','08:00')),{'rated':2,'over':1}) # 12/30 stands nowhere: no evidence
        self.assertEqual(sorted(x['key'] for x in model.calls[0]['items']),['1','2'])
        self.assertEqual([x['why'] for x in self.brief(T('25','09:00'))['treated_as_over']],['2026-11-13 就結束了'])

    def test_a_notice_in_english_keeps_its_rating(self):
        self.post('a1','Report outline','寫作',action='交大綱',text='Every student must hand in an outline. It counts towards the final grade.',published=T('20','09:00'))
        rate_undated(self.w,Rater({'Report outline':('must','','繳交期末報告架構')}),now=T('25','08:00'))
        self.assertIn('**寫作｜繳交期末報告架構**\n重要',self.brief(T('25','09:00'))['text'])

    def test_a_notice_in_english_may_share_words_with_its_chinese_twin_but_not_with_another_task(self):
        english='Every student must hand in an outline of the Taiwan project. It counts towards the final grade.'
        self.post('a1','Taiwan project outline','寫作',action='hand in',text=english,published=T('20','09:00'))
        self.post('a2','Taiwan project 專題大綱繳交','寫作',action='繳交專題大綱',text='請繳交專題大綱',published=T('20','09:00'))
        self.post('a3','校外參訪家長同意書','班級活動',action='繳回參訪同意書',text='請繳回同意書',published=T('20','09:00'))
        model=Rater({'Taiwan project outline':('must','','繳交專題大綱'),'Taiwan project 專題大綱繳交':('must','','繳交專題大綱'),'校外參訪家長同意書':('should','','繳回參訪同意書')})
        rate_undated(self.w,model,now=T('25','08:00'))
        self.assertIn('Taiwan project 專題大綱繳交',[x['title'] for row in model.calls[0]['items'] if row['title']=='Taiwan project outline' for x in row['related']])
        rated={k:v for k,v in self.w.meta_items('rating:').items() if 'a1' in k}
        self.assertEqual([(x['importance'],x['label']) for x in rated.values()],[('must','繳交專題大綱')])

    def test_an_english_notice_never_gets_another_tasks_answer(self):
        self.post('a1','Report outline','寫作',action='hand in',text='Every student must hand in an outline before the end of term.',published=T('20','09:00'))
        self.post('a3','校外參訪家長同意書','班級活動',action='繳回參訪同意書',text='請繳回同意書',published=T('20','09:00'))
        rate_undated(self.w,Rater({'Report outline':('optional','','繳回參訪同意書'),'校外參訪家長同意書':('should','','繳回參訪同意書')}),now=T('25','08:00'))
        rated=[(x['importance'],x['label']) for k,x in self.w.meta_items('rating:').items() if 'a1' in k]
        self.assertEqual(rated,[('should','')]) # still listed, under its own title

    def test_a_link_does_not_make_a_short_notice_english(self):
        link='https://docs.example.com/forms/d/e/AbCdEf-GhIjKl_MnOpQr/viewform?usp=send_form&entry.one=abc&entry.two=def&hl=zh'
        self.post('a1','填寫表單','寫作',action='填寫表單',text='請填：'+link,published=T('20','09:00'))
        rate_undated(self.w,Rater({'填寫表單':('must','','準備期末筆試')}),now=T('25','08:00'))
        rated=[(x['importance'],x['label']) for x in self.w.meta_items('rating:').values()]
        self.assertEqual(rated,[('should','')])

    def test_midterm_seating_ends_when_the_final_is_announced(self):
        self.post('a1','期中考座位表公告',action='確認自己的期中考教室及座位',text='請確認座位',published='2026-10-31T11:00:00+08:00')
        model=Rater({'期中考座位表公告':('must','','確認期中考座位')})
        rate_undated(self.w,model,now='2026-11-01T08:00:00+08:00');self.assertIn('**固態物理｜確認期中考座位**\n重要',self.brief('2026-11-01T09:00:00+08:00')['text'])
        self.post('a2','期末考 時間及試場教室',due=T('28','09:10'),quote='12/28 09:10',text='12/28 09:10',published='2026-12-13T18:00:00+08:00')
        self.assertEqual(rate_undated(self.w,model,now=T('25','08:00')),{'rated':1,'over':1});self.assertEqual(len(model.calls),1)
        self.assertNotIn('沒寫期限',self.brief(T('25','09:00'))['text'])
        self.post('a3','期中考補考說明',action='需要的人參加期中考補考',text='時間另行公告',published='2026-11-10T09:00:00+08:00')
        rate_undated(self.w,Rater({'期中考補考說明':('must','','參加期中考補考')}),now=T('25','08:30'));self.assertIn('參加期中考補考',self.brief(T('25','09:00'))['text'])

    def test_mail_copy_does_not_bring_it_back_and_new_text_is_rated_again(self):
        self.post('a1','路跑報名','體育',action='報名',text='活動日期：12/16(三)',published='2026-12-03T15:00:00+08:00')
        self.post('m1','[公告]【體育】路跑報名','',kind='email',action='報名',text='體育 發布了公告 路跑報名 活動日期：12/16(三)',published='2026-12-03T15:01:00+08:00')
        model=Rater({'路跑報名':('should','12/16(三)','報名路跑')})
        self.assertEqual(rate_undated(self.w,model,now=T('25','08:00')),{'rated':1,'over':1})
        self.assertEqual(rate_undated(self.w,model,now=T('25','12:00')),{'rated':0,'over':0});self.assertNotIn('沒寫期限',self.brief(T('25','12:00'))['text'])
        self.posts['announcement'][0]['description']='活動改期，日期另行公告';self.w.ingest('tronclass','announcement',self.posts['announcement'],complete=True)
        item=next(x for x in self.w.inbox_items() if x['key']=='tronclass|a1');self.w.annotate(item['key'],item['source_revision'],dict(actionable=True,action='報名',confidence='verified'))
        self.assertIn('路跑報名',self.brief(T('25','12:05'))['text'])

    def test_an_answer_about_another_notice_is_dropped(self):
        # First live run, 12/25: an optional purchase was listed as an important report, read from a sibling notice.
        course='海洋文化與現代社會'
        self.post('a1','10/30 海文課 上課 須知',course,action='想買圖冊就在本週五前登記',text='想買圖冊的人，本週五前找小老師登記。',published='2026-10-29T01:00:00+08:00')
        self.post('a2','10/2日 海文課 上課須知',course,action='',actionable=False,text='期中報告和期末筆試的規定',published='2026-10-01T17:00:00+08:00')
        for one,other in (('10/30 海文課 上課 須知','10/2日 海文課 上課須知'),('【海文課】上課須知','10/2日海文課上課須知'),('10/30-海文課公告','關於海文課公告')):self.assertFalse(focus.same_topic(one,other,course),one)
        wrong=Rater({'10/30 海文課 上課 須知':('must','','準備海文課期中報告與期末筆試')});now='2026-10-29T12:00:00+08:00'
        rate_undated(self.w,wrong,now=now);self.assertEqual(wrong.calls[0]['items'][0]['related'],[])
        self.assertEqual(wrong.calls[0]['items'][0]['task'],'想買圖冊就在本週五前登記')
        text=self.brief(now)['text'];self.assertNotIn('期末筆試',text);self.assertNotIn('重要',text);self.assertIn('沒寫期限',text) # still listed, by its own title

    def test_one_odd_answer_neither_sticks_nor_flickers(self):
        self.post('a1','志工招募','體育',action='報名當志工',text='歡迎參加',published=T('20','09:00'))
        seen=[]
        for day,importance in (('21','must'),('22','optional'),('23','optional'),('24','must'),('25','optional')):
            rate_undated(self.w,Rater({'志工招募':(importance,'','報名當志工')}),now=T(day,'08:00'));seen.append(self.w.agenda(now=T(day,'09:00'))[0]['importance'])
        self.assertEqual(seen,['must','must','optional','optional','optional'])
        with patch('operations.RATING','別的寫法'):
            model=Rater({'志工招募':('should','','報名當志工')});rate_undated(self.w,model,now=T('25','10:00'));self.assertEqual(len(model.calls),1) # new wording: asked again the same day

    def test_late_homework_is_listed_like_in_the_daily_digest(self):
        self.homework('h1','作業5',T('24','23:59'));self.homework('h2','作業4',T('10','23:59'))
        self.post('a1','繳交紙本報告','作業系統',due=T('23','10:00'),quote='12/23',text='12/23 交')
        for text in (self.brief(T('25','09:00'))['text'],self.digest(T('25','09:00'))[1].texts[0],brief.course(self.w,'作業系統',now=T('25','09:00'))['text'].split('📝 待辦')[1]):
            self.assertIn('作業5',text);self.assertIn('已過期',text);self.assertNotIn('作業4',text);self.assertNotIn('紙本報告',text) # over a week ago; a guessed date

    def test_dated_items_and_homework_never_reach_the_model(self):
        self.homework('h1','作業7',None);self.homework('h2','作業8',T('30','23:59'))
        self.post('a1','期末考',due=T('28','09:10'),quote='12/28 09:10',text='12/28 09:10')
        model=Rater({});self.assertEqual(rate_undated(self.w,model,now=T('25','08:00')),{'rated':0,'over':0});self.assertEqual(model.calls,[])
        self.assertIn('📝 沒寫期限\n**作業系統｜作業7**\n重要',self.brief(T('25','09:00'))['text'])

    def test_the_code_works_out_quoted_days(self):
        thursday=datetime(2026,10,29).date();monday=datetime(2026,11,16).date()
        for quote,day,expected in (('本週五',thursday,'2026-10-30'),('下禮拜',monday,'2026-11-29'),('下禮拜一',monday,'2026-11-23'),('明天',thursday,'2026-10-30'),('週二',thursday,'2026-11-03'),('上週二',thursday,'2026-10-20'),('原則上週五前交',thursday,'2026-10-30'),('晚上星期五截止',thursday,'2026-10-30'),('線上週五說明會',thursday,'2026-10-30'),('線上週會',thursday,None),('如下週五前繳交',thursday,'2026-11-06'),('以下週五為準',thursday,'2026-11-06'),('線下下週五',thursday,'2026-11-06'),('下下週五',thursday,'2026-11-13'),('線下週五說明會',thursday,'2026-10-30'),('以下週期',thursday,None),('下週期中考',thursday,'2026-11-08'),('以上週期',thursday,None),('上週二發的，本週五前交',thursday,'2026-10-30'),('12/1 5:00',thursday,'2026-12-01'),('12/2 09:10',thursday,'2026-12-02'),
                ('活動日期：115年12月16日(星期三)',thursday,'2026-12-16'),('１１／１１～１１／１３',thursday,'2026-11-13'),('1/5',datetime(2026,12,20).date(),'2027-01-05'),
                ('12/16（四）',thursday,None),('學期末前',thursday,None),('一週內',thursday,None),('每週五',thursday,None),('每個禮拜五',thursday,None)):
            found=focus.day_in(quote,day);self.assertEqual(found and found.isoformat(),expected,quote)
        self.assertTrue(focus.same_topic('趣味賽報名連結','115學年度全系趣味賽規程公告!!!','桌球'))
        for one,other in (('9/1上課公告','12/14上課地點公告'),('作業3','作業6')):self.assertFalse(focus.same_topic(one,other,'桌球'),one)


class LateNightTests(Case):
    def test_after_eleven_only_what_cannot_wait_is_sent(self):
        # Review 12/24: a computer started at 23:30 sent the whole daily card in the night.
        self.homework('h1','作業7',T('28','23:59'))
        self.assertEqual(self.digest(T('27','23:30'))[0],'waiting_daily_window')
        self.homework('h2','作業8',T('28','09:00')) # due before noon and never mentioned
        self.assertIn('作業8',self.digest(T('27','23:35'))[1].texts[0])

    def test_last_hour_of_a_deadline_still_rings_and_later_does_not(self):
        self.homework('h1','作業7',T('27','23:59'));self.digest(T('27','08:00'))
        key=self.homework('h2','作業8',T('30','23:59'));self.w.mark([key],'later',until=T('27','22:50'),now=T('27','20:00'))
        text=self.digest(T('27','23:10'))[1].texts[0];self.assertIn('今天 23:59',text)
        self.w.mark([key],'later',until=T('28','22:59'),now=T('28','20:00'));self.digest(T('28','08:00'))
        self.assertEqual(self.digest(T('28','23:10'))[1].texts,[])

    def test_later_works_for_an_item_without_a_date(self):
        self.post('a1','讀長文',action='讀長文');self.w.mark(['tronclass|a1'],'later',until=T('27','18:00'),now=T('27','12:00'));self.digest(T('27','08:00'))
        clock=focus.local(T('27','18:00'));text=self.digest(T('27','18:00'))[1].texts[0]
        self.assertIn('讀長文',text)
        self.assertIn('日期未確認',publisher.digest_caption(self.rows(T('27','18:00')),clock,header='x',shown=5,urgent_keys={'tronclass|a1'}))


class QuietNightTests(unittest.TestCase):
    def test_crash_and_recovery_messages_wait_for_the_morning(self):
        w=AcademicWorkflow(fixture_root());config={'delivery_enabled':True};phone=Phone()
        run=lambda ok,now:scheduler_outcome(w,config,ok=ok,error_type='KeyError',now=now,transport=phone)['state']
        for minute in ('00','05','10'):state=run(False,T('20','03:'+minute))
        self.assertEqual((state,phone.texts),('waiting_daily_window',[]))
        self.assertEqual(run(False,T('20','08:00')),'alert_sent')
        self.assertEqual(run(True,T('21','02:00')),'waiting_daily_window')
        self.assertEqual(run(True,T('21','08:00')),'recovery_sent');self.assertEqual(len(phone.texts),2)

    def test_new_version_that_lost_something_still_alerts_after_a_good_restart(self):
        w=AcademicWorkflow(fixture_root());lost=[dict(what='tools.x',where='plugin.py:1',detail='找不到')]
        health=lambda now,gateways,compat:prepare_health(w,{'daily_hour':8},now=now,gateways=gateways,restart=lambda c:None,compat=compat)
        health(T('20','03:55'),['old'],[]);self.assertEqual(health(T('20','04:00'),[],lost)['state'],'waiting_daily_window')
        self.assertEqual(health(T('20','08:00'),[],lost)['state'],'prepared')
        phone=Phone();w.publish(phone,now=T('20','08:00'),kinds={'health'})
        self.assertIn('功能有 1 項不見或改了',phone.texts[0])


if __name__=='__main__':unittest.main()
