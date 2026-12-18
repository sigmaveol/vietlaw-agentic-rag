"""Tách, gỡ và gắn nhãn trích dẫn [chunk_id] trong câu trả lời (bước verify, spec mục 5)."""
from difflib import SequenceMatcher
import re

CITE_RE = re.compile(r"[ \t]*\[([^\[\]]+)\]")

# Khớp mã cổ điển (BLDS2015_Dieu357_Khoan1), Điều bổ sung (LDN2020_Dieu50A), cấp Điểm (..._Khoan1_DiemA, ..._Diemđ)
# và mã văn bản nhiều phần (ND145_2020_NDCP_Dieu14_Khoan2); từ chối fixed0, mã thiếu chữ cái ở law_id và lặp _Dieu.
_LAW_SEG = r"(?!(?i:dieu|khoan|diem)\d)[A-Za-z0-9]+"
_LAW_ALPHA_SEG = r"(?!(?i:dieu|khoan|diem)\d)[0-9]*[A-Za-z][A-Za-z0-9]*"
ID_RE = re.compile(
    rf"(?<![\w-])(?:{_LAW_SEG}[_-])*{_LAW_ALPHA_SEG}(?:[_-]{_LAW_SEG})*"
    r"_(?i:Dieu)\d+[^\W\d_]*(?i:(?:_Khoan[^\W_]+)?(?:_Diem[^\W_]+)?)(?![\w-])"
)

NO_BASIS = "(chưa có căn cứ)"
_SEP_RE = re.compile(r"[,;\s]+")
_CLAUSE_SEP_RE = re.compile(r"\s*[,;]\s*")
_POINT_SUFFIX_RE = re.compile(r"(?i)_Diem[^\W_]+$")
_SUB_SUFFIX_RE = re.compile(r"(?i)(?:_Khoan[^\W_]+)?(?:_Diem[^\W_]+)?$")

# Không cắt câu sau các chữ viết tắt pháp lý / học hàm thông dụng có dấu chấm.
_ABBR_LOOKBEHIND = "".join(
    f"(?<!{re.escape(abbr)})"
    for abbr in ("Tp.", "TP.", "Đ.", "ThS.", "TS.", "PGS.", "GS.", "Stt.", "STT.", "NĐ-CP.")
)
_SPLIT_RE = re.compile(rf"((?<=[.!?]){_ABBR_LOOKBEHIND}\s+|\n+)")
_END_RE = re.compile(r"([.!?]*)$")


def _ids(inner):
    return [t for t in _SEP_RE.split(inner.strip()) if ID_RE.fullmatch(t)]


def cited_ids(text):
    """Mã trích dẫn trong `text` theo thứ tự xuất hiện, không trùng; ngoặc không chứa mã (vd [1]) bị bỏ qua."""
    return list(dict.fromkeys(cid for m in CITE_RE.finditer(text) for cid in _ids(m.group(1))))


def _clean_bracket_clause(clause, bad):
    """Gỡ các token mã nằm trong `bad` khỏi một vế trong ngoặc vuông, giữ nguyên phần chữ thường còn lại."""
    tokens = clause.split()
    kept = [t for t in tokens if not (ID_RE.fullmatch(t) and t in bad)]
    if len(kept) == len(tokens):
        return clause
    return " ".join(kept).rstrip(":-–").strip()


def drop_citations(text, bad):
    """Gỡ các mã thuộc tập `bad` khỏi `text`; bảo toàn chữ thường đi kèm trong ngoặc, rỗng hẳn mới gỡ cả ngoặc."""
    bad_set = set(bad)
    if not bad_set:
        return text

    def fix(m):
        inner = m.group(1)
        ids = _ids(inner)
        if not any(cid in bad_set for cid in ids):
            return m.group(0)  # không có mã xấu để gỡ (kể cả ngoặc thường như [1])
        parts = [_clean_bracket_clause(c, bad_set) for c in _CLAUSE_SEP_RE.split(inner.strip())]
        parts = [p for p in parts if p]
        if not parts:
            return ""
        lead = m.group(0)[: m.group(0).index("[")] or (" " if m.start() > 0 else "")
        return f"{lead}[{', '.join(parts)}]"

    return CITE_RE.sub(fix, text)


def _resolve_known_id(cid, known, by_upper):
    """Rút gọn mã Điểm/Khoản về Khoản hoặc Điều tương ứng khi `known` chỉ chứa chunk cấp cao hơn."""
    if cid in known:
        return cid
    if cid.upper() in by_upper:
        return by_upper[cid.upper()]
    clause_id = _POINT_SUFFIX_RE.sub("", cid)
    if clause_id != cid:
        if clause_id in known:
            return clause_id
        if clause_id.upper() in by_upper:
            return by_upper[clause_id.upper()]
    art_id = _SUB_SUFFIX_RE.sub("", cid)
    if art_id in known:
        return art_id
    if art_id.upper() in by_upper:
        return by_upper[art_id.upper()]
    return cid


