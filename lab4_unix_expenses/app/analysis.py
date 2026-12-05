import csv
import io
import re
from collections import defaultdict
from decimal import Decimal

AMOUNT = re.compile(r'[0-9]{1,10}(?:[.,][0-9]{1,2})?')


def analyze(text):
    delimiter = ';' if ';' in text.partition('\n')[0] else ','
    rows = csv.reader(io.StringIO(text.lstrip('\ufeff'), newline=''),
                      delimiter=delimiter, strict=True)
    try:
        if [name.strip().lower() for name in next(rows, [])] != ['category', 'amount']:
            raise ValueError('Expected CSV header category,amount')
        categories = defaultdict(Decimal)
        count = 0
        for row in rows:
            if not row or not any(field.strip() for field in row):
                continue
            if len(row) != 2:
                raise ValueError(f'Line {rows.line_num}: expected two columns')
            category, amount = (field.strip() for field in row)
            if not category or len(category) > 100 or not AMOUNT.fullmatch(amount):
                raise ValueError(f'Line {rows.line_num}: invalid category or amount')
            categories[category] += Decimal(amount.replace(',', '.'))
            count += 1
    except csv.Error as error:
        raise ValueError(f'Invalid CSV near line {rows.line_num}: {error}') from error

    if count == 0:
        raise ValueError('CSV contains no expenses')
    return {
        'row_count': count,
        'total': format(sum(categories.values()), '.2f'),
        'categories': {name: format(value, '.2f')
                       for name, value in sorted(categories.items())},
    }
