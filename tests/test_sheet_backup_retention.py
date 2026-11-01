import datetime
import unittest
from unittest.mock import Mock

from google_sheet_hub import GoogleSheetHub


class BackupRetentionTests(unittest.TestCase):
    def make_hub(self, dates):
        hub = GoogleSheetHub()
        hub._spreadsheet = Mock()
        sheets = {}
        for sheet_id, name in enumerate((hub.SHEET3_NAME, hub.SHEET4_NAME)):
            sheet = Mock(id=sheet_id)
            sheet.get.return_value = [['completed_at']] + dates
            sheets[name] = sheet
        hub._worksheet = Mock(side_effect=sheets.__getitem__)
        return hub

    def test_only_old_rows_deleted_and_today_and_unknown_preserved(self):
        today = datetime.date.today()
        yesterday = today - datetime.timedelta(days=1)
        hub = self.make_hub([[yesterday.isoformat()], [today.isoformat()],
                             [yesterday.isoformat()], ['unknown'], []])
        hub.prune_old_backups()
        requests = hub._spreadsheet.batch_update.call_args.args[0]['requests']
        self.assertEqual(len(requests), 4)
        self.assertEqual([(item['deleteDimension']['range']['startIndex'],
                           item['deleteDimension']['range']['endIndex'])
                          for item in requests], [(3, 4), (1, 2)] * 2)
        hub.prune_old_backups()
        hub._spreadsheet.batch_update.assert_called_once()

    def test_all_old_rows_keep_header(self):
        hub = self.make_hub([['2020-01-01T06:00:00']] * 3)
        hub.prune_old_backups()
        request = hub._spreadsheet.batch_update.call_args.args[0]['requests'][0]
        self.assertEqual(request['deleteDimension']['range']['startIndex'], 1)
        self.assertEqual(request['deleteDimension']['range']['endIndex'], 4)

    def test_failure_retries_without_marking_day_complete(self):
        hub = self.make_hub([['2020-01-01']])
        hub._spreadsheet.batch_update.side_effect = RuntimeError('network')
        with self.assertRaises(RuntimeError):
            hub.prune_old_backups()
        self.assertIsNone(hub._backup_retention_date)

    def test_current_day_requires_no_mutation(self):
        hub = self.make_hub([[datetime.date.today().isoformat()]])
        hub.prune_old_backups()
        hub._spreadsheet.batch_update.assert_not_called()

    def test_google_formatted_single_digit_hour(self):
        hub = self.make_hub([['2020-01-01 7:13:51']])
        hub.prune_old_backups()
        hub._spreadsheet.batch_update.assert_called_once()

    def test_header_only_sheet(self):
        hub = self.make_hub([])
        hub.prune_old_backups()
        hub._spreadsheet.batch_update.assert_not_called()
        hub._worksheet('Sheet3').get.assert_called_once_with(
            'A:A', value_render_option='FORMATTED_VALUE')