def normalize_ids(text, known):
    """Đổi mã cấp Điểm/Khoản về mã cấp Khoản/Điều khi ngữ cảnh chỉ có đoạn cấp cao hơn (vd câu direct dùng get_article).

    Args:
        text: câu trả lời.
        known: tập hoặc dict có chunk_id làm khóa.
    """
    by_upper = {k.upper(): k for k in known if isinstance(k, str)}

    def fix(m):
        inner = m.group(1)
        orig_ids = _ids(inner)
        if not orig_ids:
            return m.group(0)
        resolved_ids = [_resolve_known_id(cid, known, by_upper) for cid in orig_ids]
        if resolved_ids == orig_ids:
            return m.group(0)
        parts = []
        for clause in _CLAUSE_SEP_RE.split(inner.strip()):
            if not clause:
                continue
            tokens = [_resolve_known_id(t, known, by_upper) if ID_RE.fullmatch(t) else t for t in clause.split()]
            rebuilt = " ".join(dict.fromkeys(tokens)) if all(ID_RE.fullmatch(t) for t in tokens) else " ".join(tokens)
            if rebuilt not in parts:
                parts.append(rebuilt)
        lead = m.group(0)[: m.group(0).index("[")] or (" " if m.start() > 0 else "")
        return f"{lead}[{', '.join(parts)}]"

    return CITE_RE.sub(fix, text)


def strip_unknown(text, known):
    """verify(a): gỡ mã không có trong ngữ cảnh.

    Args:
        text: câu trả lời.
        known: tập hoặc dict có chunk_id làm khóa (các đoạn đã đưa vào ngữ cảnh).

    Returns:
        (văn bản đã gỡ, danh sách mã đã gỡ).
    """
    removed = [cid for cid in cited_ids(text) if cid not in known]
    return drop_citations(text, set(removed)), removed


def sentences(text):
    """Tách câu giữ nguyên khoảng trắng: phần tử chẵn là câu, phần tử lẻ là phần phân cách; ''.join(...) == text."""
    return _SPLIT_RE.split(text)


def cited_sentences(text):
    """Danh sách (chỉ số trong sentences(text), câu, các mã) cho những câu có trích dẫn."""
    parts = sentences(text)
    return [(i, parts[i], cited_ids(parts[i])) for i in range(0, len(parts), 2) if cited_ids(parts[i])]


def drop_pairs(text, verdicts):
    """Gỡ các cặp mà bước kiểm chứng LLM cho là không được hỗ trợ.

    Args:
        text: câu trả lời.
        verdicts: {chỉ số câu trong sentences(text): tập mã cần gỡ khỏi câu đó}.
    """
    return "".join(drop_citations(p, verdicts[i]) if i in verdicts else p for i, p in enumerate(sentences(text)))


def _skeleton(sentence):
    return " ".join(drop_citations(sentence, set(cited_ids(sentence))).split())


def lost_sentences(before, after):
    """Chỉ số (trong sentences(after)) của các câu có trích dẫn trong `before` nhưng không còn mã nào trong `after`."""
    old, new = sentences(before), sentences(after)
    if len(old) == len(new):
        return [i for i in range(0, len(old), 2) if cited_ids(old[i]) and not cited_ids(new[i])]
    old_s = [(i, old[i], _skeleton(old[i])) for i in range(0, len(old), 2)]
    new_s = [(j, new[j], _skeleton(new[j])) for j in range(0, len(new), 2)]
    matcher = SequenceMatcher(None, [x[2] for x in old_s], [x[2] for x in new_s], autojunk=False)
    lost = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for (_, o_txt, o_skel), (new_idx, n_txt, n_skel) in zip(old_s[i1:i2], new_s[j1:j2]):
                if o_skel and n_skel and cited_ids(o_txt) and not cited_ids(n_txt):
                    lost.append(new_idx)
    return lost


def label_sentences(text, indices):
    """Gắn NO_BASIS vào cuối các câu có chỉ số trong `indices`, đặt trước dấu kết câu."""
    marked = set(indices)
    return "".join(_END_RE.sub(lambda m: f" {NO_BASIS}{m.group(1)}", p.rstrip(), count=1) if i in marked else p
                   for i, p in enumerate(sentences(text)))
