#!/usr/bin/env python3
"""Seriestatus for TBR/igangværende bøger: standalone | complete | ongoing.

Kør:  python3 -I series_status.py fetch   (henter fra Hardcover, kræver /tmp/sky/hc.py eller sky_scripts/hc.py)
      python3 -I series_status.py build   (beregner .series_status.json ud fra .series_raw.json + overrides)
      python3 -I series_status.py excel   (skriver kolonne U 'Seriestatus' i audioboeger_tbr.xlsx)

Logik (Hardcovers is_completed er tom for ~90 % af serierne, så datoer bruges som fallback):
  1. series_overrides.json  {serienavn: "complete"|"ongoing"|"standalone"}  vinder altid (sikker).
  2. Hardcover is_completed = true/false (sikker).
  3. Et hovedbind med udgivelsesdato i fremtiden -> ongoing (sikker).
  4. Navn med Duet/Duology/Trilogy/Quartet og mindst så mange bind -> complete (sikker).
  5. Seneste hovedbind udkom for under RECENT_MONTHS siden -> ongoing (formodet).
  6. Ellers -> complete (formodet).
  Serie med kun ét hovedbind og intet på vej -> standalone, men kun hvis det er bind 1.
  Kender Hardcover kun bind 2 eller højere, mangler der bind i data: så gælder regel 5-6 (formodet), aldrig standalone.
"""
import json, sys, os, re, datetime, collections
HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, '.series_raw.json')
OUT = os.path.join(HERE, '.series_status.json')
OVR = os.path.join(HERE, 'series_overrides.json')
RECENT_MONTHS = 24
U = 125471

def fetch():
    for p in ('/tmp/sky', os.path.join(HERE, 'opgaver', 'sky_scripts')):
        if os.path.exists(os.path.join(p, 'hc.py')): sys.path.insert(0, p); break
    from hc import gql
    rows = []; off = 0
    while True:
        d = gql('{user_books(where:{user_id:{_eq:%d},status_id:{_in:[1,2]}},limit:200,offset:%d,order_by:{id:asc}){book_id status_id book{title release_date book_series{position compilation series{id name is_completed}}}}}' % (U, off))['user_books']
        rows += d; off += 200
        if len(d) < 200: break
    sids = sorted({bs['series']['id'] for r in rows for bs in r['book']['book_series'] if bs['series']})
    ser = {}
    for i in range(0, len(sids), 25):
        d = gql('{series(where:{id:{_in:%s}}){id name is_completed book_series(where:{compilation:{_neq:true}}){position book{id title release_date users_count}}}}' % json.dumps(sids[i:i+25]))['series']
        for s in d: ser[str(s['id'])] = s
    json.dump({'fetched': datetime.date.today().isoformat(), 'books': rows, 'series': ser}, open(RAW, 'w'), ensure_ascii=False)
    print('fetched', len(rows), 'books,', len(ser), 'series')

_N = {'duet': 2, 'duology': 2, 'dilogy': 2, 'trilogy': 3, 'quartet': 4, 'quadrilogy': 4, 'quintet': 5}

def series_info(s, today):
    pos = collections.defaultdict(list)
    for bs in s['book_series']:
        p = bs['position']
        if p is None or p != int(p) or p < 1: continue
        pos[int(p)].append(bs['book'])
    released, upcoming, nxt = [], [], None
    last, undated = None, []
    for p, bl in sorted(pos.items()):
        dates = sorted(b['release_date'] for b in bl if b['release_date'] and b['release_date'] > '1900')
        pop = sum(b['users_count'] or 0 for b in bl)
        d0 = dates[0] if dates else None
        if d0 and d0 > today:
            upcoming.append(p); nxt = nxt or d0
        elif d0:
            released.append(p)
            if last is None or d0 > last: last = d0
        elif pop > 0:
            undated.append(p)
    # Bind uden dato: et senere bind end det nyeste daterede i en ny serie (seneste udgivelse < 2 år)
    # er som regel annonceret men ikke udkommet (fx Daggermouth #2 "Python").
    cut = (datetime.date.fromisoformat(today) - datetime.timedelta(days=730)).isoformat()
    maxrel = max(released, default=0)
    late = []
    for p in undated:
        if p > maxrel and last and last >= cut: upcoming.append(p)
        else:
            released.append(p)
            if p > max(maxrel, 1): late.append(p)
    return {'n': len(released), 'up': len(upcoming), 'next': nxt, 'last': last, 'late': late, 'maxpos': max(released, default=0)}

