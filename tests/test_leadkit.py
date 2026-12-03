"""The lead kit's city feed keeps business owners with useful cases and never private people or public bodies."""
import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('lead_sources', Path(__file__).resolve().parents[1] / 'tools/leadkit/lead_sources.py')
lead_sources = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lead_sources)


def case(owner, kind='Enforcement/Violation/Building/NA', address='1 MAIN ST', number='VIO26-1'):
    return {'owner': owner, 'casetype': kind, 'streetaddress': address, 'zip': '46201',
            'casenumber': number, 'casestatus': 'Open', 'opendate': 1796100000000}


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


if __name__ == '__main__':
    unittest.main()
