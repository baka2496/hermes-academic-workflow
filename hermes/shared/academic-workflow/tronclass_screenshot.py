"""Render a TronClass homework, announcement, or forum post into a clean PNG screenshot.

Runs with the FJU-TronClass-MCP virtualenv (holds the authenticated HTTP client and Playwright):

    <tronclass venv python> -X utf8 tronclass_screenshot.py <repo> <kind> <course_id> <item_id> <out_png> [--course ...] [--title ...] [--due ...]

Prints one JSON line. Fetches the exact HTML from TronClass, inlines authenticated TronClass images,
sanitizes active scripts/tags, blocks external requests, and captures a retina PNG of the card.
"""
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from pathlib import Path
from urllib.parse import urljoin, urlparse
import argparse
import asyncio
import base64
import json
import mimetypes
import re
import sys

TAIPEI = timezone(timedelta(hours=8))
WEEKDAY = '一二三四五六日'
STRIP_TAGS = re.compile(r'<\s*(script|iframe|object|embed|meta|link|base)\b[^>]*>.*?<\s*/\s*\1\s*>|<\s*(script|iframe|object|embed|meta|link|base)\b[^>]*\/?>', re.I | re.S)
EVENT_ATTR = re.compile(r'[\s/]+on[a-z]+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', re.I)
JS_URL = re.compile(r'(href|src)\s*=\s*(["\'])\s*javascript:[^"\']*\2', re.I)
IMG_SRC = re.compile(r'(<img\b[^>]*?\bsrc\s*=\s*)(["\'])([^"\']+)\2', re.I)

