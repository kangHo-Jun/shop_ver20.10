from unittest.mock import Mock

from google_sheet_hub import GoogleSheetHub, shorten_estimate_code


LONG = "YX450-5A3C10811602280N"


def estimate(code, name="슬림3연동"):
    return [""] * 14 + [code, name, "1"] + [""] * 5


def test_code_boundary_and_dimensions():
    for code in ["", "Y" + "가" * 18, "YX450-1BD1458902070N"]:
        assert shorten_estimate_code(code) == code
    assert shorten_estimate_code("YX450-5BD14510002070N") == "YX4505BD14510002070N"
    assert shorten_estimate_code(LONG) == "X4505A3C10811602280N"
    assert shorten_estimate_code(LONG[:-1] + "Y") == "X4505A3C10811602280Y"
    assert shorten_estimate_code(LONG.replace("-5", "-6")) == "X4506A3C10811602280N"
    assert shorten_estimate_code("YX450-5A3C110811602280N") == "X4505A3110811602280N"
    assert len(shorten_estimate_code("Y" + "가" * 20)) == 20


def test_never_trim_dimension_digits_to_fit():
    rows = [estimate("Y123456789012345678901N")]
    assert GoogleSheetHub()._split_upload_rows("estimate", rows, "sample") == ([], rows)


def test_both_sheets_use_same_alias_and_keep_repeat_orders():
    hub = GoogleSheetHub()
    sheets = {name: Mock(row_count=1000) for name in ["Sheet1", "Sheet2", "Sheet10", "Sheet11"]}
    hub.prune_old_backups = Mock()
    hub._worksheet = sheets.__getitem__
    hub.connect = Mock()
    hub.get_status = Mock(return_value={"locked": False})
    hub._sheet1_meta = Mock(return_value={})
    hub._write_sheet1_meta = Mock()
    sheets["Sheet1"].get.return_value = []
    sheets["Sheet2"].get.return_value = [["슬림3연동", shorten_estimate_code(LONG)]]
    original = estimate(LONG)
    hub.stage_and_copy("estimate", [original, original], ["sample"])
    alias = shorten_estimate_code(LONG)
    assert sheets["Sheet1"].update.call_args.args[1] == [estimate(alias), estimate(alias)]
    assert sheets["Sheet2"].update.call_args.args[1] == [["슬림3연동", alias]]
    assert original[14] == LONG


def test_conflicting_alias_keeps_original_for_review():
    hub = GoogleSheetHub()
    hub._worksheet = Mock()
    hub._worksheet.return_value.get.side_effect = [
        [[shorten_estimate_code(LONG), "다른 품목"]], [], [], []
    ]
    rows = [estimate(LONG)]
    assert hub._split_upload_rows("estimate", rows, "sample") == ([], rows)
    rows.append(estimate(LONG.replace("-", "")))
    assert hub._split_upload_rows("estimate", rows, "sample") == ([], rows)
    assert hub._split_upload_rows("ledger", rows, "sample") == (rows, [])
