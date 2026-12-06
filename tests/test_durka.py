import unittest
from datetime import datetime

from src.commands import durka as d


class DurkaLogicTest(unittest.TestCase):
    def test_stages_escalate_and_cap(self):
        self.assertEqual(d.stage_for(1), d.STAGES[0])
        self.assertEqual(d.stage_for(2), d.STAGES[1])
        self.assertEqual(d.stage_for(99), d.STAGES[-1])

    def test_votes(self):
        case = {'yes': [1], 'no': []}
        self.assertIsNone(d.add_vote(case, 2, 'yes'))
        self.assertEqual(d.add_vote(case, 2, 'no'), 'dup')
        self.assertEqual(d.add_vote(case, 1, 'yes'), 'dup')
        self.assertIsNone(d.add_vote(case, 3, 'no'))
        self.assertEqual(d.add_vote(case, 4, 'yes'), 'yes')

    def test_acquittal(self):
        case = {'yes': [1], 'no': []}
        for uid in (2, 3):
            self.assertIsNone(d.add_vote(case, uid, 'no'))
        self.assertEqual(d.add_vote(case, 4, 'no'), 'no')

    def test_merge_adds_episode_and_vote(self):
        case = {'yes': [1], 'no': [], 'episodes': [{'quote': 'a', 'reporter_name': 'A'}],
                'seen_keys': ['k1']}
        self.assertIsNone(d.add_episode(case, 'b', 'A', 1, 'k2'))  # тот же сдавший: голос не удваивается
        self.assertEqual(case['yes'], [1])
        self.assertIsNone(d.add_episode(case, 'c', 'B', 2, 'k3'))
        self.assertEqual(d.add_episode(case, 'd', 'C', 3, 'k4'), 'yes')  # третий голос — вердикт
        self.assertEqual([e['quote'] for e in case['episodes']], ['a', 'b', 'c', 'd'])
        self.assertEqual(case['seen_keys'], ['k1', 'k2', 'k3', 'k4'])
        self.assertIn('Эпизоды (4)', d.episodes_text(case))

    def test_old_case_upgrade(self):
        old = {'quote': 'q', 'seen_key': 'k', 'reporter_name': 'A', 'yes': [1], 'no': []}
        case = d.upgrade_case(old)
        self.assertEqual(case['episodes'], [{'quote': 'q', 'reporter_name': 'A'}])
        self.assertEqual(case['seen_keys'], ['k'])
        self.assertEqual(d.episodes_text(case), 'Бред: «<i>q</i>»')
        self.assertIs(d.upgrade_case(case), case)

    def test_week_summary(self):
        monday = datetime(2026, 11, 9)
        history = [
            {'date': datetime(2026, 11, 8, 23), 'quote': 'old', 'reporter_name': 'A'},
            {'date': datetime(2026, 11, 9, 1), 'quote': 'q1', 'reporter_name': 'B'},
            {'date': datetime(2026, 11, 15, 23), 'quote': 'q2', 'reporter_name': 'B'},
            {'date': datetime(2026, 11, 12), 'quote': 'q3', 'reporter_name': 'C'},
            {'date': datetime(2026, 11, 16), 'quote': 'next', 'reporter_name': 'C'},
        ]
        s = d.week_summary(history, monday)
        self.assertEqual(s['count'], 3)
        self.assertEqual((s['top_reporter'], s['top_count']), ('B', 2))
        self.assertIn(s['quote'], ('q1', 'q2', 'q3'))
        self.assertIsNone(d.week_summary(history, datetime(2026, 1, 5)))

    def test_cases_on(self):
        history = [{'date': datetime(2026, 11, 9, 1)}, {'date': datetime(2026, 11, 9, 22)},
                   {'date': datetime(2026, 11, 10)}]
        self.assertEqual(d.cases_on(history, datetime(2026, 11, 9, 12)), 2)

    def test_quote_escaped_and_cut(self):
        self.assertEqual(d.short_quote('<b>x</b>'), '&lt;b&gt;x&lt;/b&gt;')
        self.assertTrue(d.short_quote('a' * 500).endswith('…'))
        self.assertEqual(d.short_quote(None), '(молча прислал картинку)')

    def test_plural(self):
        self.assertEqual([d.plural(n, 'раз', 'раза', 'раз') for n in (1, 2, 5, 11, 21, 22)],
                         ['раз', 'раза', 'раз', 'раз', 'раз', 'раза'])


if __name__ == '__main__':
    unittest.main()