def classify(s, today, ovr):
    i = series_info(s, today)
    name = s['name']
    st, sure, why = None, True, ''
    if name in ovr:
        st, why = ovr[name], 'override'
    elif s.get('is_completed') is True: st, why = 'complete', 'hardcover'
    elif s.get('is_completed') is False: st, why = 'ongoing', 'hardcover'
    elif i['up']: st, why = 'ongoing', 'upcoming'
    else:
        m = re.search(r'\b(' + '|'.join(_N) + r')\b', name.lower())
        cut = (datetime.date.fromisoformat(today) - datetime.timedelta(days=int(RECENT_MONTHS * 30.4))).isoformat()
        cut1 = (datetime.date.fromisoformat(today) - datetime.timedelta(days=365)).isoformat()
        if m and i['n'] >= _N[m.group(1)]: st, why = 'complete', 'name'
        elif m: st, why = 'ongoing', 'name'                      # "Trilogy" med kun 1-2 bind ude
        elif i['n'] <= 1 and i['maxpos'] < 2:
            if i['last'] and i['last'] >= cut1: st, why, sure = 'ongoing', 'new-series', False   # bind 1 udkom inden for et år
            else: st, why = 'standalone', 'single'
        else:
            sure = False
            if i['n'] <= 1: i['n'] = i['maxpos']   # kun bind N kendt: de tidligere bind må være ude
            if i['last'] and i['last'] >= cut: st, why = 'ongoing', 'recent'
            else: st, why = 'complete', 'old'
    if st == 'ongoing' and i['late']:   # fx override: udaterede senere bind er annoncerede, ikke udkomne
        i['n'] -= len(i['late']); i['up'] += len(i['late'])
    i.pop('late', None); i.pop('maxpos', None)
    return dict(i, name=name, st=st, sure=sure, why=why)

def build():
    raw = json.load(open(RAW))
    today = datetime.date.today().isoformat()
    ovr = json.load(open(OVR)) if os.path.exists(OVR) else {}
    ovr = {k: v for k, v in ovr.items() if not k.startswith('_')}
    ser = {sid: classify(s, today, ovr) for sid, s in raw['series'].items()}
    books = {}
    for r in raw['books']:
        bss = [bs for bs in r['book']['book_series'] if bs['series'] and str(bs['series']['id']) in ser]
        if not bss:
            books[str(r['book_id'])] = {'st': 'standalone', 'sure': True}; continue
        # hovedserien = den med flest bind (ofte er der også en "verden"-serie)
        bs = max(bss, key=lambda x: (x['position'] is not None, ser[str(x['series']['id'])]['n']))
        si = ser[str(bs['series']['id'])]
        books[str(r['book_id'])] = {'st': si['st'], 'sure': si['sure'], 'sid': bs['series']['id'], 'se': si['name'],
                                    'pos': bs['position'], 'n': si['n'], 'up': si['up'], 'next': si['next']}
    json.dump({'built': today, 'series': ser, 'books': books}, open(OUT, 'w'), ensure_ascii=False, indent=0)
    c = collections.Counter((b['st'], b['sure']) for b in books.values())
    print('built', OUT, dict(c))

LABEL = {'standalone': 'Standalone', 'complete': 'Færdig serie', 'ongoing': 'Igangværende serie'}
def label(b):
    if not b: return ''
    s = LABEL[b['st']]
    if b['st'] == 'standalone': return s
    s += f" ({b['n']} bind" + (f", næste {b['next'][:7]}" if b.get('next') else '') + ')'
    return s + ('' if b['sure'] else ' ?')

def excel():
    import openpyxl
    from openpyxl.styles import PatternFill
    st = json.load(open(OUT))['books']
    path = os.path.join(HERE, 'audioboeger_tbr.xlsx')
    wb = openpyxl.load_workbook(path); ws = wb.active
    col = None
    for c in range(1, ws.max_column + 2):
        if ws.cell(1, c).value in ('Seriestatus', None) and c > 20: col = c; break
    ws.cell(1, col).value = 'Seriestatus'
    fill = {'standalone': 'EDEDED', 'complete': 'D6EFD6', 'ongoing': 'FFE8C2'}
    for r in range(2, ws.max_row + 1):
        bid = ws.cell(r, 9).value
        if not bid: continue
        b = st.get(str(int(bid)))
        cell = ws.cell(r, col); cell.value = label(b) or None
        cell.fill = PatternFill('solid', fgColor=fill[b['st']]) if b else PatternFill()
    ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 34
    wb.save(path); print('excel: kolonne', col)

if __name__ == '__main__':
    {'fetch': fetch, 'build': build, 'excel': excel}[sys.argv[1]]()
