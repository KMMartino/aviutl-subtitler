"""Commit and resume one assembled semantic repair round."""
import json
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .artifact_io import write_json_artifact
from .editorial_context_recovery import request_identity

Json = dict[str, Any]
Pair = dict[str, Json]
JOURNAL_VERSION = 2


def read(path: Path) -> Json:
    return json.loads(path.read_text(encoding='utf-8'))


def owner_path(root: Path, index: int) -> Path:
    return root/'local'/f'{index:03}'


def owner_pair(root: Path, index: int) -> Pair:
    folder = owner_path(root, index)
    return dict(packet=read(folder/'packet.json'), plan=read(folder/'validated.json'))


def bind(pair: Pair) -> dict[str, str]:
    return {key: request_identity(value) for key, value in pair.items()}


class RepairExhausted(Exception):
    """A repair spent its correction budget or repeated a fully bound blocker."""

    def __init__(self, message: str, *, attempts: int = 3, fenced_binding: str | None = None):
        super().__init__(message)
        self.attempts = attempts
        self.fenced_binding = fenced_binding


@dataclass(frozen=True)
class PreparedProposal:
    binding: str
    prefetch: Callable[[], Json]
    apply: Callable[[Json | None], dict[int, Pair]]


class RepairRound:
    """The journal owns committed replacements; live owner files are projections."""

    def __init__(self, root: Path, path: Path):
        self.root = root
        self.path = path
        self.state = read(path)
        if self.state.get('version') != JOURNAL_VERSION:
            raise ValueError('Unsupported semantic repair journal version')

    @classmethod
    def create(cls, root: Path, path: Path, owners: dict[int, Pair], groups: list[Json],
               *, origin: Json | None = None) -> 'RepairRound':
        expected = {str(index): bind(pair) for index, pair in owners.items()}
        write_json_artifact(path, dict(version=JOURNAL_VERSION, origin=origin, groups=groups,
                                      cursor=0, expected=expected, draft={}, pending={}))
        return cls(root, path)

    def verify(self, *, verify_roster: bool = True) -> None:
        expected, pending = self.state['expected'], self.state['pending']
        if verify_roster:
            available = {str(int(path.parent.name)) for path in self.root.glob('local/*/validated.json')}
            if available != set(expected):
                raise ValueError('Semantic repair owner roster changed')
        for index in expected if verify_roster else pending:
            before = expected[index]
            observed = bind(owner_pair(self.root, int(index)))
            after = bind(pending[index]) if index in pending else before
            if any(observed[key] not in (before[key], after[key]) for key in before):
                raise ValueError(f'Semantic repair owner {index} changed outside the recorded generation')

    def save(self, **changes: Any) -> None:
        state = dict(self.state, **changes)
        write_json_artifact(self.path, state)
        self.state = state

    def stage(self, replacements: dict[int, Pair], *, next_cursor: int) -> None:
        self.save(cursor=next_cursor, draft={}, pending={str(i): pair for i, pair in replacements.items()})

    def drafts(self) -> dict[int, Pair]:
        return {int(i): deepcopy(pair) for i, pair in self.state['draft'].items()}

    def reconcile(self, *, verify_roster: bool = True) -> None:
        self.verify(verify_roster=verify_roster)
        expected, pending = dict(self.state['expected']), self.state['pending']
        if pending:
            for index, pair in pending.items():
                folder = owner_path(self.root, int(index))
                actual = owner_pair(self.root, int(index))
                for key, name in [('packet', 'packet.json'), ('plan', 'validated.json')]:
                    if actual[key] != pair[key]:
                        write_json_artifact(folder/name, pair[key])
                expected[index] = bind(pair)
            self.save(pending={}, expected=expected)

    def execute(self, repair: Callable[[Json], dict[int, Pair]] | None,
                context: Callable[[int, Pair], Pair], delivery: Callable[[int, Pair], Pair],
                *, validate: Callable[[Json, dict[int, Pair]], None] | None = None,
                prepare_proposal: Callable[[Json], PreparedProposal] | None = None) -> None:
        self.reconcile()
        with ExitStack() as cleanup:
            pool = ThreadPoolExecutor(max_workers=2) if prepare_proposal is not None else None
            if pool is not None:
                cleanup.callback(pool.shutdown, cancel_futures=True)
            prefetches: dict[int, tuple[str, Future[Json]]] = {}
            for cursor, step in enumerate(self.steps(), self.state["cursor"]):
                if cursor < self.state["cursor"]:
                    continue
                group_index = step['group']
                if pool is not None and prepare_proposal is not None:
                    self._prefetch(pool, prefetches, group_index, prepare_proposal)
                group = self.state['groups'][group_index]
                if step['kind'] == 'selection':
                    # Surface worker failures in group order, even for a stale prefetch.
                    prefetched = prefetches.pop(group_index, None)
                    result = prefetched[1].result() if prefetched is not None else None
                    try:
                        if prepare_proposal is None:
                            assert repair is not None
                            replacements = repair(group)
                        else:
                            prepared = prepare_proposal(group)
                            matches = prefetched is not None and prefetched[0] == prepared.binding
                            replacements = prepared.apply(result if matches else None)
                    except RepairExhausted as error:
                        groups = list(self.state['groups'])
                        deferred = dict(severity='advisory', attempts=error.attempts, reason=str(error))
                        if error.fenced_binding is not None:
                            deferred['fenced_binding'] = error.fenced_binding
                        groups[step['group']] = dict(group, deferred_repair=deferred)
                        self.save(groups=groups, cursor=cursor + sum(s['group'] == step['group'] for s in self.steps()))
                        continue
                    if set(replacements) != set(group['owners']):
                        raise ValueError('Semantic repair did not return every scheduled owner')
                else:
                    index = step['owner']
                    pair = self.drafts()[index]
                    if step['kind'] == 'context':
                        checked = context(index, pair) if pair['plan']['continuation_status'] != 'sufficient_context' else pair
                    else:
                        sections = pair['plan'].get('sections', [])
                        if sections and all(s['treatment'] == 'remove' for s in sections):
                            from .editorial_boundary_compile import stamp_joins
                            stamp_joins(pair['packet'], pair['plan'], ready=True)
                            checked = pair
                        else:
                            checked = delivery(index, pair)
                    replacements = {index: checked}
                drafts = self.drafts()
                drafts.update(replacements)
                next_cursor = cursor + 1
                remaining = self.steps()[1:]
                if remaining and remaining[0]['group'] == step['group']:
                    self.save(cursor=next_cursor, draft={str(i): pair for i, pair in drafts.items()})
                else:
                    if validate is not None:
                        try:
                            validate(group, drafts)
                        except RepairExhausted as error:
                            groups = list(self.state['groups'])
                            deferred = dict(severity='advisory', attempts=error.attempts, reason=str(error))
                            if error.fenced_binding is not None:
                                deferred['fenced_binding'] = error.fenced_binding
                            groups[step['group']] = dict(group, deferred_repair=deferred)
                            self.save(groups=groups, cursor=next_cursor, draft={})
                            continue
                    self.stage(drafts, next_cursor=next_cursor)
                    self.reconcile(verify_roster=False)

    def _prefetch(self, pool: ThreadPoolExecutor, pending: dict[int, tuple[str, Future[Json]]],
                  current: int, prepare: Callable[[Json], PreparedProposal]) -> None:
        if len(pending) >= 2:
            return
        groups = self.state['groups']
        earlier = set(groups[current]['owners'])
        for index in range(current + 1, len(groups)):
            footprint = set(groups[index]['owners'])
            if index not in pending and earlier.isdisjoint(footprint):
                try:
                    proposal = prepare(groups[index])
                except Exception as error:
                    failed: Future[Json] = Future()
                    failed.set_exception(error)
                    pending[index] = '', failed
                else:
                    pending[index] = proposal.binding, pool.submit(proposal.prefetch)
                if len(pending) == 2:
                    break
            earlier.update(footprint)

    def steps(self) -> list[Json]:
        steps: list[Json] = []
        for group_index, group in enumerate(self.state['groups']):
            steps.append(dict(group=group_index, kind='selection'))
            for index in group['owners']:
                steps.extend(dict(group=group_index, owner=index, kind=kind)
                             for kind in ('context', 'delivery'))
        return steps[self.state['cursor']:]

