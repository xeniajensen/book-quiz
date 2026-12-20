#!/usr/bin/env python3
# Rebuilds .rec_full.json for the Up Next recommender from audioboeger_tbr.xlsx.
# Deterministic (no network). Preserves page counts from the previous .rec_full.json
# (pages come from Hardcover and rarely change). Audio hours live separately in .ae.json.
import openpyxl, json, re, datetime, os

import re as _re2, collections as _col
def _spice(v):
    """Excel col G er tekst som '4/5 - Explicit open door' (Romance.io). Tag foerste tal 1-5."""
    if isinstance(v, (int, float)): return v
    m = _re2.match(r'\s*([1-5])\s*(?:/\s*5)?', str(v or ''))
    return int(m.group(1)) if m else None

_DROP_EXACT = {'a mix driven', 'n/a driven', 'barnes & noble', 'audiobook', 'audiobooks'}
def _bad_tag(t):
    if not t or t in _DROP_EXACT: return True
    if not t.isascii(): return True                       # kinesisk, emoji mv.
    if _re2.fullmatch(r'[\d\s\-]+', t): return True      # aarstal, timestamps, 1939-1945
    if ':' in t or ';' in t or t.startswith(('fiction /', 'literature &')): return True   # kategori-stier; 'death / grief' mv. (indholdsadvarsler) beholdes
    return False
def _key(t): return _re2.sub(r'[^a-z0-9]', '', _re2.sub(r'\band\b', '', t.replace('&', ' and ').replace('+', '')))
def clean_tags(books):
    """Fjern stoej og slaa stavevarianter sammen (grumpy sunshine/grumpy & sunshine, found-family/found family ...).
    Kun i den afledte .rec_full.json - Excel/Hardcover roeres ikke."""
    cnt = _col.Counter()
    for b in books:
        for t in set(x.strip() for x in (b['tags'] or '').split(',')):
            if not _bad_tag(t): cnt[t] += 1
    best = {}
    for t, n in cnt.items():
        k = _key(t)
        if k not in best or n > cnt[best[k]]: best[k] = t
    for b in books:
        seen = []
        for t in (x.strip() for x in (b['tags'] or '').split(',')):
            if _bad_tag(t): continue
            c = best.get(_key(t), t)
            if c not in seen: seen.append(c)
        b['tags'] = ', '.join(seen)


wb = openpyxl.load_workbook('audioboeger_tbr.xlsx'); ws = wb.active
def g(r, c): return ws.cell(r, c).value

# cache old page counts by id
oldpages = {}
if os.path.exists('.rec_full.json'):
    try:
        for b in json.load(open('.rec_full.json')):
            if b.get('pages'): oldpages[b['id']] = b['pages']
    except Exception: pass

books = []
for r in range(2, ws.max_row + 1):
    bid = g(r, 9)
    if not bid: continue
    bid = int(bid)
    kilde = g(r, 4) or 'Ingen'
    libby = g(r, 14) or ''
    # Audible = ejet, altså tilgængelig med det samme (ligesom Lokal)
    if kilde in ('Audible', 'Lokal', 'Mofibo', 'BookBeat', 'Spotify'): avail = 'now'
    elif kilde == 'Libby':
        avail = 'now' if str(libby).startswith('Ledig') else ('short' if str(libby).startswith('Kort') else 'long')
    else: avail = 'none'
    series = g(r, 11) or ''
    m = re.search(r'#(\d+(?:\.\d+)?)', series)
    snum = float(m.group(1)) if m else None
    tags = ((g(r, 5) or '') + ', ' + (g(r, 6) or '')).strip(', ').lower()
    da = g(r, 13)
    da_s = da.strftime('%Y-%m-%d') if isinstance(da, (datetime.date, datetime.datetime)) else (str(da) if da else '')
    rating = g(r, 19) if isinstance(g(r, 19), (int, float)) else (g(r, 12) if isinstance(g(r, 12), (int, float)) else None)  # col S=Blended, fallback col L=HC
    books.append({
        'id': bid, 'title': g(r, 2), 'author': g(r, 3), 'source': kilde, 'avail': avail,
        'rating': round(rating, 3) if rating else None,
        'spice': _spice(g(r, 7)),
        'series': re.sub(r'\s*#\d+.*', '', series).strip() if series else '',
        'snum': snum, 'dateAdded': da_s, 'libby': libby,
        'readers': g(r, 18) if isinstance(g(r, 18), (int, float)) else None,
        'tags': tags, 'slug': g(r, 10) or '', 'pages': oldpages.get(bid),
    })
# merge researched tags (.tagresearch.json, written by the tag-research job) into the derived tags
try:
    _tr = json.load(open('.tagresearch.json'))
    for b in books:
        _have = [t.strip() for t in (b['tags'] or '').split(',') if t.strip()]
        for t in (_tr.get(str(b['id'])) or {}).get('tags') or []:
            if t.lower() not in _have: _have.append(t.lower())
        b['tags'] = ', '.join(_have)
except Exception as e:
    print('tagresearch merge skipped:', e)
clean_tags(books)
# BookBeat er opsagt (Xenia, 27-11-2026): abonnementet slutter efter denne dato.
BOOKBEAT_END = '2026-12-05'
# Alternative kilder (.alt_sources.json, krydstjek af Spotify/BookBeat-boeger mod Libby + BookBeat).
# alts = {'lb': 'now'|'short'|'long', 'bb': 1} - kun kilder der IKKE er bogens primaere Kilde.
try:
    _alt = json.load(open('.alt_sources.json')).get('books', {})
    for b in books:
        a = _alt.get(str(b['id'])) or {}
        o = {}
        if a.get('lb') and b['source'] != 'Libby':
            av, w = a['lb'][0], a['lb'][1]
            o['lb'] = 'now' if av else ('short' if (w or 0) <= 14 else 'long')
        if a.get('bb') and b['source'] != 'BookBeat' and datetime.date.today().isoformat() <= BOOKBEAT_END:
            o['bb'] = 1
        if o: b['alts'] = o
except Exception as e:
    print('alt_sources skipped:', e)
# Seriestatus (series_status.py -> .series_status.json): standalone | complete | ongoing
# ss = {'st', 'n' (bind udgivet), 'up' (bind på vej), 'next' (dato), 'sure' (False = vurderet ud fra datoer)}
try:
    _ss = json.load(open('.series_status.json')).get('books', {})
    for b in books:
        x = _ss.get(str(b['id']))
        if x: b['ss'] = {k: x[k] for k in ('st', 'n', 'up', 'next', 'sure') if k in x}
except Exception as e:
    print('series_status skipped:', e)
json.dump(books, open('.rec_full.json', 'w'), ensure_ascii=False)
print('built .rec_full.json:', len(books), 'books;', sum(1 for b in books if b['pages']), 'with cached pages')
