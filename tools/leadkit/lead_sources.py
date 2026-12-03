#!/usr/bin/env python3
"""Public, no-sign-in lead feeds for the FloydBot lead bots. Read-only.

  lead_sources.py indy-code [--days 3] [--limit 12]
      Marion County code-enforcement cases opened in the last N days on properties
      owned by a business (LLC, INC, LP, trust, holdings...). Private individuals are
      left out on purpose. Each row carries the City's own record URL for checking, and
      the owner's mailing address of record from the Marion County assessor.

Source: City of Indianapolis open data (gis.indy.gov, layer "Indianapolis Code
Enforcement Violations and Investigations"), updated daily by the City.
"""
import argparse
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
        'outFields': 'FULLOWNERNAME,OWNERADDRESS,OWNERCITY,OWNERSTATE,OWNERZIP,PROPERTY_SUB_CLASS_DESCRIPTION'})


def owner_mailing(address):
    """The owner's mailing address of record from the Marion County assessor parcel layer, if found."""
    url = parcel_query(address)
    if not url: return None, None
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            features = json.load(r).get('features', [])
    except Exception:
        return None, url
    if not features: return None, url
    a = features[0]['attributes']
    mail = ', '.join(x for x in (a.get('OWNERADDRESS'), a.get('OWNERCITY'), ' '.join(y for y in (a.get('OWNERSTATE'), a.get('OWNERZIP')) if y)) if x)
    use = (a.get('PROPERTY_SUB_CLASS_DESCRIPTION') or '').title()
    return (mail + (' (property use: %s)' % use if use else '')) or None, url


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
    return list(owners.values())


def indy_code(days, limit):
    since = time.strftime('%Y-%m-%d', time.localtime(time.time() - days * 86400))
    owners = select(fetch("opendate >= DATE '%s'" % since, 2000))
    print('Marion County code-enforcement cases opened since %s on business-owned property: %d properties' % (since, len(owners)))
    print('Source: City of Indianapolis open data, %s' % LAYER.rsplit('/query', 1)[0])
    for n, item in enumerate(owners[:limit], 1):
        first = item['cases'][0].split()[0]
        mail, parcel = owner_mailing(item['address'].split(',')[0])
        print('\n%d. %s\n   Property: %s\n   Opened: %s\n   Cases: %s\n   City record: %s' % (
            n, item['owner'], item['address'], item['opened'], '; '.join(item['cases'][:4]), record_url(first)))
        print('   Owner mailing address (assessor): %s%s' % (mail or 'not found', ('\n   Assessor record: ' + parcel) if parcel else ''))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('indy-code')
    p.add_argument('--days', type=int, default=3)
    p.add_argument('--limit', type=int, default=12)
    args = parser.parse_args()
    if args.cmd == 'indy-code':
        indy_code(args.days, args.limit)


if __name__ == '__main__':
    main()
