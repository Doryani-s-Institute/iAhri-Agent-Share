import itertools
import random
import re
import unittest
from stash_pack import compress, pack, literal


class PackTests(unittest.TestCase):
    def test_prefix_suffix(self):
        for group in (['Ironclad', 'Ironhide', 'Ironskin'], ['冰霜抗性', '火焰抗性', '闪电抗性'],
                      ['A very long word', 'A very long word extra']):
            self.assertLess(len(compress(group)), len('(' + '|'.join(group) + ')'))
            self.assertEqual(compress(group), compress(group[::-1] + group))

    def test_language_equivalence(self):
        rng = random.Random(192)
        corpus = [''.join(s) for n in range(1, 5) for s in itertools.product('a中.+', repeat=n)]
        for _ in range(64):
            words = rng.sample(corpus, rng.randint(1, 60))
            expressions = [re.compile(p) for p in pack(words, 38)]
            self.assertTrue(all(len(e.pattern) <= 38 for e in expressions))
            self.assertEqual(set(words), {w for w in corpus if any(e.fullmatch(w) for e in expressions)})

    def test_escaped_and_shared_whitespace(self):
        words = ['+10%', 'a!b', 'a b', 'a!c', 'a c', 'x|y', 'a?$', 'a[b]', 'a^b', r'aa\b', 'a{1}']
        pattern = re.compile(compress(words))
        for w in words:
            self.assertIsNotNone(pattern.fullmatch(w))
        for w in ['x', 'y', 'a', 'ab', 'aa', 'a ']:
            self.assertIsNone(pattern.fullmatch(w))

    def test_union_after_splitting(self):
        from stash_search import evaluate_spec
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '词.csv').write_text('Mod_Group,Tier,Tier_Name\na,T1,Orange\na,T2,Watermelon\n', encoding='utf8')
            (root / '组.txt').write_text('a', encoding='utf8')
            (root / '词.txt').write_text('Apple\nPeach\n', encoding='utf8')
            result = evaluate_spec(dict(csv='词.csv', groups='组.txt', tiers=['T1'], words='词.txt',
                all=['ok'], none=['bad'], limit=20, positive=['OK\nOrange', 'ok Apple', 'peach ok'],
                negative=['ok Watermelon', 'Apple', 'ok bad Orange']), root)
            self.assertTrue(result['ok'], result)
            self.assertIsNone(result['query'])
            self.assertEqual(len(result['queries']), 3)
            for q in result['queries']:
                self.assertLessEqual(len(q), 20)
                self.assertTrue(q.startswith('"ok" ') and q.endswith(' "!bad"'))

    def test_split_failure_indices_and_overhead(self):
        from stash_search import evaluate_spec
        spec = dict(all=['ok'], any=['Apple', 'Orange'], none=['bad'], limit=20,
                    positive=['ok Apple', 'ok', 'ok bad Orange'], negative=['ok Orange', 'Apple'])
        result = evaluate_spec(spec)
        self.assertFalse(result['ok'])
        self.assertEqual(len(result['queries']), 2)
        self.assertEqual(result['validation']['positive']['failed_indices'], [1, 2])
        self.assertEqual(result['validation']['negative']['failed_indices'], [0])
        with self.assertRaises(ValueError):
            evaluate_spec(dict(spec, limit=19))

    def test_file_errors_and_partial_filters(self):
        from stash_search import evaluate_spec
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / 'g.txt').write_text('g', encoding='utf8')
            spec = dict(csv='t.csv', groups='g.txt')
            for val in ('Apple', '"a\nb"', '"a""b"'):
                (base / 't.csv').write_text('Mod_Group,Tier,Item_Class,Tier_Name\ng,T1,Bows,' + val, encoding='utf8')
                if val == 'Apple':
                    for bad in [dict(csv='t.csv'), dict(words=' '), dict(spec, groups='  '),
                                dict(spec, tiers=['T1', 'T11']), dict(spec, classes=['Bows', 'Bow'])]:
                        with self.assertRaises(ValueError):
                            evaluate_spec(bad, base)
                else:
                    with self.assertRaises(ValueError):
                        evaluate_spec(spec, base)

    def test_invalid(self):
        for bad in ['', ' ', 'x\ny', '"', '!x', 3, None]:
            with self.assertRaises(ValueError):
                literal(bad)
        with self.assertRaises(ValueError):
            pack(['无法切分'], 3)

    def test_fill_short_batches(self):
        words = ['air', 'bow', 'cat', 'den', 'elf', 'fig', 'gum', 'hut', 'ivy']
        queries = pack(words, 13)
        self.assertEqual(len(queries), 3)
        self.assertEqual(queries, pack(words[::-1], 13))
        self.assertTrue(all(len(q) <= 13 for q in queries))

    def test_thousands(self):
        words = ['物品编号%04d' % i for i in range(1800)]
        patterns = [re.compile(p) for p in pack(words, 90)]
        self.assertTrue(all(len(p.pattern) <= 90 for p in patterns))
        self.assertTrue(all(any(p.fullmatch(w) for p in patterns) for w in words))
        self.assertFalse(any(p.fullmatch('物品编号1800') for p in patterns))


if __name__ == '__main__':
    unittest.main()
