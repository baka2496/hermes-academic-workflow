"""「我的修課清單」(12/19)：機器人把整句話當成全校開課查詢的關鍵字，回「查不到」。
本人要的是修過的所有課，從學生資訊平台成績查詢依學期列出（一律全部學期），最新學期補上課時間。
這裡的課名、老師、成績全是虛構資料（儲存庫是公開的，不能放真實修課紀錄）。"""
from pathlib import Path
import json
import unittest

import brief
from workflow import AcademicWorkflow
from test_workflow import fixture_root


def slot(name,day,start,end,teacher):
    return {'source_id':'timetable-'+name,'type':'course','name':name,'instructor':teacher,
        'start':'2030-09-16T'+start+':00+08:00','end':'2030-09-16T'+end+':00+08:00',
        'recurrence':{'rrule':'FREQ=WEEKLY;BYDAY='+day}}


def grade(hy,ht,name,kind,credit,score='未評定成績'):
    return {'hy':hy,'htPeriod':ht,'couCNa':name,'reqSelCNa':kind,'credit':credit,'scoreDisplay':score}


GRADES=[grade(118,2,'示範課程甲','必修',3,'88'),grade(118,2,'示範實作','選修',2,'50'),
    grade(119,1,'示範課程乙(一)','必修',3),grade(119,1,'示範通識','通識',2),
    grade(119,1,'示範實驗','選修',1),grade(119,1,'操行','',0),grade(119,1,'示範停修課','選修',3,'停修')]


class Done:
    def __init__(self,rc,out):self.returncode=rc;self.stdout=out;self.stderr=b''


