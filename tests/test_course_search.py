from pathlib import Path
import types
import unittest

import brief
from test_workflow import fixture_root
from workflow import AcademicWorkflow


class CourseSearchAndImageAttachmentTests(unittest.TestCase):
    def _seed_course_with_old_syllabus(self):
        wf = AcademicWorkflow(fixture_root())
        posts = [
            dict(
                id='announcement:388071:1001', kind='announcement', course='國際關係與亞太現勢',
                title='10/2日 國關課 上課須知',
                description='本學期上課有關期中書面報告及期末筆試的相關注意事項，公布如下附檔！',
                published_at='2026-10-01T10:00:00+08:00', closed=False,
                source_requirements=dict(attachments=[
                    dict(id=9001, name='cdv_photo_blackboard.jpg', size=10),
                ]),
            ),
            dict(id='announcement:388071:1002', kind='announcement', course='國際關係與亞太現勢',
                 title='11/06 上課須知', description='第三章大綱', published_at='2026-11-05T10:00:00+08:00', closed=False),
            dict(id='announcement:388071:1003', kind='announcement', course='國際關係與亞太現勢',
                 title='11/20 上課須知', description='第五章大綱', published_at='2026-11-19T10:00:00+08:00', closed=False),
            dict(id='announcement:388071:1004', kind='announcement', course='國際關係與亞太現勢',
                 title='11/27 第七章上課大綱', description='如下附檔', published_at='2026-11-27T10:00:00+08:00', closed=False),
            dict(id='announcement:388071:1005', kind='announcement', course='國際關係與亞太現勢',
                 title='12/4 收期中報告', description='上午10:25收期中報告', published_at='2026-12-03T10:00:00+08:00', closed=False),
        ]
        wf.ingest('tronclass', 'announcement', posts, complete=True)
        return wf

    def test_course_without_query_hints_older_opening_announcements(self):
        wf = self._seed_course_with_old_syllabus()
        res = brief.course(wf, '國際關係', now='2026-12-07T23:00:00+08:00')
        self.assertIn('另有 2 篇較早公告', res['text'])
        self.assertIn('10/2日 國關課 上課須知', res['text'])

    def test_course_with_grading_query_and_nickname_finds_opening_syllabus_attachment(self):
        wf = self._seed_course_with_old_syllabus()
        res = brief.course(wf, '國關課', now='2026-12-07T23:00:00+08:00', query='成績比例')
        self.assertEqual(res['matched'], ['國際關係與亞太現勢'])
        self.assertIn('10/2日 國關課 上課須知', res['text'])
        self.assertIn('cdv_photo_blackboard.jpg', res['text'])

    def test_read_attachment_reads_image_via_vision(self):
        wf = self._seed_course_with_old_syllabus()
        cfg = {'tronclass_repo': str(wf.root), 'state_dir': str(wf.root)}

        def fake_download(args):
            # args = [cli, 'download', 'upload', '9001', '-d', folder]
            folder = Path(args[5])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'cdv_photo_blackboard.jpg').write_bytes(b'\xff\xd8\xff\xe0123456')
            return types.SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

        seen = {}
        def fake_look(path, question):
            seen['path'] = path
            seen['question'] = question
            return dict(text='平時成績 30%、期中讀書報告 30%、期末考筆試 40%（open book）')

        res = brief.read_attachment(
            cfg, wf, '國關', '10/2日 國關課 上課須知', query='成績比例',
            run=fake_download, now='2026-12-07T23:00:00+08:00', look_fn=fake_look,
        )
        self.assertEqual(len(res['files']), 1)
        self.assertIn('平時成績 30%', res['text'])
        self.assertIn('期末考筆試 40%', res['text'])
        self.assertEqual(seen['question'], '成績比例')


if __name__ == '__main__':
    unittest.main()
