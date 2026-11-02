import datetime
import unittest
from unittest.mock import Mock

from google_sheet_hub import GoogleSheetHub


class BackupRetentionTests(unittest.TestCase):
    def test_cleanup_failure_precedes_staging_writes(self):
        hub = GoogleSheetHub()
        hub.connect = Mock()
        hub.prune_old_backups = Mock(side_effect=RuntimeError('cleanup failed'))
        hub.get_status = Mock()
        hub._write_sheet1_rows = Mock()
        with self.assertRaises(RuntimeError):
            hub.stage_and_copy('estimate', [], ['batch'])
        hub.get_status.assert_not_called()
        hub._write_sheet1_rows.assert_not_called()

    def test_completion_does_not_expire_staged_batch_metadata(self):
        hub = GoogleSheetHub()
        hub.connect = Mock()
        hub.prune_old_backups = Mock()
        hub.get_status = Mock(side_effect=AssertionError('Would expire batch'))
        hub._sheet1_meta = Mock(return_value={'file_names': 'batch', 'doc_type': 'estimate'})
        hub._sheet1_data_rows = Mock(return_value=[['source']])
        hub._sheet2_data_rows = Mock(return_value=[])
        hub._worksheet = Mock(return_value=Mock())
        hub._write_sheet1_meta = Mock()
        result = hub.complete()
        self.assertEqual(result['sheet1_backup_count'], 1)
        hub.get_status.assert_not_called()

    def test_frozen_header_keeps_one_non_frozen_row(self):
        hub = self.make_hub([['2020-01-01']] * 3)
        def validate(payload):
            counts = {0: 4, 1: 4}
            for request in payload['requests']:
                if 'appendDimension' in request:
                    addition = request['appendDimension']
                    counts[addition['sheetId']] += addition['length']
                elif 'deleteDimension' in request:
                    deletion = request['deleteDimension']['range']
                    counts[deletion['sheetId']] -= deletion['endIndex'] - deletion['startIndex']
                    self.assertGreater(counts[deletion['sheetId']], 1,
                                       'Cannot delete all non-frozen rows')
        hub._spreadsheet.batch_update.side_effect = validate
        hub.prune_old_backups()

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
        requests = [item for item in requests if 'repeatCell' in item]
        self.assertEqual(len(requests), 4)
        self.assertEqual([(item['repeatCell']['range']['startRowIndex'],
                           item['repeatCell']['range']['endRowIndex'])
                          for item in requests], [(3, 4), (1, 2)] * 2)
        hub.prune_old_backups()
        hub._spreadsheet.batch_update.assert_called_once()

    def test_all_old_rows_keep_header(self):
        hub = self.make_hub([['2020-01-01T06:00:00']] * 3)
        hub.prune_old_backups()
        request = hub._spreadsheet.batch_update.call_args.args[0]['requests'][1]
        self.assertEqual(request['deleteDimension']['range']['startIndex'], 1)
        self.assertEqual(request['deleteDimension']['range']['endIndex'], 3)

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
