"""Registration policy for new Youngrim customer orders."""
import re
import unicodedata


# Names supplied in the instructions and spellings seen on source documents.
_ANYWHERE_MANAGER = re.compile(r'변소영|김원경|이종흠')
_MANAGER = re.compile(r'^\s*(이종험|김문경|변도연)(?:\s*/\s*|\s+)(?=[가-힣A-Za-z0-9㈜(])')


_KAIROS = re.compile(r'(?<!\w)카이로스[0-9]*(?!\w)')


def kairos_customer(note):
    return bool(_KAIROS.search(unicodedata.normalize('NFKC', note or '')))


def excluded_manager(note):
    text = unicodedata.normalize('NFKC', note or '')
    manager = _ANYWHERE_MANAGER.search(text)
    if manager:
        return manager.group()
    match = _MANAGER.match(text)
    return match.group(1) if match else None


def order_defaults():
    # Progress is a separate order-list control, verified after ERP assigns a voucher.
    return {
        'api_fields': {'EMP_CD': '002', 'WH_CD': '100', 'ADD_TXT_04_T': '매장'},
        'expected': {'전표 최초담당자': '김은선', '출하창고': '본사창고 (안양)',
                     '담당팀': '매장', '진행상태': 'Ai'},
    }


# Only accept standalone names or observed site prefixes. Avoid matching unrelated
# companies such as 공간디자인 or 오디인테리어 by their first two characters.
_STORE_SKIP = re.compile(
    r'^(유쾌(?=청)|카이(?=카페|목양사|자모실|예배실|초등부|수유실|청소)|슬로(?=벽|센)|'
    r'공간(?=죽)|이보크(?=전)|모르(?=종각)|신우(?=민락)|'
    r'(?:유쾌|카이|마음디자인|슬로|공간|이보크|모르|신우)\d*(?!\w))'
)


def store_exclusion(note):
    label = unicodedata.normalize('NFKC', note or '').strip()
    label = re.sub(r'^[가-힣]{3}\s*/\s*', '', label)
    if re.match(r'^대산\s*재고용(?!\w)', label):
        return '대산재고용 제외'
    if _STORE_SKIP.match(label):
        return '사용자 지정 매장 제외 업체'
    return ''
