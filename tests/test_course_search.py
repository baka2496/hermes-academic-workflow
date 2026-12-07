from pathlib import Path
import types
import unittest

import brief
from test_workflow import fixture_root
from workflow import AcademicWorkflow


class CourseSearchAndImageAttachmentTests(unittest.TestCase):
    def _seed_fictional_course(self, extra_hits=0):
        wf = AcademicWorkflow(fixture_root())
        posts = [
            dict(
                id='announcement:999001:1001', kind='announcement', course='世界政治導論',
                title='09/15 世界政治導論 上課須知',
                description='本學期評分方式與考試規則見附圖。',
                published_at='2026-09-15T10:00:00+08:00', closed=False,
                source_requirements=dict(attachments=[
                    dict(id=88001, name='syllabus_board.jpg', size=10),
                ]),
            ),
            dict(id='announcement:999001:1002', kind='announcement', course='世界政治導論',
                 title='10/10 第三週講義', description='第三章摘要', published_at='2026-10-10T10:00:00+08:00', closed=False),
            dict(id='announcement:999001:1003', kind='announcement', course='世界政治導論',
                 title='11/01 第六週講義', description='第六章摘要', published_at='2026-11-01T10:00:00+08:00', closed=False),
            dict(id='announcement:999001:1004', kind='announcement', course='世界政治導論',
                 title='11/20 期末報告提醒', description='請注意格式', published_at='2026-11-20T10:00:00+08:00', closed=False),
            dict(id='announcement:999001:1005', kind='announcement', course='世界政治導論',
                 title='12/01 世界政治導論 上課教室異動', description='本週改至綜合大樓 201 室上課',
                 published_at='2026-12-01T10:00:00+08:00', closed=False),
        ]
        for i in range(extra_hits):
            posts.append(dict(
                id=f'announcement:999001:20{i:02d}', kind='announcement', course='世界政治導論',
                title=f'11/{10+i:02d} 成績小考通知 {i+1}', description='本次成績計入平時分數',
                published_at=f'2026-11-{10+i:02d}T10:00:00+08:00', closed=False,
            ))
        wf.ingest('tronclass', 'announcement', posts, complete=True)
        return wf

    def test_course_without_query_uses_short_title_and_hints_opening_posts(self):
        wf = self._seed_fictional_course()
        res = brief.course(wf, '世界政治', now='2026-12-07T23:00:00+08:00')
        # Normal non-query mode keeps short_title (course name stripped)
        self.assertIn('• 12/01 上課教室異動：本週改至綜合大樓 201 室上課', res['text'])
        self.assertIn('另有 2 篇較早公告', res['text'])
        self.assertIn('09/15 世界政治導論 上課須知', res['text'])

    def test_course_full_sentence_query_and_true_miss_fallback(self):
        wf = self._seed_fictional_course()
        # Smart tokenization hits the classroom announcement directly even on a full Chinese sentence
        res = brief.course(wf, '世界政治', now='2026-12-07T23:00:00+08:00', query='世界政治課在哪裡上課')
        self.assertIn('綜合大樓 201 室', res['text'])
        # Truly unmatched query falls back cleanly to latest announcements
        res_miss = brief.course(wf, '世界政治', now='2026-12-07T23:00:00+08:00', query='完全不相關關鍵字XYZ')
        self.assertIn('無直接字面命中，改列最新公告', res_miss['text'])
        self.assertIn('綜合大樓 201 室', res_miss['text'])

    def test_course_grading_query_preserves_opening_post_even_with_many_hits(self):
        wf = self._seed_fictional_course(extra_hits=8)
        res = brief.course(wf, '世政課', now='2026-12-07T23:00:00+08:00', query='成績')
        self.assertEqual(res['matched'], ['世界政治導論'])
        # 8 literal "成績" posts + 1 opening post matching synonym "評分" = 9 hits, capped at 6 with overflow note
        self.assertIn('命中 9 篇', res['text'])
        self.assertIn('另有 3 篇命中未列', res['text'])
        # Opening syllabus announcement is still preserved in its own section
        self.assertIn('09/15 世界政治導論 上課須知', res['text'])
        self.assertIn('syllabus_board.jpg', res['text'])

    def test_ambiguous_subsequence_does_not_mix_multiple_courses(self):
        wf = AcademicWorkflow(fixture_root())
        wf.ingest('tronclass', 'announcement', [
            dict(id='a1', kind='announcement', course='進階英文閱讀', title='公告A', published_at='2026-12-01T10:00:00+08:00', closed=False),
            dict(id='a2', kind='announcement', course='商用英文寫作', title='公告B', published_at='2026-12-01T10:00:00+08:00', closed=False),
        ], complete=True)
        res = brief.course(wf, '英作', now='2026-12-07T23:00:00+08:00')
        self.assertEqual(res['matched'], ['商用英文寫作'])
        # Ambiguous subsequence ("進文" matches only one; "英文" matches via substring; use "文讀" vs two matching)
        wf.ingest('tronclass', 'announcement', [
            dict(id='a3', kind='announcement', course='應用中文寫作', title='公告C', published_at='2026-12-01T10:00:00+08:00', closed=False),
        ], complete=True)
        res_ambig = brief.course(wf, '文作', now='2026-12-07T23:00:00+08:00')
        self.assertEqual(res_ambig['matched'], [])
        self.assertIn('可能對應多門課', res_ambig['text'])

    def test_read_attachment_reads_image_combines_prompt_and_handles_failure(self):
        wf = self._seed_fictional_course()
        cfg = {'tronclass_repo': str(wf.root), 'state_dir': str(wf.root)}

        def fake_download(args):
            folder = Path(args[5])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'syllabus_board.jpg').write_bytes(b'\xff\xd8\xff\xe0123456')
            return types.SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

        seen = {}
        def fake_look_hit(path, question):
            seen['question'] = question
            return dict(text='平時 20%、期中 40%、期末 40%')

        res = brief.read_attachment(
            cfg, wf, '世政', '09/15 世界政治導論 上課須知', query='期中',
            run=fake_download, now='2026-12-07T23:00:00+08:00', look_fn=fake_look_hit,
        )
        self.assertEqual(len(res['files']), 1)
        self.assertIn('期中', seen['question'])
        self.assertIn('請完整抄出圖片中的重點文字', seen['question'])
        self.assertEqual(len(res['matches']), 1)

        # Query not present in OCR text -> not counted as match
        res_no_hit = brief.read_attachment(
            cfg, wf, '世政', '09/15 世界政治導論 上課須知', query='學號999999',
            run=fake_download, now='2026-12-07T23:00:00+08:00', look_fn=fake_look_hit,
        )
        self.assertEqual(res_no_hit['matches'], [])

        # Vision failure on an uncached workflow returns clear fallback message
        wf_fresh = self._seed_fictional_course()
        cfg_fresh = {'tronclass_repo': str(wf_fresh.root), 'state_dir': str(wf_fresh.root)}
        res_fail = brief.read_attachment(
            cfg_fresh, wf_fresh, '世政', '09/15 世界政治導論 上課須知', query='成績',
            run=fake_download, now='2026-12-07T23:00:00+08:00',
            look_fn=lambda p, q: dict(error='timeout', message='看圖逾時'),
        )
        self.assertIn('看圖逾時', res_fail['text'])
        self.assertIn('action=attachment', res_fail['text'])
        self.assertEqual(res_fail['matches'], [])


if __name__ == '__main__':
    unittest.main()
