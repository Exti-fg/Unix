import argparse
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def request(url, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload else None
    req = Request(url, data=data, headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=25) as response:
        return json.load(response)


def run_batch(base_url, files):
    batch = request(base_url + '/api/batches', {'files': files})
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        report = request(base_url + batch['status_url'])
        if report['complete']:
            return report
        time.sleep(0.25)
    raise ValueError(f"Batch {batch['batch_id']} did not finish within 60 seconds")


def samples():
    return [{
        'name': f'expenses-{index:02}.csv',
        'csv_text': (
            'category,amount\n'
            f'Продукты,{100 + index}.25\n'
            'Транспорт,45.50\n'
            'Продукты,25.25\n'
        ),
    } for index in range(1, 13)]


def business_results(report):
    return [{k: row[k] for k in ('index', 'name', 'row_count', 'total', 'categories')}
            for row in report['results']]


def main():
    parser = argparse.ArgumentParser(description='Отправить CSV и проверить итоги')
    parser.add_argument('files', nargs='*', type=Path, help='CSV в UTF-8')
    parser.add_argument('--url', default='http://127.0.0.1:8084')
    parser.add_argument('--expect-workers', type=int)
    parser.add_argument('--save', type=Path, help='Сохранить результат в JSON')
    parser.add_argument('--compare', type=Path, help='Сверить суммы с предыдущим запуском')
    args = parser.parse_args()

    files = [{'name': path.name, 'csv_text': path.read_text(encoding='utf-8-sig')}
             for path in args.files] if args.files else samples()
    report = run_batch(args.url.rstrip('/'), files)
    for row, file in zip(report['results'], files, strict=True):
        if row['status'] != 'ok':
            raise ValueError(f"{row['name']}: {row.get('error', row['status'])}")
        print(f"{row['name']} | worker={row['worker']} | "
              f"partition={row['partition']} | total={row['total']}")
        if row['name'] != file['name']:
            raise ValueError('Unexpected order of results')
        if not args.files:
            number = row['index'] + 1
            expected = {'Продукты': f'{125 + number}.50', 'Транспорт': '45.50'}
            if row['categories'] != expected or row['total'] != f'{171 + number}.00' or row['row_count'] != 3:
                raise ValueError(f"Unexpected totals for {row['name']}")
        else:
            for category, subtotal in row['categories'].items():
                print(f'  {category}: {subtotal}')
    workers = report['tasks_per_worker']
    print(f"Заданий по работникам: {workers}")
    print(f"Общее время обработки: {report['elapsed_seconds']:.3f} с")
    if args.expect_workers is not None and len(workers) != args.expect_workers:
        raise ValueError(f'Expected {args.expect_workers} workers, observed {len(workers)}')
    if args.compare:
        baseline = json.loads(args.compare.read_text(encoding='utf-8'))
        if business_results(baseline) != business_results(report):
            raise ValueError('Totals differ from baseline')
        print('Суммы и количество строк совпали с предыдущим запуском.')
        if report['elapsed_seconds'] > 0:
            print(f"Отношение времени T1/Tn: {baseline['elapsed_seconds'] / report['elapsed_seconds']:.2f}")
    if args.save:
        args.save.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'PASS: {len(files)} tasks, {len(workers)} workers')


if __name__ == '__main__':
    try:
        main()
    except HTTPError as error:
        raise SystemExit(f'HTTP {error.code}: {error.read().decode("utf-8", errors="replace")}')
    except (URLError, OSError, ValueError) as error:
        raise SystemExit(str(error))
