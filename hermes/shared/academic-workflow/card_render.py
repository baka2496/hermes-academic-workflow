"""Render one academic summary card as phone text (the default) or as a dark-mode retina PNG.

Two roles in one module:
1. Library (imported by publisher.py / brief.py under runtime_python):
   - build_card_text(spec) -> the message text; whole lines in "**…**" are bold
   - build_card_html(spec) -> self-contained HTML string (no external assets, JS disabled)
   - render_card_png(config, spec, out_path, *, run=None) -> Path | None
2. Worker CLI (invoked via tronclass_repo/.venv/Scripts/python.exe which has Playwright):
   Reads a JSON card spec from stdin, renders #card at 2x scale, prints one JSON line.
"""
from html import escape
from pathlib import Path
import asyncio
import json
import logging
import subprocess
import sys

SYSTEM_BROWSERS = [
    Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
    Path(r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'),
    Path(r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'),
    Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'),
]

SECTION_META = {
    'overdue': ('#f87171', 'rgba(239, 68, 68, 0.16)', 'rgba(248, 113, 113, 0.35)'),
    'urgent': ('#fb923c', 'rgba(249, 115, 22, 0.16)', 'rgba(251, 146, 60, 0.35)'),
    'upcoming': ('#38bdf8', 'rgba(56, 189, 248, 0.14)', 'rgba(56, 189, 248, 0.30)'),
    'later': ('#94a3b8', 'rgba(148, 163, 184, 0.14)', 'rgba(148, 163, 184, 0.28)'),
}


SECTION_ICON = {'overdue': '⛔', 'urgent': '⏰', 'upcoming': '📅', 'later': '🗓️'}


def _bold(text):
    """A whole line in "**…**": publisher.styled makes it bold in pushed messages, Hermes does so in replies."""
    return '**' + text.replace('*', '') + '**'


def _item_text(item):
    name = '｜'.join(x for x in (str(item.get('course') or '').strip(), str(item.get('title') or '').strip()) if x)
    due_text = str(item.get('due_text') or '').strip()
    marks = []
    if item.get('conflict'):
        marks.append(str(item.get('conflict_label') or '日期矛盾'))
    elif item.get('tentative'):
        marks.append(str(item.get('tentative_label') or '待核對'))
    marks.append(str(item.get('countdown') or '').strip())
    # "日期未確認・待核對・待確認" says one thing three times.
    if '未確認' in (due_text or name):
        marks = []
    when = '・'.join(x for x in [due_text] + [m for m in marks if m not in due_text] if x)
    place = str(item.get('place') or '').strip()
    return [_bold(name)] + ([when] if when else []) + (['📍 ' + place] if place else [])


def build_card_text(spec):
    """The same card as phone text, 12/25: a bold name, then when, then where, and a blank line between items.

    The first item stays near the top so that the notification preview already shows it. "接下來" with nothing
    above it says nothing, so it is left out (12/25 the owner: "沒有必要")."""
    title = str(spec.get('title', '今日學業') or '')
    head = ([_bold(title)] if title else []) + ([str(spec['lead'])] if spec.get('lead') else [])
    sections = [sec for sec in spec.get('sections') or [] if sec.get('items')]
    plain = bool(sections) and sections[0].get('kind') == 'upcoming' and not sections[0].get('icon')
    blocks = []
    for sec in sections:
        icon = str(sec.get('icon') or SECTION_ICON.get(sec.get('kind'), '📅'))
        for n, item in enumerate(sec['items']):
            blocks.append(([icon + ' ' + str(sec.get('label') or '')] if n == 0 and not (plain and sec is sections[0]) else []) + _item_text(item))
    if blocks and title and not plain:
        blocks[0] = head + blocks[0]
    elif blocks:
        blocks.insert(0, head)
    else:
        blocks = [head + ([str(spec['empty_text'])] if spec.get('empty_text') else [])]
    tail = [str(n) for n in (spec.get('notes') or []) + [spec.get('footer_hint')] if n]
    return '\n\n'.join('\n'.join(block) for block in blocks + [tail] if block)


def _badge_style(kind):
    color, bg, border = SECTION_META.get(kind, SECTION_META['upcoming'])
    return f'color:{color};background:{bg};border-color:{border};'


def build_card_html(spec):
    """Build a dark-mode, phone-width (440px) HTML card from a structured spec dict."""
    title = str(spec.get('title') or '今日學業')
    subtitle = str(spec.get('subtitle') or '')
    badge = str(spec.get('date_label') or '')
    tone = str(spec.get('tone') or 'default')
    sections = spec.get('sections') or []
    empty_text = str(spec.get('empty_text') or '目前沒有有日期的待辦')
    notes = [str(n) for n in (spec.get('notes') or []) if n]
    footer_hint = str(spec.get('footer_hint') or '')

    accent_bar = {
        'urgent': 'linear-gradient(90deg, #f97316 0%, #ef4444 100%)',
        'overdue': 'linear-gradient(90deg, #ef4444 0%, #f97316 100%)',
        'materials': 'linear-gradient(90deg, #34d399 0%, #38bdf8 100%)',
    }.get(tone, 'linear-gradient(90deg, #38bdf8 0%, #818cf8 100%)')

    section_blocks = []
    for sec in sections:
        items = sec.get('items') or []
        if not items:
            continue
        sec_kind = str(sec.get('kind') or 'upcoming')
        sec_color = SECTION_META.get(sec_kind, SECTION_META['upcoming'])[0]
        sec_title = escape(str(sec.get('label') or ''))
        rows = []
        for item in items:
            course = str(item.get('course') or '').strip()
            item_title = str(item.get('title') or '').strip()
            due_text = str(item.get('due_text') or '').strip()
            countdown = str(item.get('countdown') or '').strip()
            tentative = bool(item.get('tentative'))
            item_kind = str(item.get('kind') or sec_kind)
            border_color = '#f87171' if item.get('conflict') else '#fbbf24' if tentative else SECTION_META.get(item_kind, SECTION_META['upcoming'])[0]

            pills = []
            if item.get('conflict'):
                conflict_label = str(item.get('conflict_label') or '日期矛盾')
                pills.append(f'<span class="pill pill-danger">{escape(conflict_label)}</span>')
            elif tentative:
                pills.append(f'<span class="pill pill-warn">{escape(str(item.get("tentative_label") or "待核對"))}</span>')
            if countdown:
                pills.append(f'<span class="pill" style="{_badge_style(item_kind)}">{escape(countdown)}</span>')
            pills_html = ''.join(pills)

            course_html = f'<span class="course">{escape(course)}</span>' if course else '<span class="course course-muted">學業</span>'
            due_html = f'<div class="due">{escape(due_text)}</div>' if due_text else ''
            place = str(item.get('place') or '').strip()
            if place:
                due_html += f'<div class="place">📍 {escape(place)}</div>'
            rows.append(
                f'<div class="item" style="border-left-color:{border_color};">'
                f'<div class="item-top">{course_html}<div class="pills">{pills_html}</div></div>'
                f'<div class="item-title">{escape(item_title)}</div>'
                f'{due_html}'
                f'</div>'
            )
        section_blocks.append(
            f'<div class="section">'
            f'<div class="sec-head"><span class="dot" style="background:{sec_color};"></span>'
            f'<span class="sec-label">{sec_title}</span>'
            f'<span class="sec-count">{len(items)}</span></div>'
            f'<div class="items">{"".join(rows)}</div>'
            f'</div>'
        )

    body_html = ''.join(section_blocks) if section_blocks else f'<div class="empty">{escape(empty_text)}</div>'

    notes_html = ''
    if notes:
        note_rows = ''.join(f'<div class="note">{escape(n)}</div>' for n in notes)
        notes_html = f'<div class="notes">{note_rows}</div>'

    footer_html = f'<div class="footer">{escape(footer_hint)}</div>' if footer_hint else ''
    subtitle_html = f'<div class="subtitle">{escape(subtitle)}</div>' if subtitle else ''
    badge_html = f'<div class="date-pill">{escape(badge)}</div>' if badge else ''

    return f"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 12px;
    background: #0b111b;
    font-family: "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", "Segoe UI", sans-serif;
    color: #f1f5f9;
    -webkit-font-smoothing: antialiased;
  }}
  #card {{
    width: 390px;
    background: #151e2c;
    border: 1px solid #263347;
    border-radius: 16px;
    overflow: hidden;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
  }}
  .accent {{
    height: 4px;
    background: {accent_bar};
  }}
  .inner {{
    padding: 18px 18px 16px 18px;
  }}
  .header {{
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 10px;
    padding-bottom: 13px;
    border-bottom: 1px solid #243044;
    margin-bottom: 14px;
  }}
  .title {{
    margin: 0;
    font-size: 20px;
    font-weight: 700;
    line-height: 1.25;
    color: #f8fafc;
    letter-spacing: 0.2px;
  }}
  .subtitle {{
    margin-top: 4px;
    font-size: 12.5px;
    color: #94a3b8;
  }}
  .date-pill {{
    flex-shrink: 0;
    font-size: 12px;
    font-weight: 600;
    color: #cbd5e1;
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 999px;
    padding: 4px 10px;
    white-space: nowrap;
  }}
  .section {{
    margin-bottom: 14px;
  }}
  .section:last-of-type {{
    margin-bottom: 0;
  }}
  .sec-head {{
    display: flex;
    align-items: center;
    gap: 7px;
    margin-bottom: 8px;
  }}
  .dot {{
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
  }}
  .sec-label {{
    font-size: 13px;
    font-weight: 700;
    color: #cbd5e1;
    letter-spacing: 0.3px;
  }}
  .sec-count {{
    font-size: 11.5px;
    font-weight: 700;
    color: #94a3b8;
    background: #1e293b;
    border-radius: 999px;
    padding: 1px 7px;
  }}
  .items {{
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .item {{
    background: #1c2738;
    border: 1px solid #283549;
    border-left: 3.5px solid #38bdf8;
    border-radius: 10px;
    padding: 10px 12px;
  }}
  .item-top {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 4px;
  }}
  .course {{
    font-size: 12px;
    font-weight: 700;
    color: #93c5fd;
    letter-spacing: 0.2px;
  }}
  .course-muted {{
    color: #94a3b8;
  }}
  .pills {{
    display: flex;
    align-items: center;
    gap: 5px;
    flex-shrink: 0;
  }}
  .pill {{
    font-size: 12.5px;
    font-weight: 700;
    border: 1px solid transparent;
    border-radius: 999px;
    padding: 2px 8px;
    white-space: nowrap;
  }}
  .pill-warn {{
    color: #fbbf24;
    background: rgba(251, 191, 36, 0.14);
    border-color: rgba(251, 191, 36, 0.35);
  }}
  .pill-danger {{
    color: #f87171;
    background: rgba(239, 68, 68, 0.16);
    border-color: rgba(248, 113, 113, 0.40);
  }}
  .item-title {{
    font-size: 16px;
    font-weight: 700;
    line-height: 1.4;
    color: #f8fafc;
    word-break: break-word;
  }}
  .due {{
    margin-top: 4px;
    font-size: 13.5px;
    color: #94a3b8;
  }}
  .place {{
    margin-top: 5px;
    font-size: 15px;
    font-weight: 700;
    color: #e2e8f0;
    word-break: break-word;
  }}
  .empty {{
    text-align: center;
    padding: 20px 12px;
    font-size: 14px;
    color: #94a3b8;
    background: #1c2738;
    border: 1px dashed #334155;
    border-radius: 10px;
  }}
  .notes {{
    margin-top: 13px;
    padding-top: 11px;
    border-top: 1px dashed #2a3950;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }}
  .note {{
    font-size: 13px;
    line-height: 1.45;
    color: #94a3b8;
  }}
  .footer {{
    margin-top: 12px;
    padding: 9px 11px;
    background: #111926;
    border: 1px solid #222f42;
    border-radius: 8px;
    font-size: 13px;
    color: #94a3b8;
    text-align: center;
  }}
</style>
</head>
<body>
  <div id="card">
    <div class="accent"></div>
    <div class="inner">
      <div class="header">
        <div>
          <h1 class="title">{escape(title)}</h1>
          {subtitle_html}
        </div>
        {badge_html}
      </div>
      {body_html}
      {notes_html}
      {footer_html}
    </div>
  </div>
</body>
</html>"""


async def _launch_chromium(p):
    launch_errors = []
    candidates = [None] + [str(path) for path in SYSTEM_BROWSERS if path.exists()]
    for exe in candidates:
        try:
            kwargs = {'headless': True}
            if exe:
                kwargs['executable_path'] = exe
            return await p.chromium.launch(**kwargs)
        except Exception as exc:
            launch_errors.append(str(exc)[:120])
    raise RuntimeError('no_chromium_browser: ' + ' | '.join(launch_errors))


async def _render_html_to_png(doc_html, out_path):
    from playwright.async_api import async_playwright
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await _launch_chromium(p)
        try:
            page = await browser.new_page(viewport={'width': 480, 'height': 900}, device_scale_factor=2, java_script_enabled=False)
            await page.route('**/*', lambda route: route.abort())
            await page.set_content(doc_html, wait_until='load')
            await page.locator('#card').screenshot(path=str(out))
        finally:
            await browser.close()
    return out


def render_card_png(config, spec, out_path, *, run=None, timeout=20):
    """Render spec to PNG via the Playwright venv in tronclass_repo. Returns Path or None on failure."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    repo_raw = str((config or {}).get('tronclass_repo') or '').strip()
    if run is None and (not repo_raw or 'path/to' in repo_raw):
        return None
    python = Path(repo_raw) / '.venv/Scripts/python.exe' if repo_raw else Path(sys.executable)
    if run is None and not python.is_file():
        return None
    script = Path(__file__).resolve()
    payload = json.dumps(spec, ensure_ascii=False).encode('utf-8')
    if run is None:
        from brief import cli_env
        cmd = [str(python), '-X', 'utf8', str(script), str(out)]
        runner = lambda argv, data: subprocess.run(
            argv, input=data, capture_output=True, timeout=timeout, cwd=str(Path(repo_raw)),
            env=cli_env(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    else:
        cmd = [str(python), '-X', 'utf8', str(script), str(out)]
        runner = run
    try:
        done = runner(cmd, payload)
        stdout = done.stdout.decode('utf-8', 'replace') if isinstance(done.stdout, bytes) else str(done.stdout or '')
        lines = [ln for ln in stdout.strip().splitlines() if ln.strip()]
        result = json.loads(lines[-1]) if lines else {'ok': False}
        if result.get('ok') and out.is_file() and out.stat().st_size > 0:
            return out
    except Exception as exc:
        logging.getLogger(__name__).warning('card_render failed: %s', exc)
    return None


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    if len(sys.argv) < 2:
        print(json.dumps({'ok': False, 'error': 'missing_out_path'}, ensure_ascii=False))
        raise SystemExit(1)
    try:
        raw = sys.stdin.buffer.read().decode('utf-8')
        spec_obj = json.loads(raw)
        html_doc = build_card_html(spec_obj)
        saved = asyncio.run(_render_html_to_png(html_doc, sys.argv[1]))
        print(json.dumps({'ok': True, 'path': str(saved)}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': type(exc).__name__, 'message': str(exc)[:240]}, ensure_ascii=False))
        raise SystemExit(1)