SYSTEM_BROWSERS = [
    Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
    Path(r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'),
    Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'),
    Path(r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'),
]


def sanitize_html(raw_html):
    cleaned = STRIP_TAGS.sub('', raw_html or '')
    cleaned = EVENT_ATTR.sub('', cleaned)
    cleaned = JS_URL.sub(r'\1="#"', cleaned)
    return cleaned.strip()


def build_document(course, title, kind_label, meta_line, body_html, attachments):
    chips = ''.join(
        f'<span class="chip">📎 {escape(str(name))}</span>'
        for name in attachments if name
    )
    attach_block = f'<div class="attachments">{chips}</div>' if chips else ''
    body = body_html if body_html else '<p class="empty">（此項目在 TronClass 沒有文字說明）</p>'
    meta = f'<div class="meta">{escape(meta_line)}</div>' if meta_line else ''
    return f"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 16px;
    background: #f3f5f8;
    font-family: "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    color: #1f2937;
    -webkit-font-smoothing: antialiased;
  }}
  #card {{
    width: 560px;
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 20px 22px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
  }}
  .header {{
    border-bottom: 1px solid #e5e7eb;
    padding-bottom: 12px;
    margin-bottom: 14px;
  }}
  .badge {{
    display: inline-block;
    font-size: 12px;
    font-weight: 600;
    color: #1d4ed8;
    background: #eff6ff;
    border: 1px solid #bfdbfe;
    border-radius: 999px;
    padding: 2px 10px;
    margin-bottom: 8px;
  }}
  .title {{
    margin: 0;
    font-size: 19px;
    font-weight: 700;
    line-height: 1.35;
    color: #111827;
    word-break: break-word;
  }}
  .meta {{
    margin-top: 6px;
    font-size: 13px;
    color: #4b5563;
  }}
  .body {{
    font-size: 15px;
    line-height: 1.65;
    color: #1f2937;
    word-break: break-word;
  }}
  .body p {{ margin: 0 0 10px 0; }}
  .body p:last-child {{ margin-bottom: 0; }}
  .body pre, .body code {{
    font-family: Consolas, "Courier New", monospace;
    background: #f8fafc;
    border-radius: 4px;
  }}
  .body pre {{
    padding: 10px 12px;
    overflow-x: auto;
    white-space: pre-wrap;
    border: 1px solid #e2e8f0;
  }}
  .body img {{
    max-width: 100%;
    height: auto;
    border-radius: 6px;
    margin: 8px 0;
    display: block;
  }}
  .body table {{
    border-collapse: collapse;
    width: 100%;
    margin: 10px 0;
    font-size: 14px;
  }}
  .body th, .body td {{
    border: 1px solid #cbd5e1;
    padding: 6px 8px;
    text-align: left;
  }}
  .body th {{ background: #f8fafc; }}
  .empty {{ color: #6b7280; font-style: italic; }}
  .attachments {{
    margin-top: 14px;
    padding-top: 12px;
    border-top: 1px dashed #e5e7eb;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }}
  .chip {{
    font-size: 12.5px;
    color: #334155;
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 3px 8px;
  }}
</style>
</head>
<body>
  <div id="card">
    <div class="header">
      <div class="badge">{escape(course)} · {escape(kind_label)}</div>
      <h1 class="title">{escape(title)}</h1>
      {meta}
    </div>
    <div class="body">{body}</div>
    {attach_block}
  </div>
</body>
</html>"""


def format_taipei_due(raw):
    if not raw:
        return '未確認'
    try:
        dt = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TAIPEI)
        dt = dt.astimezone(TAIPEI)
        if dt.strftime('%H:%M') == '00:00':
            end = dt - timedelta(minutes=1)
            return f"{end.strftime('%m/%d')}（{WEEKDAY[end.weekday()]}）24:00"
        return f"{dt.strftime('%m/%d')}（{WEEKDAY[dt.weekday()]}）{dt.strftime('%H:%M')}"
    except Exception:
        return '未確認'


def extract_author(detail):
    who = detail.get('created_by') if isinstance(detail, dict) else None
    if isinstance(who, dict):
        name = str(who.get('name') or who.get('username') or '').strip()
        if name:
            return name
    elif isinstance(who, str) and who.strip():
        return who.strip()
    return '未確認'


async def inline_tronclass_images(html_body, http, base_url):
    base_host = urlparse(base_url).netloc.lower()
    matches = list(IMG_SRC.finditer(html_body))
    if not matches:
        return html_body, 0
    replacements = {}
    failed = 0
    for idx, m in enumerate(matches):
        raw_attr = m.group(3)
        raw_src = unescape(raw_attr).strip()
        if raw_src.startswith('data:'):
            continue
        if raw_attr in replacements:
            continue
        if idx >= 10:
            failed += 1
            continue
        full = urljoin(base_url + '/', raw_src)
        parsed = urlparse(full)
        if parsed.scheme not in {'http', 'https'} or parsed.netloc.lower() != base_host:
            failed += 1
            continue
        try:
            client = getattr(http, '_client', None)
            if client is None:
                failed += 1
                continue
            resp = await asyncio.wait_for(client.get(full), timeout=10)
            if resp.status_code == 200 and 0 < len(resp.content) <= 5 * 1024 * 1024:
                ctype = (resp.headers.get('content-type') or '').split(';')[0].strip()
                if not ctype.startswith('image/'):
                    ctype = mimetypes.guess_type(parsed.path)[0] or 'image/png'
                b64 = base64.b64encode(resp.content).decode('ascii')
                replacements[raw_attr] = f'data:{ctype};base64,{b64}'
            else:
                failed += 1
        except Exception:
            failed += 1
    if not replacements:
        return html_body, failed
    updated = IMG_SRC.sub(lambda m: f"{m.group(1)}{m.group(2)}{replacements.get(m.group(3), m.group(3))}{m.group(2)}", html_body)
    return updated, failed


async def fetch_item_html(client, base_url, kind, course_id, item_id, fallback_title):
    if kind == 'homework':
        detail = await asyncio.wait_for(client.get_activity(int(item_id)), timeout=15)
        data = detail.get('data') if isinstance(detail.get('data'), dict) else {}
        raw_html = data.get('description') or detail.get('description') or ''
        title = detail.get('title') or fallback_title or '作業'
        due_raw = detail.get('end_time') or data.get('end_time') or detail.get('deadline') or ''
        meta_line = f'截止：{format_taipei_due(due_raw)}'
        uploads = [u.get('name') for u in (detail.get('uploads') or []) if isinstance(u, dict) and u.get('name')]
        return title, raw_html, uploads, '作業', meta_line
    if kind == 'forum':
        detail = await asyncio.wait_for(client._http.get_json(f'/api/topics/{item_id}'), timeout=15)
        if not isinstance(detail, dict):
            raise ValueError('forum_topic_not_found')
        raw_html = detail.get('content') or ''
        title = detail.get('title') or fallback_title or '討論區貼文'
        meta_line = f'發文者：{extract_author(detail)}'
        uploads = [u.get('name') for u in (detail.get('uploads') or []) if isinstance(u, dict) and u.get('name')]
        return title, raw_html, uploads, '討論區', meta_line
    if kind == 'announcement':
        match = None
        for page in range(1, 11):
            resp = await asyncio.wait_for(
                client._http.get_json('/api/course-bulletins', params={'course_id': str(course_id), 'page': page, 'page_size': 50}),
                timeout=15,
            )
            bulletins = resp.get('bulletins') if isinstance(resp, dict) else []
            match = next((b for b in (bulletins or []) if isinstance(b, dict) and str(b.get('id')) == str(item_id)), None)
            if match:
                break
            pages = resp.get('pages') if isinstance(resp, dict) and isinstance(resp.get('pages'), int) else 1
            if not bulletins or page >= pages:
                break
        if not match:
            raise ValueError('announcement_not_found')
        raw_html = match.get('content') or ''
        title = match.get('title') or fallback_title or '公告'
        uploads = [u.get('name') for u in (match.get('uploads') or []) if isinstance(u, dict) and u.get('name')]
        return title, raw_html, uploads, '公告', ''
    raise ValueError(f'unsupported_kind:{kind}')


PAGE_ROUTES = {
    'score': '/course/{cid}/score',
    'content': '/course/{cid}/content',
    'exam': '/course/{cid}/exam',
    'homework': '/course/{cid}/homework',
    'forum': '/course/{cid}/forum',
    'rollcall': '/course/{cid}/rollcall',
    'bulletin': '/course/{cid}/content#/bulletin',
}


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


async def render_png(doc_html, out_path):
    from playwright.async_api import async_playwright
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await _launch_chromium(p)
        try:
            page = await browser.new_page(viewport={'width': 600, 'height': 900}, device_scale_factor=2, java_script_enabled=False)
            await page.route('**/*', lambda route: route.abort())
            await page.set_content(doc_html, wait_until='load')
            await page.locator('#card').screenshot(path=str(out))
        finally:
            await browser.close()
    return out


async def render_live_page(url, base_url, cookies, out_path):
    from playwright.async_api import async_playwright
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    base_host = urlparse(base_url).netloc.lower()
    allowed_suffixes = (base_host, '.fju.edu.tw', '.tronclass.com.tw')
    async with async_playwright() as p:
        browser = await _launch_chromium(p)
        try:
            context = await browser.new_context(viewport={'width': 1100, 'height': 900}, device_scale_factor=2)
            pw_cookies = []
            for c in cookies:
                domain = getattr(c, 'domain', '') or base_host
                pw_cookies.append({
                    'name': c.name,
                    'value': c.value,
                    'domain': domain,
                    'path': getattr(c, 'path', '') or '/',
                })
            if pw_cookies:
                await context.add_cookies(pw_cookies)
            page = await context.new_page()
            async def _filter(route):
                host = urlparse(route.request.url).netloc.lower()
                if not host or host == base_host or any(host.endswith(s) for s in allowed_suffixes):
                    await route.continue_()
                else:
                    await route.abort()
            await page.route('**/*', _filter)
            await page.goto(url, wait_until='networkidle', timeout=25000)
            await page.wait_for_timeout(1200)
            has_pw_input = await page.locator('input[type="password"]').count() > 0
            if 'login' in page.url.lower() or 'sso' in page.url.lower() or has_pw_input:
                raise RuntimeError('tronclass_session_expired')
            scroll_h = await page.evaluate('() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight, 900)')
            clip_h = min(int(scroll_h), 2600)
            await page.screenshot(path=str(out), full_page=True, clip={'x': 0, 'y': 0, 'width': 1100, 'height': clip_h})
        finally:
            await browser.close()
    return out


async def main(args):
    sys.path.insert(0, str(Path(args.repo) / 'src'))
    from fju_tronclass.cli._helpers import build_client
    from fju_tronclass.config import get_settings
    base_url = get_settings().tronclass_base_url.rstrip('/')
    if args.kind == 'page':
        route_tpl = PAGE_ROUTES.get(args.item_id)
        if not route_tpl:
            raise ValueError(f'unsupported_page:{args.item_id}')
        url = base_url + route_tpl.format(cid=args.course_id)
        async with build_client() as client:
            cookies = list(client._http._client.cookies.jar)
        out = await render_live_page(url, base_url, cookies, args.out_png)
        return dict(ok=True, path=str(out), title=args.title or args.item_id, course=args.course, kind='page', url=url, failed_images=0, attachments=[])
    failed_images = 0
    async with build_client() as client:
        title, raw_html, uploads, kind_label, meta_line = await fetch_item_html(
            client, base_url, args.kind, args.course_id, args.item_id, args.title
        )
        cleaned = sanitize_html(raw_html)
        if cleaned:
            cleaned, failed_images = await inline_tronclass_images(cleaned, client._http, base_url)
    doc = build_document(args.course or '課程', title, kind_label, meta_line, cleaned, uploads)
    out = await render_png(doc, args.out_png)
    return dict(
        ok=True,
        path=str(out),
        title=title,
        course=args.course,
        kind=args.kind,
        has_html=bool(cleaned),
        failed_images=failed_images,
        attachments=uploads,
    )


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('repo')
    parser.add_argument('kind', choices=['homework', 'announcement', 'forum', 'page'])
    parser.add_argument('course_id')
    parser.add_argument('item_id')
    parser.add_argument('out_png')
    parser.add_argument('--course', default='')
    parser.add_argument('--title', default='')
    parser.add_argument('--due', default='')
    try:
        print(json.dumps(asyncio.run(main(parser.parse_args())), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps(dict(ok=False, error=type(exc).__name__, message=str(exc)[:300]), ensure_ascii=False))