class MyCoursesTests(unittest.TestCase):
    def setUp(self):
        root=fixture_root()
        self.workflow=AcademicWorkflow(root)
        self.workflow.set_meta('catalog',[
            {'name':'示範課程乙(一)','semester':'119-1','status':'active','teacher_name':'甲老師'},
            {'name':'示範停修課','semester':'119-1','status':'active','teacher_name':'乙老師'},
        ])
        cal=root/'calendar.json'
        cal.write_text(json.dumps({'events':[
            slot('示範課程乙（一）','TH','09:10','12:00','甲老師'),
            slot('示範通識','FR','10:10','12:00','丙老師'),
            slot('示範停修課','WE','08:10','10:00','乙老師'),
            slot('示範實驗課','MO','13:40','16:30','丁老師'),  # a different course: must not lend its time to 示範實驗
        ]},ensure_ascii=False),encoding='utf-8')
        self.config={'annual_calendar':str(cal),'sis_repo':str(root)}
        self.calls=[]

    def sis(self,argv,grades=GRADES):
        self.calls.append(argv[-2:])
        if argv[-2:]==['grades','--json']:return Done(0,json.dumps(grades,ensure_ascii=False).encode('utf-8'))
        raise AssertionError('unexpected SIS call '+repr(argv))

    def test_the_owner_sentence_lists_every_course_taken(self):
        for kind,text in [('courses','我的修課清單'),('mine',''),('courses','我修過哪些課')]:
            out=brief.sis_query(self.config,self.workflow,kind,text,run=self.sis)
            self.assertNotIn('查無',out['text'])
            self.assertIn('我的修課紀錄（學生資訊平台）',out['text'])
            self.assertIn('【118-2】2 門，5 學分',out['text'])
        self.assertTrue(all(c==['grades','--json'] for c in self.calls))

    def test_history_matches_sis(self):
        text=brief.my_courses(self.config,self.workflow,run=self.sis)['text']
        self.assertIn('共 2 個學期、5 門課、11 學分',text)  # 停修 and 操行 not counted
        self.assertIn('【119-1（修課中）】3 門，6 學分（另 1 門停修）',text)
        self.assertIn('• 示範課程甲｜必修 3 學分｜88',text)
        self.assertIn('• 示範實作｜選修 2 學分｜50',text)  # the score as SIS shows it, not judged
        self.assertIn('• 示範停修課｜選修 3 學分｜停修',text)
        self.assertNotIn('操行',text)
        self.assertLess(text.index('119-1'),text.index('118-2'))  # newest term first

    def test_newest_term_adds_times_without_guessing(self):
        out=brief.sis_query(self.config,self.workflow,'mine','這學期',run=self.sis)
        text=out['text']
        # the bot once added text=這學期 on its own: every term is still returned, and the reply says paste all
        self.assertIn('【118-2】',text)
        self.assertIn('不要只挑這學期',out['reply'])
        self.assertIn('• 示範課程甲｜必修 3 學分｜88\n•',text)  # older terms carry no times
        self.assertTrue(text.endswith('• 示範停修課｜選修 3 學分｜停修') or '• 示範停修課｜選修 3 學分｜停修\n\n' in text or '• 示範停修課｜選修 3 學分｜停修\n•' in text)  # a dropped course gets no class time
        self.assertNotIn('08:10',text)
        self.assertIn('• 示範課程乙(一)｜必修 3 學分｜未評定成績\n  週四 09:10–12:00｜甲老師',text)  # （一） vs (一)
        self.assertIn('• 示範通識｜通識 2 學分｜未評定成績\n  週五 10:10–12:00｜丙老師',text)
        self.assertIn('• 示範實驗｜選修 1 學分｜未評定成績\n•',text)  # 示範實驗課 is another course: no time
        self.assertNotIn('週一',text)

    def test_names_only_match_exactly_or_by_level_marker(self):
        slots={'普通物理實驗':{'times':['週一']},'微積分(一)':{'times':['週二']}}
        self.assertIsNone(brief._match(slots,'普通物理'))
        self.assertEqual(brief._match(slots,'微積分（一）'),{'times':['週二']})
        self.assertEqual(brief._match(slots,'微積分'),{'times':['週二']})
        self.assertIsNone(brief._match(slots,''))
        self.assertIsNone(brief._match({'微積分(二)':{'times':['週三']}},'微積分(一)'))  # two markers: two courses
        self.assertEqual(brief._match({'微積分':{'times':['週四']}},'微積分(一)'),{'times':['週四']})

    def test_sis_behind_tronclass_is_flagged(self):
        self.workflow.set_meta('catalog',[{'name':'新課','semester':'119-2','status':'active'}])
        text=brief.my_courses(self.config,self.workflow,run=self.sis)['text']
        self.assertIn('TronClass 已是 119-2，學生資訊平台成績頁最新只到 119-1，新學期的課未確認',text)
        self.assertNotIn('週四',text)  # this term's timetable is not pasted onto the older SIS term

    def test_only_conduct_row_falls_back(self):
        out=brief.my_courses(self.config,self.workflow,run=lambda a:self.sis(a,[grade(119,1,'操行','',0)]))
        self.assertEqual(out['source'],'tronclass')
        self.assertIn('未經學生資訊平台確認',out['text'])

    def test_sis_down_says_so_and_marks_fallback_unconfirmed(self):
        out=brief.my_courses(self.config,self.workflow,run=lambda argv:Done(1,b'token expired'))
        self.assertIn('學生資訊平台操作失敗',out['text'])
        self.assertIn('未經學生資訊平台確認',out['text'])
        self.assertIn('示範課程乙(一)｜甲老師',out['text'])

    def test_nothing_known_says_unconfirmed(self):
        self.workflow.set_meta('catalog',[])
        out=brief.my_courses(self.config,self.workflow,run=lambda argv:Done(0,b'[]'))
        self.assertIn('未確認',out['text'])

    def test_school_questions_still_search_the_school(self):
        hit=json.dumps({'totalItemCount':1,'result':[{'couCNa':'示範人文','tchCNa':'戊老師','credit':2}]},ensure_ascii=False).encode('utf-8')
        for text in ['通識','這學期有哪些通識課','本學期開的英文課','選課']:
            seen=[]
            out=brief.sis_query(self.config,self.workflow,'courses',text,run=lambda argv:(seen.append(argv),Done(0,hit))[1])
            self.assertIn('示範人文',out['text'],text)
            self.assertNotIn('grades',seen[0],text)

    def test_sentence_keyword_is_retried_short(self):
        seen=[]
        def run(argv):
            kw=argv[argv.index('--keyword')+1];seen.append(kw)
            rows=[{'couCNa':'示範系統','tchCNa':'己老師','credit':3}] if kw=='示範系統' else []
            return Done(0,json.dumps({'totalItemCount':len(rows),'result':rows},ensure_ascii=False).encode('utf-8'))
        out=brief.sis_query(self.config,self.workflow,'courses','有哪些示範系統的課',run=run)
        self.assertEqual(seen,['有哪些示範系統的課','示範系統'])
        self.assertIn('示範系統｜己老師',out['text'])

    def test_retry_only_trims_question_words(self):
        empty=json.dumps({'totalItemCount':0,'result':[]}).encode()
        for text,expect in [('資料庫',['資料庫']),('自我探索',['自我探索']),('本學期開的英文課',['本學期開的英文課','英文'])]:
            seen=[]
            brief.sis_query(self.config,self.workflow,'courses',text,run=lambda argv:(seen.append(argv[argv.index('--keyword')+1]),Done(0,empty))[1])
            self.assertEqual(seen,expect,text)

    def test_retry_says_what_it_searched(self):
        def run(argv):
            kw=argv[argv.index('--keyword')+1]
            rows=[{'couCNa':'示範系統','tchCNa':'己老師','credit':3}] if kw=='示範系統' else []
            return Done(0,json.dumps({'totalItemCount':len(rows),'result':rows},ensure_ascii=False).encode('utf-8'))
        out=brief.sis_query(self.config,self.workflow,'courses','有哪些示範系統的課',run=run)
        self.assertIn('用「有哪些示範系統的課」查無，改用「示範系統」查',out['text'])

    def test_missing_credit_is_unconfirmed_not_zero(self):
        rows=[grade(119,1,'示範課程乙(一)','必修',None),grade(119,1,'示範通識','通識','',),grade(119,1,'示範實驗','選修',1)]
        text=brief.my_courses(self.config,self.workflow,run=lambda a:self.sis(a,rows))['text']
        self.assertIn('• 示範課程乙(一)｜必修 學分未確認｜',text)
        self.assertIn('• 示範通識｜通識 學分未確認｜',text)
        self.assertIn('【119-1（修課中）】3 門，1 學分（2 門學分未確認）',text)
        self.assertNotIn('0 學分',text)

    def test_every_credit_missing_never_shows_zero(self):
        rows=[grade(119,1,'示範課程乙(一)','必修',None),grade(119,1,'示範通識','通識','')]
        text=brief.my_courses(self.config,self.workflow,run=lambda a:self.sis(a,rows))['text']
        self.assertIn('【119-1（修課中）】2 門，學分未確認',text)
        self.assertIn('共 1 個學期、2 門課、學分未確認（不含停修',text)
        self.assertNotIn('0 學分',text)

    def test_school_search_credit_missing_or_zero(self):
        rows=[{'couCNa':'示範甲','tchCNa':'庚老師','credit':None},{'couCNa':'示範乙','tchCNa':'辛老師','credit':0},
              {'couCNa':'示範丙','tchCNa':'壬老師','credit':2.0}]
        hit=json.dumps({'totalItemCount':3,'result':rows},ensure_ascii=False).encode('utf-8')
        text=brief.sis_query(self.config,self.workflow,'courses','示範',run=lambda argv:Done(0,hit))['text']
        self.assertIn('• 示範甲｜庚老師｜學分未確認',text)
        self.assertIn('• 示範乙｜辛老師｜0 學分',text)
        self.assertIn('• 示範丙｜壬老師｜2 學分',text)

    def test_empty_school_search_never_reads_like_no_courses(self):
        empty=json.dumps({'totalItemCount':0,'result':[]}).encode()
        out=brief.sis_query(self.config,self.workflow,'courses','不存在的課',run=lambda argv:Done(0,empty))
        self.assertIn('全校開課查詢用「不存在的課」查無',out['text'])
        self.assertIn('key=mine',out['text'])

    def test_tool_text_points_to_mine(self):
        here=Path(brief.__file__).parent
        src=(here/'plugin.py').read_text(encoding='utf-8')
        self.assertIn('key=mine',src)
        self.assertIn('registration|courses|leave|mine',src)
        self.assertIn('修過的所有課',src)
        import plugin
        self.assertIn('先檢查是不是用錯查法',plugin.COURSE_RULE)
        skill=(here.parent/'skills/academic-workflow/SKILL.md').read_text(encoding='utf-8')
        self.assertIn('key="mine"',skill)
        self.assertIn('先檢查是不是用錯查法',skill)


if __name__=='__main__':
    unittest.main()
