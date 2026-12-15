"""Read the intake sheet and print customer order previews as JSON."""
import argparse
import json
from pathlib import Path

from orders.customers import from_lookup
from orders.intake import preview_rows


def main():
    parser = argparse.ArgumentParser(description='영림 견적 거래처별 주문 미리보기')
    parser.add_argument('--customers', required=True, help='거래처 lookup JSON 경로')
    parser.add_argument('--rows', help='접수 시트 A:D 행을 담은 JSON 파일. 생략하면 시트에서 읽음')
    parser.add_argument('--spreadsheet-id', help='조회할 스프레드시트 ID. 생략하면 환경 설정 사용')
    args = parser.parse_args()
    customers = from_lookup(json.loads(Path(args.customers).read_text(encoding='utf-8')))
    if args.rows:
        rows = json.loads(Path(args.rows).read_text(encoding='utf-8'))
    else:
        import gspread
        from google_sheet_hub import GoogleSheetHub
        hub = GoogleSheetHub(args.spreadsheet_id)
        client = gspread.authorize(hub._get_credentials())
        rows = client.open_by_key(hub.spreadsheet_id).worksheet('견적접수').get('A:D')
    print(json.dumps(preview_rows(rows, customers), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
