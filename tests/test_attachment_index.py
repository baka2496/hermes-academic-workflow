from pathlib import Path
import types
import unittest
import zipfile

import attachment_index
import brief
import plugin
from test_workflow import fixture_root
from workflow import AcademicWorkflow


def _write_fake_pptx(path, slide_text):
    with zipfile.ZipFile(path, 'w') as zf:
        zf.writestr(
            'ppt/slides/slide1.xml',
            f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f'<a:t>{slide_text}</a:t></p:sld>',
        )


class AttachmentIndexTests(unittest.TestCase):
    def test_background_indexing_caches_once_and_powers_instant_course_search(self):
        root = fixture_root()
        wf = AcademicWorkflow(root)
        # Week 5 announcement (neither latest 3 nor earliest 2!) holds a blackboard photo with grading weights.
        posts = [
            dict(id='a1', kind='announcement', course='世界政治導論', title='第1週開場', description='歡迎修課', published_at='2026-09-10T10:00:00+08:00', closed=False),
            dict(id='a2', kind='announcement', course='世界政治導論', title='第2週進度', description='第一章', published_at='2026-09-17T10:00:00+08:00', closed=False),
            dict(id='a3', kind='announcement', course='世界政治導論', title='第5週規則說明', description='規則詳見黑板照',
                 published_at='2026-10-08T10:00:00+08:00', closed=False,
                 source_requirements=dict(attachments=[
                     dict(id=5001, name='week5_board.jpg', size=10),
                     dict(id=5002, name='week5_slides.pptx', size=0),
                 ])),
            dict(id='a4', kind='announcement', course='世界政治導論', title='第8週講義', description='第四章', published_at='2026-10-29T10:00:00+08:00', closed=False),
            dict(id='a5', kind='announcement', course='世界政治導論', title='第10週講義', description='第五章', published_at='2026-11-12T10:00:00+08:00', closed=False),
            dict(id='a6', kind='announcement', course='世界政治導論', title='第12週講義', description='第六章', published_at='2026-11-26T10:00:00+08:00', closed=False),
        ]
        wf.ingest('tronclass', 'announcement', posts, complete=True)
        cfg = {'tronclass_repo': str(root), 'state_dir': str(root)}

        dl_calls = []
        def fake_dl(argv):
            fid = argv[3]
            folder = Path(argv[5])
            folder.mkdir(parents=True, exist_ok=True)
            dl_calls.append(fid)
            if fid == '5001':
                (folder / 'week5_board.jpg').write_bytes(b'\xff\xd8\xff\xe0123456')
            elif fid == '5002':
                _write_fake_pptx(folder / 'week5_slides.pptx', '期末考範圍為第七章至第十二章')
            return types.SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

        vision_calls = []
        def fake_look(path, prompt):
            vision_calls.append(path)
            return dict(text='評分方式：平時成績占 30%，期中報告占 30%，期末筆試占 40%（open book）')

        # First background tick indexes both the JPG and the PPTX
        r1 = attachment_index.index_pending_attachments(
            cfg, wf, now='2026-12-07T10:00:00+08:00', max_text=5, max_images=2,
            download_run=fake_dl, look_fn=fake_look,
        )
        self.assertEqual(r1['indexed_images'], 1)
        self.assertEqual(r1['indexed_text'], 1)
        self.assertEqual(r1['failed'], 0)
        self.assertEqual(len(vision_calls), 1)

        # Second tick does ZERO work (already cached in SQLite!)
        r2 = attachment_index.index_pending_attachments(
            cfg, wf, now='2026-12-07T10:05:00+08:00', max_text=5, max_images=2,
            download_run=fake_dl, look_fn=fake_look,
        )
        self.assertEqual(r2['indexed_images'], 0)
        self.assertEqual(r2['indexed_text'], 0)
        self.assertEqual(len(vision_calls), 1)
        self.assertEqual(len(dl_calls), 2)

        # Now asking brief.course() for "成績比例" immediately finds the week-5 blackboard photo via SQLite cache!
        res = brief.course(wf, '世政', now='2026-12-07T23:00:00+08:00', query='成績比例')
        self.assertIn('附件全文命中', res['text'])
        self.assertIn('week5_board.jpg', res['text'])
        self.assertIn('平時成績占 30%', res['text'])
        self.assertNotIn('尚有', res['text'])

        # Asking about PPTX content also hits instantly
        res_ppt = brief.course(wf, '世政', now='2026-12-07T23:00:00+08:00', query='期末考範圍')
        self.assertIn('week5_slides.pptx', res_ppt['text'])
        self.assertIn('第七章至第十二章', res_ppt['text'])

        # read_attachment also serves from SQLite cache without calling download or vision again!
        ra = brief.read_attachment(
            cfg, wf, '世政', '第5週規則說明', query='成績比例',
            run=lambda _: self.fail('should not download cached file'),
            look_fn=lambda *_: self.fail('should not re-run vision on cached image'),
            now='2026-12-07T23:00:00+08:00',
        )
        self.assertTrue(ra.get('cached'))
        self.assertIn('平時成績占 30%', ra['text'])
        self.assertTrue(len(ra['matches']) >= 1)

    def test_failed_index_backs_off_before_retry(self):
        root = fixture_root()
        wf = AcademicWorkflow(root)
        wf.ingest('tronclass', 'announcement', [
            dict(id='a1', kind='announcement', course='世界政治導論', title='公告',
                 published_at='2026-10-01T10:00:00+08:00', closed=False,
                 source_requirements=dict(attachments=[dict(id=7001, name='board.jpg', size=10)])),
        ], complete=True)
        cfg = {'tronclass_repo': str(root), 'state_dir': str(root)}
        calls = []
        def fail_dl(argv):
            calls.append(1)
            return types.SimpleNamespace(returncode=1, stdout=b'', stderr=b'network error')

        attachment_index.index_pending_attachments(cfg, wf, now='2026-12-07T10:00:00+08:00', download_run=fail_dl)
        # 10 minutes later: still in 60-min backoff, skipped
        attachment_index.index_pending_attachments(cfg, wf, now='2026-12-07T10:10:00+08:00', download_run=fail_dl)
        self.assertEqual(len(calls), 1)
        # 65 minutes later: retried
        attachment_index.index_pending_attachments(cfg, wf, now='2026-12-07T11:05:00+08:00', download_run=fail_dl)
        self.assertEqual(len(calls), 2)

    def test_snippet_prefers_window_with_all_terms(self):
        # 12/12: "NEO 的密碼" showed page 1 (first "NEO"); the default password was pages later.
        text = '雲端NEO ERP 介紹。' + '無關內容。' * 200 + '以所註冊的帳號登入NEO系統(密碼為abc123，除非已經改過)'
        snip = attachment_index.search_snippet(text, ['neo', '密碼'], max_chars=120)
        self.assertIn('密碼為abc123', snip)
        self.assertNotIn('雲端NEO ERP 介紹', snip)

    def test_course_supplied_password_goes_to_course_search_not_vault(self):
        # 12/12: "企業資源規劃NEO的密碼" was answered with "use Vault" although the handout had it.
        self.assertIn('不要叫本人用 Vault', plugin.COURSE_RULE)
        self.assertIn('action=course', plugin.COURSE_RULE)
        wf = AcademicWorkflow(fixture_root())
        # A private account question is not a course question (Antigravity review, 12/12).
        self.assertFalse(plugin.academic_question(wf, '我的銀行帳號密碼'))

    def test_longer_course_name_wins_over_the_one_inside_it(self):
        wf = types.SimpleNamespace(inbox_items=lambda: [dict(course='會計學'), dict(course='會計學實習')])
        self.assertEqual(plugin.mentioned_courses(wf, '會計學實習的密碼'), ['會計學實習'])
        self.assertEqual(plugin.mentioned_courses(wf, '會計學和會計學實習'), ['會計學實習', '會計學'])
        # Second review: a longer name mentioned twice must cover the shorter one both times.
        self.assertEqual(plugin.mentioned_courses(wf, '會計學實習的作業和會計學實習的密碼'), ['會計學實習'])
        # Same-length names come out in a fixed order.
        wf2 = types.SimpleNamespace(inbox_items=lambda: [dict(course='乙課程'), dict(course='甲課程')])
        self.assertEqual(plugin.mentioned_courses(wf2, '甲課程乙課程'), ['乙課程', '甲課程'])

    def test_system_password_without_course_name_finds_the_course(self):
        root = fixture_root()
        wf = AcademicWorkflow(root)
        wf.ingest('tronclass', 'announcement', [
            dict(id='n1', kind='announcement', course='企業資源規劃', title='NEO操作手冊', description='登入 NEO ERP 體驗環境',
                 published_at='2026-09-03T10:00:00+08:00', closed=False)], complete=True)
        self.assertTrue(plugin.academic_question(wf, 'NEO的密碼是什麼'))
        self.assertEqual(plugin.system_courses(wf, 'NEO的密碼是什麼'), ['企業資源規劃'])
        self.assertIn('企業資源規劃', plugin.course_prefetch(wf, 'NEO的密碼是什麼'))
        self.assertTrue(plugin.academic_question(wf, '企業資源規劃的密碼'))
        self.assertFalse(plugin.academic_question(wf, '我的銀行帳號密碼'))
        # A course that merely mentions Gmail does not make "Gmail 密碼" a course question.
        wf.ingest('tronclass', 'announcement', [
            dict(id='g1', kind='announcement', course='半導體', title='繳交方式', description='作業請寄到助教 Gmail，期限前寄出即可，逾期不收，謝謝大家配合本學期的課程安排與規定',
                 published_at='2026-09-04T10:00:00+08:00', closed=False)], complete=False)
        self.assertEqual(plugin.system_courses(wf, 'Gmail 密碼忘了'), [])

    def test_tools_use_their_own_toolset_not_core_skills(self):
        # Commander's Telegram toolsets leave the core 'skills' set off, which hid academic_workflow.
        from unittest.mock import patch
        registered = {}
        ctx = types.SimpleNamespace(register_tool=lambda **kw: registered.__setitem__(kw['name'], kw.get('toolset')),
                                    register_hook=lambda *a, **k: None)
        with patch.object(plugin, 'load', return_value=({}, AcademicWorkflow(fixture_root()))):
            plugin.register(ctx)
        self.assertEqual(registered, {'academic_workflow': 'academic', 'view_image': 'academic'})

    def test_course_rule_keeps_anti_false_unconfirmed_guard(self):
        self.assertIn('不可只看最新 3 篇沒寫就說未確認', plugin.COURSE_RULE)
        self.assertIn('本地已索引的附件內容', plugin.COURSE_RULE)

    def test_percent_in_unrelated_attachment_does_not_false_hit_or_hide_opening_post(self):
        root = fixture_root()
        wf = AcademicWorkflow(root)
        wf.ingest('tronclass', 'announcement', [
            dict(id='a1', kind='announcement', course='世界政治導論', title='09/15 開學須知', description='規則詳見附圖',
                 published_at='2026-09-15T10:00:00+08:00', closed=False,
                 source_requirements=dict(attachments=[dict(id=8001, name='scanned_syllabus.pdf', size=10)])),
            dict(id='a2', kind='announcement', course='世界政治導論', title='11/01 經濟數據講義', description='講義',
                 published_at='2026-11-01T10:00:00+08:00', closed=False,
                 source_requirements=dict(attachments=[dict(id=8002, name='gdp.txt', size=10)])),
        ], complete=True)
        # Unrelated attachment contains "%" and opening PDF is scanned (empty text layer)
        wf.set_attachment_index('8002', item_key='tronclass|a2', course='世界政治導論',
                                filename='gdp.txt', kind='text', status='ok', content='今年通膨率 2.5%，成長率 3%')
        wf.set_attachment_index('8001', item_key='tronclass|a1', course='世界政治導論',
                                filename='scanned_syllabus.pdf', kind='pdf', status='empty', content='')
        res = brief.course(wf, '世政', now='2026-12-07T23:00:00+08:00', query='成績比例')
        self.assertNotIn('附件全文命中', res['text'])
        self.assertIn('開學須知', res['text'])
        self.assertIn('掃描型檔案無法直接抽字', res['text'])

    def test_read_attachment_caches_full_image_so_other_queries_hit_cache(self):
        root = fixture_root()
        wf = AcademicWorkflow(root)
        wf.ingest('tronclass', 'announcement', [
            dict(id='a1', kind='announcement', course='世界政治導論', title='09/15 上課須知',
                 published_at='2026-09-15T10:00:00+08:00', closed=False,
                 source_requirements=dict(attachments=[dict(id=8101, name='board.jpg', size=10)])),
        ], complete=True)
        cfg = {'tronclass_repo': str(root), 'state_dir': str(root)}
        def fake_dl(argv):
            p = Path(argv[5]) / 'board.jpg'
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'\xff\xd8\xff\xe0123456')
            return types.SimpleNamespace(returncode=0, stdout=b'', stderr=b'')
        vision_calls = []
        def fake_look(path, prompt):
            vision_calls.append(prompt)
            return dict(text='平時 30%、期末 40%。參考書：世界政治第五版（定價 575 元）。')

        r1 = brief.read_attachment(cfg, wf, '世政', '上課須知', query='成績比例', run=fake_dl, look_fn=fake_look, now='2026-12-07T23:00:00+08:00')
        self.assertIn('平時 30%', r1['text'])
        # Second query asks about a completely different topic (book price) -> served from cache, 0 extra vision calls!
        r2 = brief.read_attachment(cfg, wf, '世政', '上課須知', query='參考書',
                                   run=lambda _: self.fail('should use cache'),
                                   look_fn=lambda *_: self.fail('should use cache'),
                                   now='2026-12-07T23:00:00+08:00')
        self.assertTrue(r2.get('cached'))
        self.assertIn('世界政治第五版', r2['text'])
        self.assertEqual(len(vision_calls), 1)

    def test_index_respects_wall_clock_budget_and_records_exception_backoff(self):
        root = fixture_root()
        wf = AcademicWorkflow(root)
        wf.ingest('tronclass', 'announcement', [
            dict(id='a1', kind='announcement', course='世界政治導論', title='公告1',
                 published_at='2026-09-15T10:00:00+08:00', closed=False,
                 source_requirements=dict(attachments=[
                     dict(id=8201, name='img1.jpg', size=10),
                     dict(id=8202, name='img2.jpg', size=10),
                 ])),
        ], complete=True)
        cfg = {'tronclass_repo': str(root), 'state_dir': str(root)}
        def fake_dl(argv):
            folder = Path(argv[5]); folder.mkdir(parents=True, exist_ok=True)
            name = 'img1.jpg' if argv[3] == '8201' else 'img2.jpg'
            (folder / name).write_bytes(b'\xff\xd8\xff\xe0123456')
            return types.SimpleNamespace(returncode=0, stdout=b'', stderr=b'')
        # Simulate wall clock advancing 70s after the first item -> stops before second item
        ticks = iter([0.0, 0.0, 70.0])
        def exploding_look(path, prompt):
            raise RuntimeError('vision crashed')
        res = attachment_index.index_pending_attachments(
            cfg, wf, now='2026-12-07T10:00:00+08:00', max_seconds=60,
            download_run=fake_dl, look_fn=exploding_look, clock_fn=lambda: next(ticks),
        )
        self.assertTrue(res['budget_reached'])
        self.assertEqual(res['failed'], 1)
        self.assertEqual(res['remaining'], 1)
        rec = wf.get_attachment_index('8201')
        self.assertEqual(rec['status'], 'failed')
        self.assertIsNotNone(rec['retry_at'])


if __name__ == '__main__':
    unittest.main()
