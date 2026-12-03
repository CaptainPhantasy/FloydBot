"""The lead kit's city feed keeps business owners with useful cases and never private people or public bodies."""
import contextlib
import importlib.util
import io
import os
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('lead_sources', Path(__file__).resolve().parents[1] / 'tools/leadkit/lead_sources.py')
lead_sources = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lead_sources)


def case(owner, kind='Enforcement/Violation/Building/NA', address='1 MAIN ST', number='VIO26-1', status='Open'):
    return {'owner': owner, 'casetype': kind, 'streetaddress': address, 'zip': '46201',
            'casenumber': number, 'casestatus': status, 'opendate': 1796100000000}


def attrs(desc, klass, mail='1 OFFICE RD'):
    return {'PROPERTY_SUB_CLASS_DESCRIPTION': desc, 'PROPERTY_CLASS': klass, 'OWNERADDRESS': mail,
            'OWNERCITY': 'CARMEL', 'OWNERSTATE': 'IN', 'OWNERZIP': '46033'}


class LeadKitTest(unittest.TestCase):
    def test_keeps_businesses_and_drops_people_and_public_owners(self):
        rows = [case('DIAZ INVESTMENTS LLC'), case('ROSEDALE MULTIFAMILY PARTNERS LP', address='2 OAK'),
                case('CLARK JAMES E', address='3 ELM'), case('INDIANAPOLIS CITY OF', address='4 PINE'),
                case('INDIANAPOLIS HOUSING AUTHORITY INC', address='5 ASH')]
        owners = [item['owner'] for item in lead_sources.select(rows)]
        self.assertEqual(owners, ['DIAZ INVESTMENTS LLC', 'ROSEDALE MULTIFAMILY PARTNERS LP'])

    def test_groups_cases_per_property_and_skips_unrelated_case_types(self):
        rows = [case('DIAZ INVESTMENTS LLC', number='VIO26-1'), case('DIAZ INVESTMENTS LLC', number='VIO26-2'),
                case('TRASH CO LLC', kind='Enforcement/Investigation/Trash/NA', address='9 ELM')]
        items = lead_sources.select(rows)
        self.assertEqual(len(items), 1)
        self.assertEqual(len(items[0]['cases']), 2)

    def test_record_url_points_at_the_city_case(self):
        url = lead_sources.record_url('VIO26-009683')
        self.assertTrue(url.startswith('https://gis.indy.gov/'))
        self.assertIn('VIO26-009683', url)

    def test_parcel_query_strips_suffix_and_direction(self):
        url = lead_sources.parcel_query('123 S BUTLER AVE')
        self.assertIn("STREET_NAME%3D%27BUTLER%27", url)
        self.assertIn("PRE_DIR%3D%27S%27", url)
        self.assertIsNone(lead_sources.parcel_query('NO NUMBER RD'))

    def test_drops_closed_cases_without_an_order(self):
        rows = [case('K5 CONTRACTING LLC', kind='Enforcement/Investigation/Building/NA', status='Closed'),
                case('TRIDENT REO LLC', kind='Enforcement/Vacant Board Order/NA', address='2 OAK', status='Closed'),
                case('DIAZ INVESTMENTS LLC', address='3 ELM', status='Inspections')]
        self.assertEqual([i['owner'] for i in lead_sources.select(rows)], ['TRIDENT REO LLC', 'DIAZ INVESTMENTS LLC'])

    def test_use_kind_reads_the_assessor_class(self):
        self.assertEqual(lead_sources.use_kind(attrs('COM - APT 40 OR MORE UNITS-403', 'COMMERCIAL')), 'apt')
        self.assertEqual(lead_sources.use_kind(attrs('COM - RETAIL-429', 'COMMERCIAL')), 'com')
        self.assertEqual(lead_sources.use_kind(attrs('RES - ONE FAMILY PLATTED LOT-510', 'RESIDENTIAL')), 'res')
        self.assertEqual(lead_sources.use_kind(attrs('RES - VACANT PLATTED LOT-500', 'RESIDENTIAL')), 'skip')
        self.assertEqual(lead_sources.use_kind(attrs('COM - PARKING LOT-456', 'COMMERCIAL')), 'skip')
        self.assertEqual(lead_sources.use_kind({}), '')

    def test_indy_code_filters_by_use_and_puts_apartments_first(self):
        rows = [case('HOUSE FLIP LLC', number='VIO26-1'), case('HOUSE FLIP LLC', number='VIO26-2'),
                case('ROSEDALE PARTNERS LP', address='2 HANNA AVE', number='VIO26-3'),
                case('LOT HOLDINGS LLC', address='3 ELM ST', number='VIO26-4'),
                case('SHOP CO LLC', address='4 ASH ST', number='VIO26-5')]
        uses = {'1 MAIN ST': attrs('RES - ONE FAMILY PLATTED LOT-510', 'RESIDENTIAL'),
                '2 HANNA AVE': attrs('COM - APT 40 OR MORE UNITS-403', 'COMMERCIAL', mail='9 GUILFORD AVE'),
                '3 ELM ST': attrs('RES - VACANT PLATTED LOT-500', 'RESIDENTIAL'),
                '4 ASH ST': attrs('COM - RETAIL-429', 'COMMERCIAL')}
        lookup = lambda address: (uses[address], 'https://gis.indy.gov/parcel')
        original, ledger = lead_sources.fetch, lead_sources.LEDGER
        lead_sources.LEDGER = os.path.join(tempfile.mkdtemp(), 'none.md')
        lead_sources.fetch = lambda where, limit: rows
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out): lead_sources.indy_code(3, 10, None, lookup)
            text = out.getvalue()
            self.assertLess(text.index('ROSEDALE PARTNERS LP'), text.index('HOUSE FLIP LLC'))
            self.assertNotIn('LOT HOLDINGS', text)
            self.assertIn('also has new cases at: 4 ASH ST', text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out): lead_sources.indy_code(3, 10, {'apt', 'com'}, lookup)
            self.assertNotIn('HOUSE FLIP', out.getvalue())
            self.assertIn('SHOP CO LLC', out.getvalue())
        finally:
            lead_sources.fetch, lead_sources.LEDGER = original, ledger

    def test_ledger_adds_once_and_matches_name_variants(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'DELIVERED-ALL.md')
            self.assertIsNone(lead_sources.ledger_add('psi', 'Dayspring Properties LLC', 'RNH26-00785 repair order', path, '2026-12-03'))
            self.assertIsNotNone(lead_sources.ledger_add('dave', 'DAYSPRING PROPERTIES', 'again', path))
            self.assertEqual(len(lead_sources.ledger_rows(path)), 1)
            self.assertEqual(lead_sources.ledger_find('dayspring properties, llc', path)['bot'], 'psi')
            self.assertIsNone(lead_sources.ledger_find('Dayton Homes', path))
            self.assertIsNone(lead_sources.ledger_find('Dave', path))
            lead_sources.ledger_add('dave', 'Diaz Investments LLC', 'four violations', path)
            self.assertIsNone(lead_sources.ledger_find('INC Investments LLC', path))
            self.assertEqual(lead_sources.ledger_find('Diaz Investments', path)['bot'], 'dave')

    def test_two_owners_of_one_building_are_not_called_a_pipeline_and_delivered_owners_are_marked(self):
        rows = [case('ROSEDALE PARTNERS LP', address='2 HANNA AVE', number='VIO26-3'),
                case('BH ROSEDALE LLC', address='2 HANNA AVE', number='VIO26-4')]
        building = attrs('COM - APT 40 OR MORE UNITS-403', 'COMMERCIAL', mail='9 GUILFORD AVE')
        original, ledger = lead_sources.fetch, lead_sources.LEDGER
        with tempfile.TemporaryDirectory() as folder:
            lead_sources.LEDGER = os.path.join(folder, 'L.md')
            lead_sources.ledger_add('dave', 'Rosedale Partners LP', 'five violations', today='2026-12-03')
            lead_sources.fetch = lambda where, limit: rows
            try:
                out = io.StringIO()
                with contextlib.redirect_stdout(out): lead_sources.indy_code(3, 10, None, lambda a: (building, None))
            finally:
                lead_sources.fetch, lead_sources.LEDGER = original, ledger
        self.assertNotIn('also has new cases', out.getvalue())
        self.assertEqual(out.getvalue().count('ALREADY DELIVERED on 2026-12-03 by dave'), 1)


if __name__ == '__main__':
    unittest.main()
