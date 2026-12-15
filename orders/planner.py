"""Build a review-only grouping from one preserved estimate."""
from .customers import resolve


def group_estimate(quote, customers, aliases=None):
    orders = {}
    reviews = []
    for line in quote['lines']:
        result = resolve(line.get('note', ''), customers, aliases)
        if result['code'] is None:
            reviews.append(dict(no=line.get('no'), note=line.get('note', ''), reason=result['reason'], candidates=result['candidates']))
            continue
        code = result['code']
        orders.setdefault(code, dict(customer_code=code, customer=result['customer'], lines=[]))['lines'].append(dict(line))
    # An unidentified row can belong to any customer, so no group is ready.
    return dict(file_key=quote.get('file_key'), orders=list(orders.values()), reviews=reviews,
                status='확인필요' if reviews or not quote['lines'] else '미리보기')
