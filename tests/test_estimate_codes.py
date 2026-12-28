from unittest.mock import Mock

from google_sheet_hub import GoogleSheetHub, erp_code_length, shorten_estimate_code


LONG = "YX450-5A3C10811602280N"


def estimate(code, name="슬림3연동"):
    return [""] * 14 + [code, name, "1"] + [""] * 5


def test_code_boundary_and_dimensions():
    for code in ["", "YX" + "가" * 9, "YX450-1BD1458902070N"]:
        assert shorten_estimate_code(code) == code
    assert shorten_estimate_code("YX450-5BD14510002070N") == "YX4505BD14510002070N"
    assert shorten_estimate_code(LONG) == "X4505A3C10811602280N"
    assert shorten_estimate_code(LONG[:-1] + "Y") == "X4505A3C10811602280Y"
    assert shorten_estimate_code(LONG.replace("-5", "-6")) == "X4506A3C10811602280N"
    assert shorten_estimate_code("YX450-5A3C110811602280N") == "X4505A3110811602280N"
    assert erp_code_length(shorten_estimate_code("Y" + "가" * 20)) == 20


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


def test_missing_code_reuses_catalog_without_changing_original():
    from orders.product_codes import resolve_codes
    from mac_orders import sheet_items
    line = dict(generated_code='', generated_name='영림 YDH-020 도어핸들',
                item='YDH-020 도어핸들', quantity='1', preview_unit_price=22500)
    catalog = [('(2)700영YDH020', '[영림] YDH-020 도어핸들')]
    quote, = resolve_codes([dict(lines=[line])], catalog)
    item, = sheet_items(quote, {}, set())
    assert item[:2] == catalog[0]
    assert 'final_code' not in line and not line['generated_code']


def test_fallback_is_stable_and_checks_existing_codes():
    from orders.product_codes import resolve_codes
    line = dict(color='영림194 PS160', item='분리형 발포문틀 175바 스토퍼 돌출10(PS,PW)',
                spec='144*/', generated_name='영림194PS160 분리형 발포 175바 스토퍼 돌출10 144*')
    quotes = [dict(lines=[line, line])]
    first = resolve_codes(quotes, [])[0]['lines'][0]['final_code']
    assert first.startswith('Y194') and first.endswith('144') and len(first) <= 20
    a, b = resolve_codes(quotes, [(first, '다른 규격')])[0]['lines']
    assert a['final_code'] == b['final_code'] != first
    assert erp_code_length(a['final_code']) <= 20


def test_pack_candidate_does_not_authorize_unit_conversion():
    import pytest
    from orders.product_codes import resolve_codes
    from mac_orders import sheet_items
    line = dict(generated_name='영림 슬림 이지히든경첩', quantity='4.0', note='모르종각 2조')
    catalog = [('A', '영림 슬림이지히든경첩 [1조=2P]'), ('B', '영림 슬림이지히든경첩 [1조=3P]')]
    quote, = resolve_codes([dict(lines=[line])], catalog)
    assert quote['lines'][0]['final_code'] == 'A'
    with pytest.raises(ValueError, match='수량 단위'):
        sheet_items(quote, {}, set())


def test_korean_erp_width_for_sheet_and_mac():
    from orders.product_codes import resolve_codes
    for size, spec, width in [('175', '144', 24), ('110', '79', 23)]:
        raw = f'Y194BSD{size}바스토퍼D10{spec}'
        expected = f'Y194BSD{size}STPD10{spec}'
        assert erp_code_length(raw) == width
        assert shorten_estimate_code(raw) == expected
        assert erp_code_length(expected) <= 20
        line = dict(color='영림194 PS160', item=f'분리형 발포문틀 {size}바 스토퍼 돌출10(PS,PW)',
                    spec=spec+'*/', generated_name='스토퍼'+size)
        assert resolve_codes([dict(lines=[line])], [])[0]['lines'][0]['final_code'] == expected
    line = dict(color='영림194 PS160', item='특별한긴한글품목입니다', spec='144*/', generated_name='가')
    first = resolve_codes([dict(lines=[line])], [])[0]['lines'][0]['final_code']
    other = resolve_codes([dict(lines=[line])], [(first,'나')])[0]['lines'][0]['final_code']
    assert other and other != first and erp_code_length(other) <= 20


def test_windows_routes_short_looking_overflow_through_alias_check():
    hub = GoogleSheetHub()
    hub._alias_conflicts = Mock(return_value=set())
    raw = 'Y194BSD110바스토퍼D1079'
    mapped, review = hub._split_upload_rows('estimate', [estimate(raw)], 'sample')
    assert mapped == [estimate('Y194BSD110STPD1079')] and not review
    hub._alias_conflicts.assert_called_once()


def test_mac_blocks_unshortened_korean_fallback():
    import pytest
    from mac_orders import sheet_items
    with pytest.raises(ValueError, match='보완 품목코드'):
        sheet_items({'lines': [dict(final_code='Y194BSD175바스토퍼D10144', generated_name='스토퍼')]}, {}, set())


def test_frame_projection_and_legacy_intake():
    import pytest
    from local_file_processor import generate_product_code, frame_projection_code
    from orders.product_codes import resolve_codes
    from mac_orders import sheet_items, compare_name
    for size, prefix in [('210', ''), ('195', 'PVC')]:
        old = 'Y169프레임' + size
        item = prefix + '프레임몰딩' + size
        for depth in ['', '10', '15', '20']:
            model = item + (' 돌출 ' + depth if depth else '') + '(PS,PW)'
            code = old + ('D' + depth if depth else '')
            assert generate_product_code('영림169 PS130', model, '178*/', '', 'Y') == code
            assert frame_projection_code(code, model) == code
            assert erp_code_length(code) <= 20
        line = dict(item=item+'돌출10(PS,PW)', generated_name=item+'돌출10', generated_code=old,
                    quantity='3', preview_unit_price=11300)
        order, = resolve_codes([dict(lines=[line])], [])
        assert order['lines'][0]['final_code'] == old+'D10'
        known = {old: {compare_name(line['generated_name']), '다른규격'}}
        assert sheet_items(order, known, set())[0][0] == old+'D10'
        assert line['generated_code'] == old
        with pytest.raises(ValueError):
            sheet_items(order, {}, set())
        with pytest.raises(ValueError):
            sheet_items(order, dict(known, **{old+'D10': {'다른규격'}}), set())
