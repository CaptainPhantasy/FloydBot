#!/usr/bin/env python3
"""Public, no-sign-in lead feeds for the FloydBot lead bots. Read-only.

  lead_sources.py indy-code [--days 3] [--limit 12] [--use apt,com,res]
      Marion County code-enforcement cases opened in the last N days on properties
      owned by a business (LLC, INC, LP, trust, holdings...). Private individuals are
      left out on purpose. Each row carries the City's own record URL for checking, the
      owner's mailing address of record and the property use from the Marion County
      assessor. Vacant lots, parking lots and properties whose cases are all closed with
      no order are left out. Apartments come first, then properties with more cases.
      --use keeps only apartments (apt), other commercial property (com) or homes (res).

  lead_sources.py ledger show | check NAME... | add --bot BOT NAME HOOK [NAME HOOK...]
      The one already-sent list all three bots share (DELIVERED-ALL.md beside this
      script). Read it before choosing leads and add every lead you deliver.

Source: City of Indianapolis open data (gis.indy.gov, layer "Indianapolis Code
Enforcement Violations and Investigations"), updated daily by the City.
"""
import argparse
import fcntl
import os
import json
import re
import sys
import time
import urllib.parse
import urllib.request

LAYER = 'https://gis.indy.gov/server/rest/services/OpenData/OpenData_NonSpatial/MapServer/1/query'
PARCELS = 'https://gis.indy.gov/server/rest/services/MapIndy/MapIndyProperty/MapServer/10/query'
SUFFIXES = {'AVE', 'ST', 'DR', 'RD', 'LN', 'CT', 'BLVD', 'PL', 'WAY', 'CIR', 'TER', 'PKWY', 'TRL', 'DRIVE', 'STREET', 'AVENUE', 'ROAD'}
BUSINESS = re.compile(r'\b(LLC|L L C|INC|LP|LLP|CORP|CO|COMPANY|PROPERT\w*|INVEST\w*|HOLDINGS?|HOMES|REALTY|RENTALS?|'
                      r'TRUST|PARTNERS|GROUP|CAPITAL|VENTURES|ENTERPRISES?|DEVELOPMENT|MANAGEMENT|ASSOCIATES)\b', re.I)
PUBLIC = re.compile(r'\b(CITY OF|COUNTY|STATE OF|HOUSING AUTHORITY|SCHOOL|TOWNSHIP|CHURCH|HOSPITAL|HEALTH SERVICES|'
                    r'UNITED STATES|LAND BANK|RENEW INDIANAPOLIS|REDEVELOPMENT COMMISSION)\b', re.I)
ORDERS = ('Vacant Board Order', 'Repair No Hearing', 'Unsafe Buildings', 'Demolition')
SKIP_USE = re.compile(r'VACANT|PARKING|EXEMPT', re.I)
LEDGER = os.environ.get('FLOYDBOT_LEDGER') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'DELIVERED-ALL.md')
USEFUL = ('Violation/Building', 'Investigation/Building', 'Unsafe Buildings', 'Vacant Board Order',
          'Repair No Hearing', 'Vacancy', 'Demolition')


def fetch(where, limit):
    query = urllib.parse.urlencode({'where': where, 'outFields': '*', 'orderByFields': 'opendate DESC',
                                    'resultRecordCount': limit, 'f': 'json'})
    with urllib.request.urlopen(LAYER + '?' + query, timeout=60) as r:
        data = json.load(r)
    if 'error' in data:
        sys.exit('City feed error: %s' % data['error'])
    return [f['attributes'] for f in data.get('features', [])]


def parcel_query(address):
    """Return the assessor-parcel query for a street address like '2036 ROOSEVELT AVE', or None."""
    parts = (address or '').upper().split()
    if len(parts) < 2 or not parts[0].isdigit(): return None
    words = parts[1:]
    while len(words) > 1 and words[-1] in SUFFIXES: words = words[:-1]
    direction = ''
    if len(words) > 1 and words[0] in ('N', 'S', 'E', 'W'):
        direction, words = words[0], words[1:]
    where = "STNUMBER='%s' AND STREET_NAME='%s'" % (parts[0], ' '.join(words).replace("'", "''"))
    if direction: where += " AND PRE_DIR='%s'" % direction
    return PARCELS + '?' + urllib.parse.urlencode({
        'where': where, 'returnGeometry': 'false', 'f': 'json',
        'outFields': 'FULLOWNERNAME,OWNERADDRESS,OWNERCITY,OWNERSTATE,OWNERZIP,PROPERTY_CLASS,PROPERTY_SUB_CLASS,'
                     'PROPERTY_SUB_CLASS_DESCRIPTION'})


