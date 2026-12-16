"""Registration policy for new Youngrim customer orders."""
import re
import unicodedata


# Names supplied in the instructions and spellings seen on source documents.
_MANAGER = re.compile(r'^\s*(이종흠|김원경|변소영|이종험|김문경|변도연)(?:\s*/\s*|\s+)(?=[가-힣A-Za-z0-9㈜(])')


_KAIROS = re.compile(r'(?<!\w)카이로스[0-9]*(?!\w)')


def kairos_customer(note):
    return bool(_KAIROS.search(unicodedata.normalize('NFKC', note or '')))


def excluded_manager(note):
    match = _MANAGER.match(unicodedata.normalize('NFKC', note or ''))
    return match.group(1) if match else None


def order_defaults():
    # Progress is a separate order-list control, verified after ERP assigns a voucher.
    return {
        'api_fields': {'EMP_CD': '002', 'WH_CD': '100', 'ADD_TXT_04_T': '매장'},
        'expected': {'전표 최초담당자': '김은선', '출하창고': '본사창고 (안양)',
                     '담당팀': '매장', '진행상태': 'Ai'},
    }
