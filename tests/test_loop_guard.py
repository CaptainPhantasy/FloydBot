"""The repeated-call guard stops real loops but not the same page read on different pages."""
import json
import unittest
from pathlib import Path

from floydbot.agent import Engine


def call(name, **arguments):
    return {'function': {'name': name, 'arguments': json.dumps(arguments)}}


def repeats(batches):
    """Highest count any signature reaches across the given assistant turns, as the run loop counts them."""
    engine, seen, state = Engine.__new__(Engine), {}, {'epoch': 0}
    for calls in batches:
        for signature, count in engine._tool_signatures(calls, state).items():
            seen[signature] = seen.get(signature, 0) + count
    return max(seen.values())


READ = call('safari_evaluate_javascript', expression='return document.body.innerText')


class LoopGuardTest(unittest.TestCase):
    def test_same_read_on_three_pages_is_not_a_loop(self):
        turns = [[call('safari_navigate_to_url', url='https://example.com/%d' % n)] + [READ] for n in range(3)]
        self.assertEqual(repeats(turns), 1)

    def test_screenshots_on_three_pages_are_not_a_loop(self):
        shot = call('safari_screenshot')
        turns = [[call('safari_navigate_to_url', url='https://example.com/%d' % n), shot, shot] for n in range(3)]
        self.assertEqual(repeats(turns), 2)

    def test_every_read_name_is_an_advertised_safari_tool(self):
        catalog = json.load(open(Path(__file__).resolve().parents[1] / 'platform/floydbot/safari-tools.json'))
        names = {'safari_' + t['name'] for t in (catalog if isinstance(catalog, list) else catalog['tools'])}
        self.assertLessEqual(Engine.PAGE_READS, names)

    def test_same_read_on_one_page_is_a_loop(self):
        self.assertEqual(repeats([[READ], [READ], [READ]]), 3)

    def test_navigating_to_the_same_page_three_times_is_a_loop(self):
        go = call('safari_navigate_to_url', url='https://example.com/')
        self.assertEqual(repeats([[go, READ], [go, READ], [go, READ]]), 3)

    def test_other_tools_count_as_before(self):
        run = call('run_command', command='ls')
        self.assertEqual(repeats([[run], [call('safari_navigate_to_url', url='https://a.example/')], [run], [run]]), 3)

    def test_works_without_page_state(self):
        engine = Engine.__new__(Engine)
        self.assertEqual(list(engine._tool_signatures([call('run_command', command='ls')]).values()), [1])


if __name__ == '__main__':
    unittest.main()