def use_kind(attrs):
    """'apt', 'com', 'res', 'skip' (vacant land, parking, exempt) or '' when unknown, from assessor attributes."""
    if not attrs: return ''
    desc = attrs.get('PROPERTY_SUB_CLASS_DESCRIPTION') or ''
    klass = (attrs.get('PROPERTY_CLASS') or '').upper()
    if SKIP_USE.search(desc) or 'EXEMPT' in klass: return 'skip'
    if 'APT' in desc.upper(): return 'apt'
    if klass in ('COMMERCIAL', 'INDUSTRIAL'): return 'com'
    if klass == 'RESIDENTIAL' or desc.upper().startswith('RES'): return 'res'
    return ''


def parcel(address):
    """Assessor attributes for a street address and the query URL used; ({}, url) when not found."""
    url = parcel_query(address)
    if not url: return {}, None
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            features = json.load(r).get('features', [])
    except Exception:
        return {}, url
    return (features[0]['attributes'] if features else {}), url


def mailing(attrs):
    mail = ', '.join(x for x in (attrs.get('OWNERADDRESS'), attrs.get('OWNERCITY'),
                                 ' '.join(y for y in (attrs.get('OWNERSTATE'), attrs.get('OWNERZIP')) if y)) if x)
    use = (attrs.get('PROPERTY_SUB_CLASS_DESCRIPTION') or '').title()
    return (mail + (' (property use: %s)' % use if use else '')) or None


def owner_mailing(address):
    """The owner's mailing address of record from the Marion County assessor parcel layer, if found."""
    attrs, url = parcel(address)
    return (mailing(attrs) if attrs else None), url


def record_url(case):
    return LAYER + '?' + urllib.parse.urlencode({'where': "casenumber='%s'" % case, 'outFields': '*', 'f': 'json'})


def select(rows):
    """Group business-owned cases worth a call by owner and property; drop people and public bodies."""
    owners = {}
    for a in rows:
        owner = (a.get('owner') or '').strip()
        kind = a.get('casetype') or ''
        if not owner or not BUSINESS.search(owner) or PUBLIC.search(owner): continue
        if not any(u in kind for u in USEFUL): continue
        key = (owner.upper(), (a.get('streetaddress') or '').upper())
        item = owners.setdefault(key, {'owner': owner, 'address': '%s, %s %s' % (a.get('streetaddress'), a.get('city') or 'INDIANAPOLIS', a.get('zip') or ''),
                                       'opened': time.strftime('%Y-%m-%d', time.localtime((a.get('opendate') or 0) / 1000)),
                                       'cases': []})
        item['cases'].append('%s %s (%s)' % (a.get('casenumber'), kind.replace('Enforcement/', ''), a.get('casestatus')))
        item.setdefault('live', False)
        if 'closed' not in (a.get('casestatus') or '').lower() or any(o in kind for o in ORDERS): item['live'] = True
    return [item for item in owners.values() if item['live']]


def rank(items):
    """Apartments first, then the most cases, then repair, vacant-board and unsafe orders."""
    def key(item):
        return (item.get('use') != 'apt', -len(item['cases']), not any(o in c for c in item['cases'] for o in ORDERS))
    return sorted(items, key=key)


def indy_code(days, limit, uses=None, lookup=parcel):
    since = time.strftime('%Y-%m-%d', time.localtime(time.time() - days * 86400))
    owners = select(fetch("opendate >= DATE '%s'" % since, 2000))
    kept, skipped = [], 0
    for item in owners:
        item['attrs'], item['parcel'] = lookup(item['address'].split(',')[0])
        item['use'] = use_kind(item['attrs'])
        if item['use'] == 'skip' or (uses and item['use'] not in uses):
            skipped += 1
            continue
        kept.append(item)
    kept = rank(kept)
    pipelines = {}
    for item in kept:
        if item['attrs'].get('OWNERADDRESS'): pipelines.setdefault(item['attrs']['OWNERADDRESS'].upper(), []).append(item)
    print('Marion County code-enforcement cases opened since %s on business-owned property: %d properties%s' % (
        since, len(kept), ' (%s only)' % ', '.join(sorted(uses)) if uses else ''))
    print('Left out: %d vacant lots, parking lots, exempt or other-use properties' % skipped)
    print('Source: City of Indianapolis open data, %s' % LAYER.rsplit('/query', 1)[0])
    for n, item in enumerate(kept[:limit], 1):
        first = item['cases'][0].split()[0]
        print('\n%d. %s\n   Property: %s\n   Opened: %s\n   Cases (%d): %s\n   City record: %s' % (
            n, item['owner'], item['address'], item['opened'], len(item['cases']), '; '.join(item['cases'][:5]), record_url(first)))
        print('   Owner mailing address (assessor): %s%s' % (mailing(item['attrs']) if item['attrs'] else 'not found',
                                                          ('\n   Assessor record: ' + item['parcel']) if item['parcel'] else ''))
        others = [o for o in pipelines.get((item['attrs'].get('OWNERADDRESS') or '').upper(), []) if o['address'] != item['address']]
        if others:
            print('   Same owner mailing address also has new cases at: %s' % '; '.join(o['address'] for o in others[:4]))
        sent = ledger_find(item['owner'])
        if sent:
            print('   ALREADY DELIVERED on %s by %s: skip unless there is a new hook' % (sent['date'], sent['bot']))


