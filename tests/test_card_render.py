from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import hashlib
import importlib.util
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

    def test_text_is_the_default_everywhere_and_a_picture_only_on_request(self):
        # 12/25 the owner: turn the picture into text that is easy to read.
        def forbidden(*args, **kwargs):
            raise AssertionError('no picture may be drawn by default')
        workflow = AcademicWorkflow(fixture_root())
        workflow.ingest('tronclass', 'homework', [
            dict(id='h1', kind='homework', title='作業5', course='作業系統', due_at='2026-12-08T12:00:00+08:00', submitted=False, closed=False),
        ], complete=True)
        config = {'daily_hour': 8, 'preparation_enabled': False, 'always_send_daily': True}
        with patch.object(card_render, 'render_card_png', side_effect=forbidden):
            self.assertNotIn('files', brief.build(config, workflow, now='2026-12-07T08:00:00+08:00', render_image=True))
            publisher.prepare_digest(workflow, config, now='2026-12-07T08:00:00+08:00')
            phone = PhotoTransport()
            workflow.publish(phone, now='2026-12-07T08:00:00+08:00', kinds={'digest'})
            publisher.prepare_evening(workflow, config, now='2026-12-07T21:00:00+08:00')
            workflow.publish(phone, now='2026-12-07T21:00:00+08:00', kinds={'digest'})
        self.assertEqual((len(phone.photos), len(phone.texts)), (0, 2))
        self.assertIn('**作業系統｜作業5**\n明天 12:00・還有 1 天', phone.texts[0])
        self.assertTrue(phone.texts[1].startswith('**🌙 明天 12/08（二）**\n📌 明天截止\n**作業系統｜作業5**\n12:00 截止'), phone.texts[1])

    def test_text_says_everything_the_picture_says(self):
        item = lambda **kw: dict(dict(course='', title='', due_text='', countdown='', tentative=False, conflict=False, kind='upcoming'), **kw)
        spec = dict(title='📚 今日學業', notes=['＋另有 9 項'], footer_hint='要看全部', sections=[
            dict(kind='overdue', label='已過期', items=[item(course='普物', title='習題', due_text='12/06（日）24:00 截止', countdown='已過期')]),
            dict(kind='upcoming', label='接下來', items=[
                item(course='固態物理', title='期末考', due_text='12/28（一）09:10', tentative=True, place='ES805、ES806'),
                item(course='資料庫', title='專題', due_text='12/10（四）23:59', conflict=True),
                item(course='旅遊', title='東京', due_text='12/20｜⚠️紀錄矛盾：日期', conflict=True, conflict_label='紀錄矛盾'),
                item(title='沒有課名的 **講座**', due_text='日期未確認', countdown='待確認', tentative=True)]),
            dict(kind='later', label='空的', items=[])])
        text = card_render.build_card_text(spec)
        self.assertEqual(text, '\n'.join([
            '**📚 今日學業**', '⛔ 已過期', '**普物｜習題**', '12/06（日）24:00 截止・已過期', '',
            '📅 接下來', '**固態物理｜期末考**', '12/28（一）09:10・待核對', '📍 ES805、ES806', '',
            '**資料庫｜專題**', '12/10（四）23:59・日期矛盾', '',
            '**旅遊｜東京**', '12/20｜⚠️紀錄矛盾：日期', '',
            '**沒有課名的 講座**', '日期未確認', '', '＋另有 9 項', '要看全部']))
        html = card_render.build_card_html(spec)
        for part in ('普物', '習題', '12/06（日）24:00 截止', '固態物理', 'ES805、ES806', '日期矛盾', '12/20｜⚠️紀錄矛盾：日期', '日期未確認', '＋另有 9 項'):
            self.assertIn(part, html)
            self.assertIn(part, text)
        self.assertEqual(card_render.build_card_text(dict(title='x', empty_text='沒事')), '**x**\n沒事')
        lone = dict(spec, sections=[dict(kind='upcoming', label='接下來', items=[item(title='甲', due_text='今天 12:00')])], notes=[], footer_hint='')
        self.assertEqual(card_render.build_card_text(lone), '**📚 今日學業**\n\n**甲**\n今天 12:00')
        self.assertEqual(card_render.build_card_text(dict(lone, title='', lead='14 天內 1 項')), '14 天內 1 項\n\n**甲**\n今天 12:00')

    def test_bold_lines_reach_telegram_as_entities_at_the_right_place(self):
        plain, bold = publisher.styled('**📚 今日學業**\n📅 接下來\n**固態物理｜期末考**\n2**3 不是粗體')
        self.assertEqual(plain, '📚 今日學業\n📅 接下來\n固態物理｜期末考\n2**3 不是粗體')
        raw = plain.encode('utf-16-le')  # Telegram counts UTF-16 units; the emoji takes two
        self.assertEqual([raw[e['offset'] * 2:(e['offset'] + e['length']) * 2].decode('utf-16-le') for e in bold], ['📚 今日學業', '固態物理｜期末考'])
        plain, bold = publisher.styled('\n'.join(['**' + '長' * 99 + '**'] * 60))
        self.assertLessEqual(len(plain), 4000)
        self.assertEqual(publisher.styled('**注意** 請核對 **日期**'), ('**注意** 請核對 **日期**', []))  # not one bold line
        self.assertNotIn('**', plain)
        self.assertTrue(all(e['offset'] + e['length'] <= len(plain) for e in bold))
        self.assertEqual(len(publisher.styled('字' * 5000)[0]), 4000)
        units = lambda text: len(text.encode('utf-16-le')) // 2
        for text in ('📚' * 3000, '字' + '📚' * 3000, '字' * 3999 + '\n📚📚', '字' * 4000 + '\n後面', '字' * 3998 + '\n\n\n後面'):
            plain = publisher.styled(text)[0]
            self.assertTrue(3999 <= units(plain) <= 4000, units(plain))
            self.assertTrue(text.startswith(plain))

        transport = publisher.TelegramTransport({})
        transport._credentials = ('t', '42')
        sent = []
        transport.request = lambda method, data, kind='application/json': sent.append(json.loads(data)) or dict(message_id=1)
        transport.send_text('**標題**\n內容')
        transport.send_text('沒有粗體')
        self.assertEqual((sent[0]['text'], sent[0]['entities']), ('標題\n內容', [dict(type='bold', offset=0, length=2)]))
        self.assertNotIn('entities', sent[1])

    def test_live_check_catches_a_cramped_or_unbold_list(self):
        path = Path(__file__).parent / 'live/telegram_smoke.py'
        found = importlib.util.spec_from_file_location('telegram_smoke', path)
        smoke = importlib.util.module_from_spec(found)
        found.loader.exec_module(smoke)
        clock = datetime(2026, 12, 7, 8, 0, tzinfo=TAIPEI)
        active = [dict(key=str(n), course='作業系統', title='作業' + str(n), kind='homework', due_at='2026-12-' + day, confidence='verified')
                  for n, day in enumerate(('07T12:00:00+08:00', '09T00:00:00+08:00', '17T23:59:00+08:00'))]
        plain, entities = publisher.styled(publisher.digest_message(active, clock, header='📚 今日學業', shown=5))
        raw = plain.encode('utf-16-le')
        bold = [raw[e['offset'] * 2:(e['offset'] + e['length']) * 2].decode('utf-16-le') for e in entities]
        said = '最近有 3 項待辦。\n\n' + plain
        self.assertIsNone(smoke.layout_problem(said, bold))
        # Blank lines elsewhere must not hide two items stuck together, nor bold headings an unbold name.
        self.assertIn('沒有空行：作業系統｜作業1', smoke.layout_problem(said.replace('\n\n作業系統｜作業1', '\n作業系統｜作業1'), bold))
        self.assertIn('沒有粗體：作業系統｜作業1', smoke.layout_problem(said, [b for b in bold if '作業1' not in b] + ['接下來']))
        self.assertIn('**', smoke.layout_problem('**作業**\n今天 12:00', []))
        self.assertIn('沒有項目名稱', smoke.layout_problem('作業1\n\n今天 12:00', ['作業1']))
        self.assertIn('擠在同一行', smoke.layout_problem('14 天內 1 項\n\n作業1・今天 12:00', []))
        self.assertIsNone(smoke.layout_problem('14 天內沒有截止項目', []))
        self.assertTrue(smoke.named('問卷', '有興趣再看：問卷'))
        self.assertTrue(smoke.named('報名校園健走活動', '校園健走活動（12/16 結束）'))
        self.assertFalse(smoke.named('報名校園健走', '有興趣再看：報名趣味賽'))
        good = '14 天內 1 項\n\n甲｜作業\n12/28（一）・還有 3 天'
        self.assertIsNone(smoke.brief_problem(good, ['甲｜作業']))
        self.assertIsNone(smoke.brief_problem(good.replace('\n\n', '\n\n⏰ 今天、明天\n乙\n今天 12:00\n\n📅 接下來\n'), ['甲｜作業', '乙']))
        self.assertIsNone(smoke.brief_problem(good.replace('甲｜作業', '甲｜接下來的作業'), ['甲｜接下來的作業']))
        undated = good + '\n\n📝 沒寫期限\n乙｜補測\n重要\n\n丙｜填表'
        self.assertIsNone(smoke.brief_problem(undated, ['甲｜作業', '乙｜補測', '丙｜填表']))
        self.assertIsNone(smoke.brief_problem(undated + '\n\n⚠️ 日期或紀錄矛盾：請核對原始資料', ['甲｜作業', '乙｜補測', '丙｜填表']))
        self.assertIn('沒有粗體：丙', smoke.brief_problem(undated, ['甲｜作業', '乙｜補測']))
        for bad in (good.replace('14 天內 1 項', '14 天內 1 項，另有 9 項沒日期'), undated.replace('\n\n甲', '\n\n📅 接下來\n甲'), good.replace('\n\n', '\n\n📅 接下來\n'), good.replace('\n\n', '\n\n📚 學業待辦（14 天內）\n'), good + '\n\n＊待核對：看原文', '最近有 1 項待辦。\n\n' + good):
            self.assertIsNotNone(smoke.brief_problem(bad, ['甲｜作業']), bad)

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

        # Text digest_message & due_line also never emit "還有 已過期", and label deadline_conflicts
        conflict_item = dict(key='u4', course='資料結構', title='期中報告', kind='homework',
                             due_at='2026-12-08T00:00:00+08:00', confidence='verified',
                             deadline_conflicts=['2026-12-08T00:00:00+08:00', '2026-12-10T00:00:00+08:00'])
        msg_text = publisher.digest_message(active + [conflict_item], clock, header='⚠️ 期限提醒', shown=5, urgent_keys={'u2'})
        self.assertNotIn('還有 已過期', msg_text)
        self.assertIn('今天 24:00・日期矛盾', msg_text)
        self.assertIn('**普通物理｜力學習題**\n12/06（日）24:00 截止・已過期', msg_text)  # the old text said 12/07 00:00
        spec_c = publisher.digest_card_spec([conflict_item], clock, header='📚 今日學業', shown=5)
        self.assertEqual([s['kind'] for s in spec_c['sections']], ['upcoming'])
        self.assertEqual(spec_c['sections'][0]['items'][0]['countdown'], '')
        self.assertTrue(spec_c['sections'][0]['items'][0]['conflict'])
        cap_c = publisher.digest_caption([conflict_item], clock, header='📚 今日學業', shown=5)
        self.assertIn('日期矛盾', cap_c)
        self.assertNotIn('還有', cap_c)

    def test_brief_build_end_to_end_conflicts_needs_check_midnight_and_trips(self):
        # End-to-end through workflow.agenda() -> brief.academic() -> brief.build(render_image=True)
        root = fixture_root()
        workflow = AcademicWorkflow(root)
        workflow.ingest('tronclass', 'homework', [
            dict(id='h_mid', kind='homework', title='作業5', course='作業系統',
                 due_at='2026-12-16T00:00:00+08:00', submitted=False, closed=False),
            dict(id='h_conf', kind='homework', title='專題報告', course='資料庫',
                 due_at='2026-12-10T23:59:00+08:00', submitted=False, closed=False),
        ], complete=True)
        workflow.ingest('tronclass', 'announcement', [
            dict(id='a_conf', kind='announcement', title='專題報告改期', course='資料庫',
                 description='改成 12/12 交', needs_interpretation=True, closed=False),
            dict(id='a_nc', kind='announcement', title='教學評量', course='體育',
                 description='12/17 前填寫', needs_interpretation=True, closed=False),
        ], complete=True)
        inbox = {x['id']: x for x in workflow.inbox_items()}
        workflow.annotate(inbox['a_conf']['key'], inbox['a_conf']['source_revision'], dict(
            actionable=True, action='繳交', alias_of=inbox['h_conf']['key'],
            due_at='2026-12-12T23:59:00+08:00', due_quote='12/12', confidence='needs_check'))
        workflow.annotate(inbox['a_nc']['key'], inbox['a_nc']['source_revision'], dict(
            actionable=True, action='填寫',
            due_at='2026-12-17T23:59:00+08:00', due_quote='12/17', confidence='needs_check'))

        trips_file = root / 'opportunities.json'
        trips_file.write_text(json.dumps(dict(opportunities=[dict(
            id='t1', title='東京之旅', destination='東京', outbound_date='2026-12-20', return_date='2026-12-24',
            status='待決定', user_decision={'status': 'pending'},
            calendar_hold_check={'details': '2026-12-24'},
        )]), ensure_ascii=False), encoding='utf-8')

        captured = []
        def capture_runner(cmd, payload):
            captured.append(json.loads(payload.decode('utf-8')))
            return _fake_png_runner(cmd, payload)

        cfg = dict(brief_image=True, include_trips=True, trip_opportunities=str(trips_file))
        res = brief.build(cfg, workflow, now='2026-12-07T08:00:00+08:00', render_image=True, run=capture_runner)
        self.assertEqual(len(res.get('files') or []), 1)
        by_title = {x['title']: x for x in res['academic']}
        # Conflict item: never guesses a countdown or overdue status
        self.assertTrue(by_title['專題報告']['conflict'])
        self.assertEqual(by_title['專題報告']['countdown'], '')
        self.assertFalse(by_title['專題報告']['overdue'])
        self.assertFalse(by_title['專題報告']['urgent'])
        # needs_check item: no countdown, not overdue
        self.assertTrue(by_title['教學評量']['tentative'])
        self.assertEqual(by_title['教學評量']['countdown'], '')
        # Midnight 00:00 -> 12/15 24:00
        self.assertEqual(by_title['作業5']['when'], '12/15（二）24:00')

        spec = captured[0]
        html = card_render.build_card_html(spec)
        self.assertIn('日期矛盾', html)
        self.assertIn('待核對', html)
        self.assertIn('東京之旅', html)
        self.assertIn('紀錄矛盾', html)
        trip_sec = next(s for s in spec['sections'] if s['label'] == '旅遊')
        self.assertEqual(trip_sec['items'][0]['kind'], 'upcoming')

        # Missing trips file with no academic items still renders a card showing "旅遊紀錄讀不到（未確認）"
        empty_wf = AcademicWorkflow(fixture_root())
        captured.clear()
        res_missing = brief.build(
            dict(brief_image=True, include_trips=True, trip_opportunities=str(root / 'nope.json')),
            empty_wf, now='2026-12-07T08:00:00+08:00', render_image=True, run=capture_runner,
        )
        self.assertEqual(len(res_missing.get('files') or []), 1)
        self.assertIn('旅遊紀錄讀不到（未確認）', card_render.build_card_html(captured[0]))

        # Concurrent calls produce distinct filenames
        r1 = brief.build(cfg, workflow, now='2026-12-07T08:00:00+08:00', render_image=True, run=capture_runner)
        r2 = brief.build(cfg, workflow, now='2026-12-07T08:00:00+08:00', render_image=True, run=capture_runner)
        self.assertNotEqual(r1['files'][0], r2['files'][0])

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
