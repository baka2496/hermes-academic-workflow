"""Hermes update compatibility check (compat.py) and how the scheduler reports it.

12/02 and 12/15: Store updates of Hermes silently broke the plugin (image note format, moved module);
the owner found out days later from wrong answers. These tests pin that the check finds both kinds of
change and that the owner hears within one scheduler tick."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType,SimpleNamespace
from unittest.mock import patch
import os
import re
import sys
import unittest

import compat
import native
import vision
from workflow import AcademicWorkflow
from publisher import prepare_health,hermes_compat
from test_workflow import fixture_root
from test_automation import sent_ok


def modules(**tree):
    """Fake Hermes modules for sys.modules: {'agent.x': {'name': obj}}; parents are created too."""
    made={}
    for name,attrs in tree.items():
        parts=name.split('.')
        for i in range(1,len(parts)+1):made.setdefault('.'.join(parts[:i]),ModuleType('.'.join(parts[:i])))
        for key,value in attrs.items():setattr(made[name],key,value)
    for name,module in made.items():
        if '.' in name:setattr(made[name.rsplit('.',1)[0]],name.rsplit('.',1)[1],module)
    return patch.dict(sys.modules,made)


def source(text):
    folder=TemporaryDirectory();path=Path(folder.name)/'plugin_code.py'
    path.write_text(text,encoding='utf-8')
    return folder,path


class ScanTests(unittest.TestCase):
    def test_scan_finds_imports_attributes_calls_and_hooks_but_not_other_libraries(self):
        folder,path=source(
            'import json\n'
            'import hermes_yaml as yaml\n'
            'from hermes_cli import kanban_db as kb\n'
            'def f(ctx):\n'
            '    from agent.secret_scope import get_secret\n'
            '    get_secret("TOKEN", default="")\n'
            '    kb.write_txn(1)\n'
            '    yaml.safe_load("x")\n'
            '    json.loads("{}")\n'
            '    ctx.register_tool(name="t", toolset="s", schema={}, handler=f)\n'
            '    ctx.register_hook("pre_llm_call", f)\n')
        with folder:
            uses,hooks=compat.scan([path])
        names={'.'.join([u['module']]+u['attrs']) for u in uses}
        self.assertTrue({'hermes_yaml','hermes_yaml.safe_load','hermes_cli.kanban_db','hermes_cli.kanban_db.write_txn',
            'agent.secret_scope.get_secret','hermes_cli.plugins_context.PluginContext.register_tool'}<=names,names)
        self.assertFalse(any('json' in n for n in names))
        call=next(u for u in uses if u['attrs']==['get_secret'])['calls'][0]
        self.assertEqual((call['positional'],call['keywords']),(1,['default']))
        self.assertEqual(hooks,{'pre_llm_call':'plugin_code.py:11'})

    def test_real_plugin_code_is_scanned(self):
        uses,hooks=compat.scan(compat.default_sources())
        names={'.'.join([u['module']]+u['attrs']) for u in uses}
        self.assertIn('hermes_cli.kanban_db.complete_task',names)
        self.assertIn('gateway.session_context.get_session_env',names)
        self.assertEqual(set(hooks),{'pre_llm_call','pre_tool_call','post_llm_call'})


class CheckTests(unittest.TestCase):
    def problems(self,text,hooks_ok=('pre_llm_call',),**tree):
        folder,path=source(text)
        tree.setdefault('hermes_cli.plugins',{'VALID_HOOKS':set(hooks_ok)})
        with folder,modules(**tree):
            return compat.check_uses(*compat.scan([path]))

    def test_moved_module_is_reported_unless_a_fallback_import_still_works(self):
        # 12/15: delegated_profile_scope moved from tools.delegate_tool_routes to agent.subagents.routes.
        moved={'agent.subagents.routes':{'delegated_profile_scope':lambda home:None}}
        old='def f():\n    from tools.delegate_tool_routes import delegated_profile_scope\n    delegated_profile_scope(1)\n'
        found=self.problems(old,**moved)
        self.assertTrue(found and all(p['what']=='tools.delegate_tool_routes.delegated_profile_scope' for p in found),found)
        both=('def f():\n    try:\n        from agent.subagents.routes import delegated_profile_scope\n'
              '    except ImportError:\n        from tools.delegate_tool_routes import delegated_profile_scope\n'
              '    delegated_profile_scope(1)\n')
        self.assertEqual(self.problems(both,**moved),[])
        gone=self.problems(both)
        self.assertEqual({p['what'] for p in gone},{'agent.subagents.routes.delegated_profile_scope','tools.delegate_tool_routes.delegated_profile_scope'})

    def test_changed_function_arguments_are_reported(self):
        def complete_task(conn,task_id,*,result=''):pass
        def lenient(*args,**kwargs):pass
        text=('from hermes_cli.kanban_db import complete_task,block_task\n'
              'complete_task(1,2,summary="x")\ncomplete_task(1,2,3)\ncomplete_task(1)\nblock_task(1,2,3,anything=4)\n')
        found=self.problems(text,**{'hermes_cli.kanban_db':{'complete_task':complete_task,'block_task':lenient}})
        details=' '.join(p['detail'] for p in found)
        self.assertIn('不再接受參數 summary',details)
        self.assertIn('最多只收 2 個位置參數',details)
        self.assertIn('多了必填參數 task_id',details)
        self.assertFalse(any('block_task' in p['what'] for p in found))

    def test_except_exception_is_error_handling_not_an_import_fallback(self):
        # Review 12/17: both branches of try/except Exception were treated as either-or.
        text=('from hermes_cli import kanban_db as kb\n'
              'def f():\n    try:\n        kb.complete_task(1)\n    except Exception:\n        kb.block_task(1)\n')
        found=self.problems(text,**{'hermes_cli.kanban_db':{'block_task':lambda x:None}})
        self.assertEqual([p['what'] for p in found],['hermes_cli.kanban_db.complete_task'])

    def test_plain_import_without_alias_is_followed(self):
        def safe_load(stream):pass
        found=self.problems('import hermes_yaml\nimport hermes_cli.kanban_db\nhermes_yaml.safe_load(1, loader=2)\nhermes_cli.kanban_db.gone()\n',
            **{'hermes_yaml':{'safe_load':safe_load},'hermes_cli.kanban_db':{}})
        self.assertEqual(sorted(p['what'] for p in found),['hermes_cli.kanban_db.gone','hermes_yaml.safe_load'])

    def test_plugin_hooks_and_registration_api_are_checked(self):
        class PluginContext:
            def register_hook(self,hook_name,callback):pass
            def register_tool(self,name,toolset,schema,handler):pass
        text=('def register(ctx):\n    ctx.register_hook("pre_llm_call", register)\n    ctx.register_hook("old_hook", register)\n'
              '    ctx.register_tool(name="a", toolset="b", schema={}, handler=register, emoji="x")\n')
        found=self.problems(text,**{'hermes_cli.plugins_context':{'PluginContext':PluginContext}})
        self.assertEqual(sorted(p['what'] for p in found),['hermes_cli.plugins_context.PluginContext.register_tool','hook old_hook'])
        self.assertIn('emoji',found[0]['detail'])


class ImageNoteTests(unittest.TestCase):
    def check(self,hint):
        def build(text,paths):
            return [{'type':'text','text':text+'\n\n'+hint.format(paths[0])},{'type':'image_url'}],[]
        with modules(**{'agent.image_routing':{'build_native_content_parts':build}}):
            return compat.check_image_note()

    def test_the_note_hermes_writes_today_is_read(self):
        self.assertEqual(self.check('[Image attached at: {}]'),[])
        self.assertEqual(self.check('[If you need a closer look, use vision_analyze with image_url: {} ~]'),[])

    def test_a_new_note_format_or_our_old_pattern_is_reported(self):
        # 12/02: the note changed and photos were never looked at automatically for two weeks.
        self.assertEqual(self.check('[Photo saved to {}]')[0]['what'],'圖片標記格式')
        old=re.compile(r'image_url:\s*([A-Za-z]:[\\/][^\s~\]]+\.(?:png|jpe?g|webp|gif|bmp|heic))',re.I)
        with patch.object(vision,'IMAGE_NOTE',old):
            self.assertEqual(self.check('[Image attached at: {}]')[0]['what'],'圖片標記格式')

    def test_the_test_picture_is_a_valid_png(self):
        import struct,zlib
        png=compat.tiny_png();self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        at=8
        while at<len(png):
            size,kind=struct.unpack('>I4s',png[at:at+8]);data=png[at+8:at+8+size]
            self.assertEqual(struct.unpack('>I',png[at+8+size:at+12+size])[0],zlib.crc32(kind+data))
            if kind==b'IDAT':self.assertEqual(zlib.decompress(data),b'\x00\xff\xff\xff')
            at+=12+size
        self.assertEqual(kind,b'IEND')

    def test_a_missing_builder_is_reported_not_passed(self):
        with modules(**{'agent.image_routing':{}}):
            self.assertIn('無法產生',compat.check_image_note()[0]['detail'])


class SchedulerTests(unittest.TestCase):
    def config(self):return {'daily_hour':8,'hermes_root':str(fixture_root())}

    def test_checked_once_per_hermes_version_and_failures_retry_then_report(self):
        workflow=AcademicWorkflow(fixture_root());calls=[]
        def check(payload,home):calls.append(payload);return {'checked':60,'problems':[]}
        self.assertEqual(hermes_compat(workflow,self.config(),payloads=['P1'],check=check)[0],[])
        hermes_compat(workflow,self.config(),payloads=['P1'],check=check)
        self.assertEqual(calls,['P1'])
        hermes_compat(workflow,self.config(),payloads=['P2'],check=check)
        self.assertEqual(calls,['P1','P2'])
        crashes=[]
        def crash(payload,home):crashes.append(1);raise RuntimeError('boom')
        run=lambda t:hermes_compat(workflow,self.config(),payloads=['P3'],check=crash,now='2026-12-15T'+t+':00+08:00')
        for t in ('09:00','09:05'):self.assertEqual(run(t)[0],[])
        self.assertIn('無法執行',run('09:10')[0][0]['detail'])
        run('09:15');self.assertEqual(len(crashes),3) # gave up for now
        run('15:10');self.assertEqual(len(crashes),4) # tries again six hours later
        self.assertEqual(hermes_compat(workflow,self.config(),payloads=['P3'],check=check,now='2026-12-15T21:10:00+08:00')[0],[])
        self.assertEqual(hermes_compat(workflow,{'daily_hour':8},payloads=['P4'],check=crash)[0],[])

    def test_owner_hears_at_once_what_broke_and_again_when_it_is_fixed(self):
        workflow=AcademicWorkflow(fixture_root())
        broken=[{'what':'tools.delegate_tool_routes.delegated_profile_scope','where':'native.py:111','detail':'找不到（ModuleNotFoundError）'}]
        result=prepare_health(workflow,{'daily_hour':8},now='2026-12-15T09:00:00+08:00',gateways=[],compat=broken)
        self.assertEqual(result['state'],'prepared')
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T09:00:00+08:00',kinds={'health'})
        self.assertIn('1 項不見或改了',transport.texts[0]);self.assertIn('delegated_profile_scope',transport.texts[0])
        self.assertIn('（native.py）',transport.texts[0]);self.assertNotIn('ModuleNotFoundError',transport.texts[0])
        prepare_health(workflow,{'daily_hour':8},now='2026-12-15T09:05:00+08:00',gateways=[],compat=[])
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T09:05:00+08:00',kinds={'health'})
        self.assertIn('已恢復：Hermes 相容性',transport.texts[0])

    def test_restart_notice_says_the_check_passed(self):
        workflow=AcademicWorkflow(fixture_root());config={'daily_hour':8}
        prepare_health(workflow,config,now='2026-12-15T16:00:00+08:00',gateways=['old'],restart=lambda c:None,compat=[])
        with patch('publisher.hermes_compat',return_value=([],{'problems':[],'checked':61})):
            prepare_health(workflow,dict(config,hermes_root=str(fixture_root()),check_gateway=True),
                now='2026-12-15T16:05:00+08:00',gateways=[],restart=lambda c:None)
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T16:05:00+08:00',kinds={'health'})
        self.assertIn('已自動重啟到新版',transport.texts[0]);self.assertIn('61 項 Hermes 功能也檢查過，都還在',transport.texts[0])

    def test_restart_notice_lists_what_broke_and_the_alert_is_not_repeated(self):
        # Review 12/17: the notice promised a "next message" that the alert bookkeeping never sent.
        workflow=AcademicWorkflow(fixture_root());config={'daily_hour':8}
        broken=[{'what':'agent.subagents.routes.delegated_profile_scope','where':'native.py:111','detail':'找不到（X）'},
                {'what':'agent.subagents.routes.delegated_profile_scope','where':'commander_gate.py:63','detail':'找不到（X）'}]
        with_check=lambda:patch('publisher.hermes_compat',return_value=(broken,{'problems':broken,'checked':61}))
        # Found while the gateway restarts: the alert goes out first, the restart notice points back to it.
        prepare_health(workflow,config,now='2026-12-15T16:00:00+08:00',gateways=['old'],restart=lambda c:None,compat=broken)
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T16:00:00+08:00',kinds={'health'})
        self.assertIn('1 項不見或改了',transport.texts[0])
        with with_check():
            prepare_health(workflow,dict(config,hermes_root=str(fixture_root())),now='2026-12-15T16:05:00+08:00',gateways=[],restart=lambda c:None)
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T16:05:00+08:00',kinds={'health'})
        self.assertIn('已自動重啟到新版',transport.texts[0]);self.assertIn('（前一則已說明）',transport.texts[0])
        # Found only when the restart is reported: the notice itself lists it, once.
        workflow=AcademicWorkflow(fixture_root())
        prepare_health(workflow,config,now='2026-12-15T16:00:00+08:00',gateways=['old'],restart=lambda c:None,compat=[])
        with with_check():
            prepare_health(workflow,dict(config,hermes_root=str(fixture_root())),now='2026-12-15T16:05:00+08:00',gateways=[],restart=lambda c:None)
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T16:05:00+08:00',kinds={'health'})
        self.assertEqual(len(transport.texts),1)
        self.assertIn('已自動重啟到新版',transport.texts[0]);self.assertIn('有 1 項跟新版對不上',transport.texts[0])
        self.assertIn('delegated_profile_scope 不見了（native.py、commander_gate.py）',transport.texts[0])
        prepare_health(workflow,config,now='2026-12-15T16:10:00+08:00',gateways=[],compat=broken)
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T16:10:00+08:00',kinds={'health'})
        self.assertEqual(transport.texts,[])
        prepare_health(workflow,config,now='2026-12-15T18:00:00+08:00',gateways=[],compat=[])
        transport=sent_ok();workflow.publish(transport,now='2026-12-15T18:00:00+08:00',kinds={'health'})
        self.assertIn('已恢復：Hermes 相容性',transport.texts[0])

    def test_restart_notice_keeps_other_alerts_the_owner_already_got(self):
        # Review 12/17: the notice's empty signature wiped the record of a TronClass alert still unfixed.
        workflow=AcademicWorkflow(fixture_root());config={'daily_hour':8}
        prepare_health(workflow,config,now='2026-12-15T16:00:00+08:00',gateways=['old'],restart=lambda c:None,compat=[])
        workflow.set_meta('health_alerted',['gateway','tronclass'])
        with patch('publisher.hermes_compat',return_value=([],{'problems':[],'checked':60})):
            prepare_health(workflow,dict(config,hermes_root=str(fixture_root())),now='2026-12-15T16:05:00+08:00',gateways=[],restart=lambda c:None)
        notice=next(x['payload'] for x in workflow.publications() if '已自動重啟' in x['payload'].get('message',''))
        self.assertEqual(notice['signature'],['tronclass'])

    def test_doctor_reports_a_check_that_crashed(self):
        # Review 12/17: before the scheduler gives up, a crashed check looked like a pass in doctor.
        import academic
        crashed=([],{'tries':1,'error':'RuntimeError: boom','payload':'P'})
        with patch('publisher.hermes_compat',return_value=crashed):
            result=academic.doctor({'hermes_root':str(fixture_root())},AcademicWorkflow(fixture_root()))
        check=next(c for c in result['checks'] if c['name']=='hermes_compat')
        self.assertFalse(check['ok']);self.assertIn('RuntimeError: boom',check['fix'])
        with patch('publisher.hermes_compat',return_value=([],{'problems':[],'checked':60})):
            result=academic.doctor({'hermes_root':str(fixture_root())},AcademicWorkflow(fixture_root()))
        self.assertTrue(next(c for c in result['checks'] if c['name']=='hermes_compat')['ok'])

    def test_alert_fits_a_phone(self):
        broken=[{'what':'agent.x.y'+str(i),'where':'native.py:'+str(i),'detail':'找不到'} for i in range(8)]
        lines=compat.describe(broken)
        self.assertEqual(len(lines),6);self.assertIn('另外還有 3 項',lines[-1])
        self.assertFalse(any('|' in x for x in lines))
        # One moved name used in two places is one line naming both files.
        moved=[{'what':'tools.a.scope','where':'native.py:111, native.py:112','detail':'找不到（X）'},
               {'what':'tools.a.scope','where':'commander_gate.py:69','detail':'找不到（X）'}]
        self.assertEqual(compat.describe(moved),['• scope 不見了（native.py、commander_gate.py）'])


def installed_payload():
    try:payloads=native.installed_payloads()
    except Exception:return None
    return payloads[0] if payloads and (Path(payloads[0])/'hermes-agent').is_dir() else None


class InstalledHermesTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt' and installed_payload(),'Hermes desktop app not installed here')
    def test_installed_hermes_has_everything_the_plugin_uses(self):
        result=compat.check_in_subprocess(installed_payload(),os.environ.get('HERMES_HOME') or str(Path.home()/'AppData/Local/hermes'))
        self.assertGreater(result['checked'],40)
        self.assertEqual(result['problems'],[],compat.describe(result['problems']))


if __name__=='__main__':unittest.main()