def norm(name):
    words = re.sub(r'[^a-z0-9 ]', ' ', name.lower()).split()
    return ' '.join(w for w in words if w not in ('llc', 'inc', 'lp', 'the', 'co', 'company', 'corp'))


def ledger_rows(path=None):
    path = path or LEDGER
    if not os.path.exists(path): return []
    rows = []
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    for line in lines:
        parts = [p.strip() for p in line.strip().strip('|').split('|')]
        if line.startswith('|') and len(parts) >= 4 and re.match(r'\d{4}-\d{2}-\d{2}$', parts[0]):
            rows.append({'date': parts[0], 'bot': parts[1], 'name': parts[2], 'hook': parts[3]})
    return rows


def ledger_find(name, path=None):
    key = norm(name)
    if not key: return None
    words = set(key.split())
    for row in ledger_rows(path):
        other = norm(row['name'])
        if key == other: return row
        # "Jane Roe" matches "Jane Roe, KW", but one shared word such as "Investments" is not a match.
        theirs = set(other.split())
        small, big = (words, theirs) if len(words) <= len(theirs) else (theirs, words)
        if len(small) >= 2 and small <= big: return row
    return None


def ledger_add(bot, name, hook, path=None, today=None):
    path = path or LEDGER
    with open(path, 'a+', encoding='utf-8') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0, 2)
        found = ledger_find(name, path)
        if found: return found
        if f.tell() == 0:
            f.write('# Leads already delivered by the FloydBot lead bots\n\n'
                    'Shared by PSI, Simple Man and R&R. Read before choosing leads; add each lead delivered.\n\n'
                    '| Date | Bot | Lead | Hook |\n|---|---|---|---|\n')
        clean = lambda v: ' '.join(v.replace('|', '/').split())
        f.write('| %s | %s | %s | %s |\n' % (today or time.strftime('%Y-%m-%d'), clean(bot), clean(name), clean(hook)))
    return None


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('indy-code')
    p.add_argument('--days', type=int, default=3)
    p.add_argument('--limit', type=int, default=12)
    p.add_argument('--use', default='', help='comma list of apt, com, res')
    q = sub.add_parser('ledger')
    q.add_argument('action', choices=('show', 'check', 'add'))
    q.add_argument('items', nargs='*', help='check: names; add: name and hook pairs')
    q.add_argument('--bot', default='')
    args = parser.parse_args()
    if args.cmd == 'indy-code':
        uses = {u.strip() for u in args.use.split(',') if u.strip()}
        if uses - {'apt', 'com', 'res'}: parser.error('--use takes apt, com and res')
        indy_code(args.days, args.limit, uses or None)
    elif args.action == 'show':
        rows = ledger_rows()
        print('%d leads already delivered (%s)' % (len(rows), LEDGER))
        for row in rows: print('%s  %s  %s  (%s)' % (row['date'], row['bot'], row['name'], row['hook']))
    elif not args.items:
        parser.error('ledger %s needs at least one lead name' % args.action)
    elif args.action == 'check':
        for name in args.items:
            row = ledger_find(name)
            print('ALREADY DELIVERED on %s by %s as "%s": skip unless there is a new hook' % (row['date'], row['bot'], row['name'])
                  if row else 'Not delivered before: %s' % name)
    else:
        if not args.bot or len(args.items) % 2: parser.error('ledger add needs --bot and NAME HOOK pairs')
        for name, hook in zip(args.items[::2], args.items[1::2]):
            row = ledger_add(args.bot, name, hook)
            print('Already on the list since %s (%s)' % (row['date'], row['name']) if row else 'Added: %s' % name)

if __name__ == '__main__':
    main()
