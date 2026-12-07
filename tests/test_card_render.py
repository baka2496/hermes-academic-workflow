from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import hashlib
import json
import types
import unittest

import brief
import card_render
import publisher
from test_workflow import NativeTasks, Transport, fixture_root
from workflow import AcademicWorkflow


TAIPEI = timezone(timedelta(hours=8))


class PhotoTransport(Transport):
    def __init__(self):
        super().__init__()
        self.photos = []

    def send_photo(self, path, caption=''):
        self.photos.append((str(path), caption))
        return {'message_id': 'photo-' + str(len(self.photos))}


def _fake_png_runner(cmd, payload):
    out_path = Path(cmd[-1])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Minimal valid PNG header + payload bytes for test verification
    out_path.write_bytes(b'\x89PNG\r\n\x1a\n' + hashlib.sha256(payload).digest())
    return types.SimpleNamespace(
        returncode=0,
        stdout=json.dumps({'ok': True, 'path': str(out_path)}, ensure_ascii=False).encode('utf-8'),
        stderr=b'',
    )


class CardRenderTests(unittest.TestCase):
    def test_build_card_html_escapes_and_renders_sections(self):
        spec = dict(
            title='📚 今日學業',
            subtitle='共列出 2 項近期待辦',
            date_label='12/07 週一 08:00',
            tone='urgent',
            sections=[
                dict(
                    kind='urgent',
                    label='24 小時內截止',
                    items=[dict(course='作業系統', title='作業5 <script>alert(1)</script>', due_text='今天 24:00', countdown='還有 8 小時', tentative=False, kind='urgent')],
                ),
                dict(
                    kind='upcoming',
                    label='接下來',
                    items=[dict(course='體育', title='期末教學評量', due_text='12/17（四）23:59', countdown='', tentative=True, kind='upcoming')],
                ),
            ],
            notes=['＋另有 9 項（較晚或沒日期）'],
            footer_hint='要看全部，傳「最近有什麼事」給我',
        )
        html = card_render.build_card_html(spec)
        self.assertIn('#151e2c', html)  # dark mode surface
        self.assertIn('width: 390px;', html)
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        self.assertIn('待核對', html)
        self.assertIn('還有 8 小時', html)
        self.assertIn('＋另有 9 項（較晚或沒日期）', html)

    def test_digest_card_spec_and_caption_handle_overdue_and_midnight(self):
        clock = datetime(2026, 12, 7, 8, 0, tzinfo=TAIPEI)
        active = [
            dict(key='k1', course='普通物理', title='力學習題', kind='homework', due_at='2026-12-06T23:59:00+08:00', confidence='verified'),
            dict(key='k2', course='作業系統', title='作業5', kind='homework', due_at='2026-12-16T00:00:00+08:00', confidence='verified'),
            dict(key='k3', course='體育', title='期末教學評量', kind='announcement', due_at='2026-12-17T23:59:00+08:00', confidence='needs_check'),
        ]
        spec = publisher.digest_card_spec(active, clock, header='📚 今日學業', shown=5)
        self.assertEqual([s['kind'] for s in spec['sections']], ['overdue', 'upcoming'])
        self.assertEqual(spec['sections'][0]['items'][0]['countdown'], '已過期')
        self.assertEqual(spec['sections'][1]['items'][0]['due_text'], '12/15（二）24:00')
        self.assertTrue(spec['sections'][1]['items'][1]['tentative'])

        cap = publisher.digest_caption(active, clock, header='📚 今日學業', shown=5)
        self.assertIn('已過期：普通物理｜力學習題', cap)
        self.assertNotIn('還有 已過期', cap)

    def test_prepare_digest_and_publish_sends_photo_when_rendered(self):
        workflow = AcademicWorkflow(fixture_root())
        workflow.ingest('tronclass', 'homework', [
            dict(id='h1', kind='homework', title='作業5', course='作業系統', due_at='2026-12-16T00:00:00+08:00', submitted=False, closed=False),
        ], complete=True)
        config = {'daily_hour': 8, 'preparation_enabled': False, 'always_send_daily': True, 'digest_image': True}

        real_render = card_render.render_card_png

        def fake_render(cfg, spec, out_path, *, run=None, **kw):
            return real_render(cfg, spec, out_path, run=_fake_png_runner)

        with patch.object(card_render, 'render_card_png', side_effect=fake_render):
            prep = publisher.prepare_digest(workflow, config, now='2026-12-07T08:00:00+08:00')
        self.assertEqual(prep['state'], 'prepared')

        transport = PhotoTransport()
        res = workflow.publish(transport, now='2026-12-07T08:00:00+08:00', kinds={'digest'})
        self.assertEqual(res[0]['state'], 'sent')
        self.assertEqual(len(transport.photos), 1)
        self.assertEqual(len(transport.texts), 0)
        self.assertTrue(transport.photos[0][0].endswith('今日學業.png'))
        self.assertIn('作業系統｜作業5', transport.photos[0][1])

    def test_publish_falls_back_to_text_when_photo_missing_or_transport_has_no_send_photo(self):
        workflow = AcademicWorkflow(fixture_root())
        workflow.ingest('tronclass', 'homework', [
            dict(id='h1', kind='homework', title='作業5', course='作業系統', due_at='2026-12-16T00:00:00+08:00', submitted=False, closed=False),
        ], complete=True)
        config = {'daily_hour': 8, 'preparation_enabled': False, 'always_send_daily': True, 'digest_image': True}

        real_render = card_render.render_card_png

        def fake_render(cfg, spec, out_path, *, run=None, **kw):
            return real_render(cfg, spec, out_path, run=_fake_png_runner)

        with patch.object(card_render, 'render_card_png', side_effect=fake_render):
            publisher.prepare_digest(workflow, config, now='2026-12-07T08:00:00+08:00')

        # Standard Transport (no send_photo) falls back to send_text seamlessly
        plain = Transport()
        res = workflow.publish(plain, now='2026-12-07T08:00:00+08:00', kinds={'digest'})
        self.assertEqual(res[0]['state'], 'sent')
        self.assertEqual(len(plain.texts), 1)

    def test_brief_build_with_render_image_returns_files_and_reply(self):
        workflow = AcademicWorkflow(fixture_root())
        workflow.ingest('tronclass', 'homework', [
            dict(id='h1', kind='homework', title='作業5', course='作業系統', due_at='2026-12-16T00:00:00+08:00', submitted=False, closed=False),
        ], complete=True)
        res = brief.build({'brief_image': True}, workflow, now='2026-12-07T08:00:00+08:00', render_image=True, run=_fake_png_runner)
        self.assertEqual(len(res.get('files') or []), 1)
        self.assertTrue(Path(res['files'][0]).is_file())
        self.assertIn('MEDIA:', res.get('reply', ''))

        # Disabled via config -> no files
        res_off = brief.build({'brief_image': False}, workflow, now='2026-12-07T08:00:00+08:00', render_image=True, run=_fake_png_runner)
        self.assertNotIn('files', res_off)

    def test_utc_midnight_and_urgent_edge_cases(self):
        clock = datetime(2026, 12, 7, 8, 0, tzinfo=TAIPEI)
        active = [
            # UTC 2026-12-15T16:00:00Z == Taipei 2026-12-16 00:00 == 12/15 24:00
            dict(key='u1', course='作業系統', title='作業5', kind='homework', due_at='2026-12-15T16:00:00Z', confidence='verified'),
            # Overdue urgent item at Taipei midnight (2026-12-06T16:00:00Z == 2026-12-07 00:00 == 12/06 24:00)
            dict(key='u2', course='普通物理', title='力學習題', kind='homework', due_at='2026-12-06T16:00:00Z', confidence='verified'),
            # Undated urgent item
            dict(key='u3', course='體育', title='待定項目', kind='homework', due_at=None, confidence='verified'),
        ]
        spec = publisher.digest_card_spec(active, clock, header='⚠️ 期限提醒', shown=5, urgent_keys={'u2', 'u3'})
        soon_items = next(s['items'] for s in spec['sections'] if s['kind'] == 'urgent')
        by_title = {x['title']: x for x in soon_items}
        self.assertEqual(by_title['力學習題']['countdown'], '已過期')
        self.assertEqual(by_title['力學習題']['kind'], 'overdue')
        self.assertEqual(by_title['力學習題']['due_text'], '12/06（日）24:00 截止')
        self.assertEqual(by_title['待定項目']['due_text'], '日期未確認')
        self.assertEqual(by_title['待定項目']['countdown'], '待確認')

        upcoming_items = next(s['items'] for s in spec['sections'] if s['kind'] == 'upcoming')
        self.assertEqual(upcoming_items[0]['due_text'], '12/15（二）24:00')

        cap = publisher.digest_caption(active, clock, header='⚠️ 期限提醒', shown=5, urgent_keys={'u2'})
        self.assertIn('12/06（日）24:00 截止', cap)
        self.assertNotIn('還有 已過期', cap)

    def test_brief_card_spec_includes_trips_and_conflicts(self):
        clock = datetime(2026, 12, 7, 8, 0, tzinfo=TAIPEI)
        items = [
            dict(due=datetime(2026, 12, 6, 23, 59, tzinfo=TAIPEI), course='普通物理', title='舊作業', name='普通物理 舊作業',
                 when='12/06（日）', countdown='已過期', overdue=True, urgent=False, tentative=False, conflict=False),
            dict(due=datetime(2026, 12, 12, 23, 59, tzinfo=TAIPEI), course='作業系統', title='專題', name='作業系統 專題',
                 when='12/12（六）', countdown='還有 5 天', overdue=False, urgent=False, tentative=True, conflict=True),
        ]
        trips_list = [dict(id='t1', name='東京之旅', when='12/20–12/24', status='待決定', problems=['日期'])]
        spec = brief.brief_card_spec(items, 0, 0, clock, days=14, trips_list=trips_list, trips_enabled=True)
        labels = [s['label'] for s in spec['sections']]
        self.assertIn('已過期・還沒完成', labels)
        self.assertIn('旅遊', labels)
        html = card_render.build_card_html(spec)
        self.assertIn('日期矛盾', html)
        self.assertIn('東京之旅', html)
        self.assertIn('⚠️紀錄矛盾：日期', html)

    def test_publish_fallbacks_for_deleted_tampered_or_rejected_photo(self):
        for mode in ('missing', 'tampered', 'rejected'):
            workflow = AcademicWorkflow(fixture_root())
            workflow.ingest('tronclass', 'homework', [
                dict(id='h1', kind='homework', title='作業5', course='作業系統', due_at='2026-12-16T00:00:00+08:00', submitted=False, closed=False),
            ], complete=True)
            config = {'daily_hour': 8, 'preparation_enabled': False, 'always_send_daily': True, 'digest_image': True}
            real_render = card_render.render_card_png
            with patch.object(card_render, 'render_card_png', side_effect=lambda cfg, spec, out_path, **kw: real_render(cfg, spec, out_path, run=_fake_png_runner)):
                publisher.prepare_digest(workflow, config, now='2026-12-07T08:00:00+08:00')
            pub = workflow.publications()[0]
            photo_path = Path(pub['payload']['photo']['path'])
            if mode == 'missing':
                photo_path.unlink()
                transport = PhotoTransport()
            elif mode == 'tampered':
                photo_path.write_bytes(b'corrupted-bytes')
                transport = PhotoTransport()
            else:
                class RejectPhoto(PhotoTransport):
                    def send_photo(self, path, caption=''):
                        raise ValueError('Telegram rejected delivery: HTTP 400 wrong file')
                transport = RejectPhoto()
            res = workflow.publish(transport, now='2026-12-07T08:00:00+08:00', kinds={'digest'})
            self.assertEqual(res[0]['state'], 'sent', msg=mode)
            self.assertEqual(len(transport.texts), 1, msg=mode)
            self.assertEqual(len(transport.photos), 0, msg=mode)

    def test_render_card_png_default_runner_uses_tronclass_venv_and_timeout(self):
        root = fixture_root()
        fake_py = root / 'repo/.venv/Scripts/python.exe'
        fake_py.parent.mkdir(parents=True, exist_ok=True)
        fake_py.write_bytes(b'')
        out_png = root / 'out.png'
        seen = {}

        def fake_subproc(cmd, **kwargs):
            seen['cmd'] = cmd
            seen['kwargs'] = kwargs
            out_png.write_bytes(b'\x89PNG\r\n\x1a\n1234')
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'ok': True, 'path': str(out_png)}).encode('utf-8'), stderr=b'')

        with patch('card_render.subprocess.run', side_effect=fake_subproc):
            saved = card_render.render_card_png({'tronclass_repo': str(root / 'repo')}, {'title': 'T'}, out_png, timeout=15)
        self.assertEqual(saved, out_png)
        self.assertEqual(seen['cmd'][0], str(fake_py))
        self.assertEqual(seen['kwargs']['timeout'], 15)
        self.assertEqual(seen['kwargs']['cwd'], str(root / 'repo'))
        self.assertNotIn('PYTHONPATH', seen['kwargs']['env'])


if __name__ == '__main__':
    unittest.main()
