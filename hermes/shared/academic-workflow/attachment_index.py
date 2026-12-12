"""Local attachment text index (PDF / DOCX / PPTX / text / image OCR) with permanent SQLite cache.

Every TronClass attachment is keyed by its stable `file_id`, indexed at most once when succeeded,
and searchable across the entire semester without guessing "latest 3" or "first 2" announcements.
"""
from datetime import datetime, timedelta
from pathlib import Path
import logging
import re
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile

from workflow import iso

TEXT_EXT = {'.txt', '.md', '.csv', '.json', '.py', '.c', '.cpp', '.h', '.java', '.sql'}
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.heic'}
DOC_EXT = {'.pdf', '.docx', '.pptx'} | TEXT_EXT
FULL_IMAGE_PROMPT = '請完整抄出這張課程圖片中所有看得到的文字、評分比例、期中期末規則、書名、日期與注意事項。'

# Domain synonym clusters (2+ char terms only — no single-char tokens like "%" or "館" that cause false hits).
SYNONYM_GROUPS = [
    ('成績', '評分', '比例', '配分', '百分比', '分數', '計分'),
    ('考試', '筆試', '期中', '期末', '測驗', 'open book', '開書'),
    ('教室', '地點', '在哪', '上課地點', '大樓', '球場', '體育館'),
    ('教科書', '參考書', '課本', '用書', '買書', '團購'),
    ('報告', '作業', '字數', '封面', '裝訂', '遲交', '扣分'),
    ('點名', '出缺勤', '請假', '遲到', '序號', '座位'),
]

STOP_RE = re.compile(r'請問|一下|有沒有|是不是|在哪裡|什麼時候|怎麼|如何|哪些|這門課|這堂課|的|嗎|呢|啊|吧|課')


def classify_ext(filename):
    ext = Path(str(filename or '')).suffix.lower()
    if ext == '.pdf':
        return 'pdf'
    if ext == '.docx':
        return 'docx'
    if ext == '.pptx':
        return 'pptx'
    if ext in TEXT_EXT:
        return 'text'
    if ext in IMAGE_EXT:
        return 'image'
    return 'unsupported'


