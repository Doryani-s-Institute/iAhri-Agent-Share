"""Lossless alternation factoring for literal item text. No client-specific lookarounds."""
from collections import defaultdict
from os.path import commonprefix
import re

SPECIAL = re.compile(r'([\\.*+?^$(){}|\[\]])')


def literal(word):
    if (not isinstance(word, str) or not word.strip() or not word.isprintable()
            or '"' in word or word.startswith('!')):
        raise ValueError(f'Invalid literal: {word!r}')
    return escape(word)


def escape(word):
    return SPECIAL.sub(r'\\\1', word)


def choose(*expressions):
    return min(expressions, key=lambda value: (len(value), value))


def either(parts):
    return parts[0] if len(parts) == 1 else '(' + '|'.join(parts) + ')'


def factor(words, reverse, depth=0):
    if len(words) == 1:
        return escape(words[0])
    direct = either([escape(word) for word in words])
    if depth > 48:
        return direct
    if all(len(w) == 1 and w.isalnum() for w in words):
        return choose(direct, '[' + ''.join(words) + ']')
    groups = defaultdict(list)
    for word in words:
        groups[word[-1 if reverse else 0]].append(word)
    parts = []
    for group in groups.values():
        common = commonprefix([w[::-1] for w in group] if reverse else group)
        n = len(common)
        head = escape(common[::-1] if reverse else common)
        rest = [w[:-n] if reverse else w[n:] for w in group if len(w) > n]
        if not rest:
            parts.append(head)
            continue
        sub = factor(rest, reverse, depth + 1)
        if len(rest) < len(group):
            sub = '(' + sub + ')?'
        parts.append(sub + head if reverse else head + sub)
    return choose(direct, either(parts))


def compress(words):
    for word in words:
        literal(word)
    words = sorted(set(words))
    if not words:
        raise ValueError('No alternatives')
    return choose(factor(words, False), factor(words, True))


def _batches(ordered, budget):
    """Grow a contiguous group, then refine the boundary without truncation."""
    result = []
    start = 0
    while start < len(ordered):
        remaining = len(ordered) - start
        best = literal(ordered[start])
        if len(best) > budget:
            raise ValueError('Limit too small for a single alternative plus required filters')
        size, upper = 1, remaining + 1
        while size + 1 < upper:
            probe = min(2 * size, remaining) if upper > remaining else (size + upper) // 2
            pattern = compress(ordered[start:start + probe])
            if len(pattern) > budget:
                upper = probe
            else:
                best, size = pattern, probe
        result.append(best)
        start += size
    return result


def pack(words, budget):
    """Prefer fewer searches, then shorter queries. Both orderings are lossless."""
    words = sorted(set(words))
    whole = compress(words)
    if budget is None or len(whole) <= budget:
        return [whole]
    by_prefix = _batches(words, budget)
    by_suffix = _batches(sorted(words, key=lambda word: word[::-1]), budget)
    return min(by_prefix, by_suffix, key=lambda b: (len(b), sum(map(len, b))))
