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