def _extract_pdf_via_subprocess(path, config=None):
    """Fallback when the current venv lacks pymupdf: use mail_python (e.g. system Python 3.13 with pymupdf)."""
    candidates = []
    if config and config.get('mail_python'):
        candidates.append(str(config['mail_python']))
    from brief import cli_env
    helper = (
        'import json,sys;'
        'import pymupdf as fitz;'
        'doc=fitz.open(sys.argv[1]);'
        'pages=[[f"第 {i} 頁",(p.get_text("text",sort=True) or "")] for i,p in enumerate(doc,1)];'
        'print(json.dumps(pages,ensure_ascii=False))'
    )
    for py in candidates:
        if not py or 'path/to' in py or not Path(py).is_file():
            continue
        try:
            done = subprocess.run(
                [py, '-X', 'utf8', '-c', helper, str(path)],
                capture_output=True, timeout=45, env=cli_env(),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            if done.returncode == 0 and done.stdout.strip():
                import json
                return json.loads(done.stdout.decode('utf-8', 'replace').strip().splitlines()[-1])
        except Exception:
            continue
    return None


def extract_document_text(path, *, config=None):
    """Return (text, status, note) for local document files (PDF, DOCX, PPTX, plain text)."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == '.pdf':
        try:
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
            parts = []
            with fitz.open(str(p)) as doc:
                for i, page in enumerate(doc, 1):
                    txt = (page.get_text('text', sort=True) or '').strip()
                    if txt:
                        parts.append(f'[第 {i} 頁]\n{txt}')
            joined = '\n\n'.join(parts).strip()
            if not joined:
                return '', 'empty', '此 PDF 為掃描圖檔，無法直接擷取文字'
            return joined[:80000], 'ok', ''
        except ModuleNotFoundError:
            pages = _extract_pdf_via_subprocess(p, config=config)
            if pages is not None:
                parts = [f'[{lbl}]\n{txt.strip()}' for lbl, txt in pages if (txt or '').strip()]
                joined = '\n\n'.join(parts).strip()
                if not joined:
                    return '', 'empty', '此 PDF 為掃描圖檔，無法直接擷取文字'
                return joined[:80000], 'ok', ''
            return '', 'failed', '讀取 PDF 失敗（未安裝 pymupdf）'
        except Exception as exc:
            return '', 'failed', f'讀取 PDF 失敗（{type(exc).__name__}）'
    if ext == '.docx':
        try:
            with zipfile.ZipFile(p) as zf:
                xml_bytes = zf.read('word/document.xml')
            root = ET.fromstring(xml_bytes)
            ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            paras = [''.join(t.text or '' for t in para.iter(ns + 't')) for para in root.iter(ns + 'p')]
            body = '\n'.join(ln for ln in paras if ln.strip()).strip()
            if not body:
                return '', 'empty', '此 DOCX 沒有可擷取文字'
            return body[:80000], 'ok', ''
        except Exception as exc:
            return '', 'failed', f'讀取 DOCX 失敗（{type(exc).__name__}）'
    if ext == '.pptx':
        try:
            slides = []
            with zipfile.ZipFile(p) as zf:
                names = sorted(
                    (n for n in zf.namelist() if re.match(r'^ppt/slides/slide\d+\.xml$', n)),
                    key=lambda n: int(re.search(r'(\d+)', n).group(1)),
                )
                for idx, name in enumerate(names, 1):
                    root = ET.fromstring(zf.read(name))
                    texts = [el.text.strip() for el in root.iter() if el.tag.endswith('}t') and el.text and el.text.strip()]
                    if texts:
                        slides.append(f'[投影片 {idx}]\n' + ' '.join(texts))
            body = '\n\n'.join(slides).strip()
            if not body:
                return '', 'empty', '此 PPTX 沒有可擷取文字'
            return body[:80000], 'ok', ''
        except Exception as exc:
            return '', 'failed', f'讀取 PPTX 失敗（{type(exc).__name__}）'
    if ext in TEXT_EXT:
        try:
            raw = p.read_bytes()[:200000].decode('utf-8', 'replace').strip()
            return (raw[:80000], 'ok', '') if raw else ('', 'empty', '檔案為空白')
        except Exception as exc:
            return '', 'failed', f'讀取文字檔失敗（{type(exc).__name__}）'
    return '', 'unsupported', f'不支援直接擷取 {ext or "此格式"} 內文'


def expand_search_terms(query):
    """Extract search tokens + academic synonyms from a natural-language Chinese/English query."""
    q = (query or '').strip()
    if not q:
        return [], []
    raw_tokens = [t.lower() for t in re.split(r'[\s、,，/／?？!！。]+', q) if t]
    cleaned = STOP_RE.sub(' ', q.lower())
    sub_tokens = [t for t in re.split(r'[\s、,，/／?？!！。]+', cleaned) if len(t) >= 2]
    primary = []
    for t in raw_tokens + sub_tokens:
        if t not in primary:
            primary.append(t)
    # Also add 2-char sliding windows for compact CJK phrases like "成績比例" -> "成績", "比例"
    for tok in list(sub_tokens):
        if len(tok) >= 4 and all(ord(c) >= 0x2E80 for c in tok):
            for i in range(0, len(tok) - 1, 2):
                piece = tok[i:i + 2]
                if len(piece) == 2 and piece not in primary:
                    primary.append(piece)
    expanded = list(primary)
    q_low = q.lower()
    for group in SYNONYM_GROUPS:
        if any(w in q_low for w in group):
            for w in group:
                if w not in expanded:
                    expanded.append(w)
    return primary, expanded


def search_snippet(text, terms, *, max_chars=260):
    """Return a clean excerpt around the place that matches the most query terms, or the leading text.
    12/12: "NEO 的密碼" showed the handout's first page because "NEO" occurs there first; the
    default password sat pages later next to both words, so pick the window covering most terms."""
    flat = re.sub(r'\s+', ' ', text or '').strip()
    if not flat:
        return ''
    low = flat.lower()
    wanted = [t.lower() for t in terms if t]
    best = None
    best_score = 0
    for t in wanted:
        pos = low.find(t)
        while pos != -1:
            start = max(0, pos - 60)
            window = low[start:start + max_chars]
            score = sum(1 for w in set(wanted) if w in window)
            if score > best_score or (score == best_score and best is not None and pos < best):
                best, best_score = pos, score
            pos = low.find(t, pos + 1)
    if best is None:
        return flat[:max_chars] + ('…' if len(flat) > max_chars else '')
    start = max(0, best - 60)
    end = min(len(flat), start + max_chars)
    prefix = '…' if start > 0 else ''
    suffix = '…' if end < len(flat) else ''
    return prefix + flat[start:end].strip() + suffix


def _download_file(config, workflow, item, file_meta, *, download_run=None):
    folder = Path(config.get('state_dir') or workflow.root) / 'attachments' / re.sub(r'[^0-9A-Za-z_-]', '_', str(item.get('id') or item.get('key') or 'misc'))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / Path(str(file_meta['name'])).name
    size = file_meta.get('size')
    if target.is_file() and target.stat().st_size > 0 and (not size or target.stat().st_size == size):
        return target, None
    repo_raw = str(config.get('tronclass_repo') or '').strip()
    if download_run is None and (not repo_raw or 'path/to' in repo_raw):
        return None, 'tronclass_repo_not_configured'
    cli = Path(repo_raw) / '.venv/Scripts/fjumcp.exe' if repo_raw else Path('fjumcp.exe')
    if download_run is None and not cli.is_file():
        return None, 'fjumcp_not_found'
    if download_run is None:
        from brief import cli_env
        runner = lambda argv: subprocess.run(
            argv, capture_output=True, timeout=90, cwd=str(cli.parent.parent.parent),
            env=cli_env(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    else:
        runner = download_run
    try:
        done = runner([str(cli), 'download', 'upload', str(file_meta['id']), '-d', str(folder)])
        if getattr(done, 'returncode', 0):
            err = (getattr(done, 'stderr', b'') or b'')[-200:].decode('utf-8', 'replace').strip()
            return None, err or f'download_exit_{getattr(done, "returncode", 1)}'
    except Exception as exc:
        return None, f'{type(exc).__name__}: {str(exc)[:140]}'
    if target.is_file() and target.stat().st_size > 0:
        return target, None
    return None, 'download_missing_output'


def index_single_attachment(config, workflow, item, file_meta, *, download_run=None, look_fn=None, now=None, force=False):
    """Ensure one attachment is indexed in SQLite. Reuses cached ok/empty/unsupported entries."""
    fid = str(file_meta['id'])
    existing = workflow.get_attachment_index(fid)
    if existing and not force and existing['status'] in {'ok', 'empty', 'unsupported'}:
        return existing

    clock = datetime.fromisoformat(iso(now))
    fname = str(file_meta.get('name') or '')
    kind = classify_ext(fname)
    course = str(item.get('course') or '')
    item_key = str(item.get('key') or '')

    if kind == 'unsupported':
        workflow.set_attachment_index(
            fid, item_key=item_key, course=course, filename=fname, kind=kind,
            status='unsupported', content='', error='unsupported_extension', indexed_at=clock,
        )
        return workflow.get_attachment_index(fid)

    path, dl_err = _download_file(config, workflow, item, file_meta, download_run=download_run)
    if not path:
        retry = (clock + timedelta(minutes=60)).isoformat()
        workflow.set_attachment_index(
            fid, item_key=item_key, course=course, filename=fname, kind=kind,
            status='failed', content='', error=dl_err or 'download_failed', indexed_at=clock, retry_at=retry,
        )
        return workflow.get_attachment_index(fid)

    if kind == 'image':
        import vision
        reader = look_fn or (lambda p, q: vision.look(p, q, roots=[Path(p).parent], timeout=90))
        looked = reader(str(path), FULL_IMAGE_PROMPT)
        if looked and not looked.get('error') and str(looked.get('text') or '').strip():
            txt = str(looked['text']).strip()[:80000]
            workflow.set_attachment_index(
                fid, item_key=item_key, course=course, filename=fname, kind=kind,
                status='ok', content=txt, error=None, local_path=str(path), indexed_at=clock,
            )
        else:
            retry = (clock + timedelta(minutes=60)).isoformat()
            err = str((looked or {}).get('message') or (looked or {}).get('error') or 'vision_failed')[:200]
            workflow.set_attachment_index(
                fid, item_key=item_key, course=course, filename=fname, kind=kind,
                status='failed', content='', error=err, local_path=str(path), indexed_at=clock, retry_at=retry,
            )
        return workflow.get_attachment_index(fid)

    text, status, note = extract_document_text(path, config=config)
    retry = (clock + timedelta(minutes=60)).isoformat() if status == 'failed' else None
    workflow.set_attachment_index(
        fid, item_key=item_key, course=course, filename=fname, kind=kind,
        status=status, content=text, error=note or None, local_path=str(path), indexed_at=clock, retry_at=retry,
    )
    return workflow.get_attachment_index(fid)


def index_pending_attachments(config, workflow, *, now=None, max_text=10, max_images=3, max_seconds=60, download_run=None, look_fn=None, clock_fn=None):
    """Background indexer called during scheduler ticks. Bounded by count AND wall-clock budget."""
    if config.get('index_attachments', True) is False:
        return dict(state='disabled', indexed_text=0, indexed_images=0, unsupported=0, failed=0, remaining=0, budget_reached=False)
    repo_raw = str(config.get('tronclass_repo') or '').strip()
    if download_run is None and (not repo_raw or 'path/to' in repo_raw):
        return dict(state='not_configured', indexed_text=0, indexed_images=0, unsupported=0, failed=0, remaining=0, budget_reached=False)

    from brief import files_of
    clock = datetime.fromisoformat(iso(now))
    existing = workflow.attachment_index_map()
    timer = clock_fn or time.monotonic
    started = timer()

    # Prioritize announcements (syllabus/rules), then homeworks, forums, materials.
    kind_rank = {'announcement': 0, 'homework': 1, 'forum': 2, 'material': 3}
    candidates = []
    seen = set()
    for item in workflow.inbox_items():
        if item.get('closed'):
            continue
        for f in files_of(item):
            fid = str(f['id'])
            if fid in seen:
                continue
            seen.add(fid)
            rec = existing.get(fid)
            if rec and rec['status'] in {'ok', 'empty', 'unsupported'}:
                continue
            if rec and rec.get('retry_at'):
                try:
                    if datetime.fromisoformat(rec['retry_at']) > clock:
                        continue
                except ValueError:
                    pass
            fkind = classify_ext(f.get('name'))
            candidates.append((kind_rank.get(item.get('kind'), 9), str(item.get('published_at') or ''), fkind, item, f))

    candidates.sort(key=lambda x: (x[0], x[1]))
    done_text = done_img = done_unsupported = failed = processed = 0
    budget_reached = False
    for _, _, fkind, item, f in candidates:
        if max_seconds is not None and (timer() - started) >= max_seconds:
            budget_reached = True
            break
        if fkind == 'image':
            if done_img >= max_images:
                continue
        elif fkind != 'unsupported':
            if done_text >= max_text:
                continue
        processed += 1
        try:
            rec = index_single_attachment(
                config, workflow, item, f, download_run=download_run, look_fn=look_fn, now=clock,
            )
            if rec and rec['status'] == 'failed':
                failed += 1
            elif fkind == 'image':
                done_img += 1
            elif fkind == 'unsupported':
                done_unsupported += 1
            else:
                done_text += 1
        except Exception as exc:
            logging.getLogger(__name__).warning('attachment index error (%s): %s', f.get('name'), exc)
            failed += 1
            try:
                workflow.set_attachment_index(
                    str(f['id']), item_key=str(item.get('key') or ''), course=str(item.get('course') or ''),
                    filename=str(f.get('name') or ''), kind=fkind, status='failed', content='',
                    error=f'{type(exc).__name__}: {str(exc)[:160]}', indexed_at=clock,
                    retry_at=(clock + timedelta(minutes=60)).isoformat(),
                )
            except Exception:
                pass

    remaining = max(0, len(candidates) - processed)
    return dict(
        state='ok', indexed_text=done_text, indexed_images=done_img,
        unsupported=done_unsupported, failed=failed, remaining=remaining, budget_reached=budget_reached,
    )
