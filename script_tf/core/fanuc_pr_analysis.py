"""Reachability, FANUC position-register types, and proven zero rotation."""
from dataclasses import dataclass
import re

from core.fanuc_source import NUM


@dataclass(frozen=True)
class PRFact:
    kind: str
    zero_rotation: tuple[bool, ...]


def point_fact(point):
    return PRFact(point.kind, tuple(v == 0 for v in point.values[3:])) if point else None


def analyze_pr(rows, parsed, points, labels):
    ids = {g[0] for k, g in parsed if k in {'assign', 'component'}}
    ids.update(m[1] for _, _, text in rows for m in re.finditer(r'PR\[(\d+)', text))
    empty = {key: frozenset({None}) for key in ids}
    ids.update({'@tool', '@frame'})
    empty.update({'@tool': frozenset({'unknown'}), '@frame': frozenset({'unknown'})})
    incoming = [None for _ in rows]
    if not rows:
        return incoming
    incoming[0] = empty
    pending = [0]
    while pending:
        index = pending.pop()
        state = dict(incoming[index])
        kind, g = parsed[index]
        if kind == 'context':
            state['@tool' if g[0] == 'UTOOL_NUM' else '@frame'] = frozenset({g[1]})
        elif kind == 'assign':
            state[g[0]] = frozenset({point_fact(points.get(g[2]))}) if g[1] == 'P' else state[g[2]]
        elif kind == 'component':
            component = int(g[1])
            new = set()
            for fact in state[g[0]]:
                if fact is None or not 1 <= component <= 6:
                    new.add(None)
                else:
                    zeros = list(fact.zero_rotation)
                    if component >= 4:
                        zeros[component - 4] = bool(re.fullmatch(NUM, g[2]) and float(g[2]) == 0)
                    new.add(PRFact(fact.kind, tuple(zeros)))
            state[g[0]] = frozenset(new)
        elif kind == 'unsupported':
            # Unknown calls/flow may modify controller PR state.
            state = empty
        successors = [index + 1] if index + 1 < len(rows) else []
        if kind == 'end':
            successors = []
        elif kind in {'jump', 'if_jump'}:
            target = g[-1]
            destinations = labels.get(target, [])
            if len(destinations) == 1:
                successors = destinations + (successors if kind == 'if_jump' else [])
            else:
                # An unresolved jump must never establish initialization.
                state = empty
                successors = list(range(len(rows)))
        elif kind == 'unsupported' and re.search(r'\b(?:JMP|IF|FOR|WHILE|SELECT)\b', rows[index][2]):
            successors = list(range(len(rows)))
        for dest in successors:
            old = incoming[dest]
            merged = state if old is None else {key: old[key] | state[key] for key in ids}
            if old != merged:
                incoming[dest] = dict(merged)
                pending.append(dest)
    return incoming


def pr_type(facts):
    if facts is None:
        return None, ['TODO_UNREACHABLE']
    kinds = {f.kind for f in facts if f is not None}
    if len(kinds) > 1:
        return None, ['TODO_PR_TYPE_CONFLICT']
    if None in facts:
        return None, ['TODO_PR_PARTIAL_INIT' if kinds else 'TODO_MISSING_PR']
    return next(iter(kinds)), []


