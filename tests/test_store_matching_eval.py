import json
from pathlib import Path

from evaluate_store_matching import evaluate

FIXTURES = Path(__file__).resolve().parents[1] / 'evaluation'


def test_store_policy_regression_and_wrong_code_gate():
    snapshot = json.loads((FIXTURES/'store_snapshot.json').read_text())
    cases = json.loads((FIXTURES/'store_cases.json').read_text())
    assert evaluate(snapshot, cases)['passed']
    cases[0]['code'] = '002'
    result = evaluate(snapshot, cases)
    assert not result['passed']
    assert result['counts']['wrong_automatic'] == 1
    assert result['errors'][0]['id'] == 'official'


def test_shadow_replay_is_idempotent_and_keeps_changed_dictionary_results():
    import sqlite3
    from evaluation.shadow import replay
    snapshot = json.loads((FIXTURES/'store_snapshot.json').read_text())
    source = dict(file_key='fixture', source_sha256='v1', lines=[dict(no=1,note='예목'),dict(no=2,note='예시목재 특판')])
    db = sqlite3.connect(':memory:')
    with db:
        revision, total, added = replay(db,[source],snapshot['customers'],snapshot)
        assert (total, added) == (2,2)
        assert replay(db,[source],snapshot['customers'],snapshot) == (revision,2,0)
        assert set(db.execute('select category from decisions')) == {('보류 해소 후보',),('제외 검토',)}
        snapshot['aliases'] = []
        assert replay(db,[source],snapshot['customers'],snapshot)[0] != revision
        assert db.execute('select count(*) from decisions').fetchone()[0] == 4
