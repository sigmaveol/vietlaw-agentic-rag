from src.generation.citations import (NO_BASIS, cited_ids, cited_sentences, drop_citations, drop_pairs,
                                      label_sentences, lost_sentences, sentences, strip_unknown)

A, B, C = "BLDS2015_Dieu357_Khoan1", "BLDS2015_Dieu357_Khoan2", "BLLD2019_Dieu35"


def test_cited_ids_reads_single_and_grouped_brackets_in_order():
    assert cited_ids(f"Câu một [{A}]. Câu hai [{B}, {C}; {A}].") == [A, B, C]


def test_non_citation_brackets_are_ignored():
    assert cited_ids("Xem [1] và [ghi chú] [Điều 5].") == []


def test_sentences_round_trip_and_split_on_end_punct_and_newlines():
    text = f"Có [{A}]. Lãi do thỏa thuận [{B}]!\n- Ý phụ"
    parts = sentences(text)
    assert "".join(parts) == text
    assert parts[0::2] == [f"Có [{A}].", f"Lãi do thỏa thuận [{B}]!", "- Ý phụ"]


def test_drop_citations_removes_only_listed_ids_and_empty_brackets():
    assert drop_citations(f"X [{A}, {B}]. Y [{C}]. Z [1].", {B, C}) == f"X [{A}]. Y. Z [1]."


def test_strip_unknown_removes_ids_outside_context():
    text, removed = strip_unknown(f"X [{A}, BLDS2015_Dieu999]. Y [BLDS2015_Dieu1000].", {A})
    assert text == f"X [{A}]. Y."
    assert removed == ["BLDS2015_Dieu999", "BLDS2015_Dieu1000"]


def test_strip_unknown_accepts_dict_of_evidence():
    assert strip_unknown(f"X [{A}].", {A: {"chunk_id": A}}) == (f"X [{A}].", [])


def test_cited_sentences_lists_only_sentences_with_ids():
    text = f"Mở đầu. Có [{A}]. Không. Hai mã [{B}, {C}]."
    assert cited_sentences(text) == [(2, f"Có [{A}].", [A]), (6, f"Hai mã [{B}, {C}].", [B, C])]


def test_drop_pairs_only_touches_given_sentence():
    assert drop_pairs(f"Một [{A}]. Hai [{A}, {B}].", {2: {A}}) == f"Một [{A}]. Hai [{B}]."


def test_lost_sentences_finds_sentences_that_had_ids_and_lost_all():
    assert lost_sentences(f"A1 [{A}]. A2 [{A}, {B}]. A3.", f"A1. A2 [{B}]. A3.") == [0]


def test_label_sentences_appends_marker_before_final_punct():
    assert label_sentences("Một. Hai.", [2]) == f"Một. Hai {NO_BASIS}."
    assert label_sentences("Không dấu", [0]) == f"Không dấu {NO_BASIS}"


def test_normalize_ids_maps_clause_id_to_article_chunk_in_context():
    from src.generation.citations import normalize_ids
    text = f"Có [BLLD2019_Dieu35_Khoan1]. Khác [{A}]. Lạ [BLDS2015_Dieu999_Khoan2]."
    assert normalize_ids(text, {"BLLD2019_Dieu35", A}) == f"Có [BLLD2019_Dieu35]. Khác [{A}]. Lạ [BLDS2015_Dieu999_Khoan2]."


def test_id_re_supports_extended_legal_codes_and_rejects_invalid():
    from src.generation.citations import ID_RE
    from src.ui.web.components.chat_message import answer_markdown

    valid = [
        "BLDS2015_Dieu357_Khoan1",
        "LDN2020_Dieu50A",
        "LDN2020_Dieu50a_Khoan2_DiemB",
        "BLLD2019_Dieu5_Khoan1_Diemđ",
        "BLLD2019_Dieu5_DiemA",
        "ND145_2020_NDCP_Dieu14_Khoan2",
        "ND145_2020_NDCP_Dieu14_Khoan2_DiemC",
        "TT10_2020_TT-BLDTBXH_Dieu4_Khoan1",
    ]
    for code in valid:
        assert ID_RE.fullmatch(code), f"Phải khớp mã hợp lệ {code!r}"
        assert answer_markdown(f"Căn cứ [{code}].") == f"Căn cứ `[{code}]`."

    text = "Theo [LDN2020_Dieu50A] và [ND145_2020_NDCP_Dieu14_Khoan2_DiemA; BLLD2019_Dieu5_Diemđ]."
    assert cited_ids(text) == ["LDN2020_Dieu50A", "ND145_2020_NDCP_Dieu14_Khoan2_DiemA", "BLLD2019_Dieu5_Diemđ"]

    invalid = [
        "BLDS2015_fixed0",
        "12345_Dieu1",
        "BLDS2015_Dieu10_Dieu20",
        "BLDS2015_DieuABC",
        "BLDS2015_Dieu357_Khoan",
        "BLDS2015_Dieu357_Khoan1_Diem",
        "BLDS2015_Dieu357_Khoan1_Rac",
    ]
    for bad in invalid:
        assert ID_RE.fullmatch(bad) is None, f"Phải từ chối mã sai {bad!r}"
        assert cited_ids(f"Xem [{bad}].") == []
        assert answer_markdown(f"Xem [{bad}].") == f"Xem [{bad}]."


def test_normalize_ids_collapses_point_and_clause_for_extended_codes():
    from src.generation.citations import normalize_ids

    text = (
        "Một [ND145_2020_NDCP_Dieu14_Khoan2_DiemA]. "
        "Hai [BLLD2019_Dieu5_Diemđ]. "
        "Ba [BLDS2015_Dieu357_Khoan1_DiemB]. "
        "Bốn [LDN2020_Dieu50a_Khoan1]."
    )
    known = {"ND145_2020_NDCP_Dieu14", "BLLD2019_Dieu5", "BLDS2015_Dieu357_Khoan1", "LDN2020_Dieu50A"}
    assert normalize_ids(text, known) == (
        "Một [ND145_2020_NDCP_Dieu14]. "
        "Hai [BLLD2019_Dieu5]. "
        "Ba [BLDS2015_Dieu357_Khoan1]. "
        "Bốn [LDN2020_Dieu50A]."
    )


def test_sentences_does_not_split_after_legal_abbreviations_and_keeps_invariants():
    abbr_text = (
        "Tại Tp. Hồ Chí Minh và TP. Hà Nội, PGS. TS. Nguyễn Văn A cùng GS. Trần B, ThS. Lê C "
        "viện dẫn Stt. 1, STT. 2 tại Đ. 14 của NĐ-CP. hướng dẫn thi hành [ND145_2020_NDCP_Dieu14]. "
        "Câu thứ hai kết thúc bình thường [BLDS2015_Dieu357_Khoan1]!"
    )
    parts = sentences(abbr_text)
    assert "".join(parts) == abbr_text
    assert len(parts) == 3
    assert parts[0].startswith("Tại Tp. Hồ Chí Minh") and parts[0].endswith("[ND145_2020_NDCP_Dieu14].")
    assert parts[1] == " "
    assert parts[2] == "Câu thứ hai kết thúc bình thường [BLDS2015_Dieu357_Khoan1]!"


def test_drop_citations_preserves_plain_text_in_mixed_brackets():
    assert drop_citations("Câu [xem thêm, BLDS2015_Dieu999].", {"BLDS2015_Dieu999"}) == "Câu [xem thêm]."
    assert drop_citations("Câu [BLDS2015_Dieu999, xem thêm].", {"BLDS2015_Dieu999"}) == "Câu [xem thêm]."
    assert (
        drop_citations(f"Câu [xem thêm, {A}, BLDS2015_Dieu999].", {"BLDS2015_Dieu999"})
        == f"Câu [xem thêm, {A}]."
    )


def test_lost_sentences_accurate_with_abbreviations_mixed_brackets_and_shifted_count():
    before = f"Tại Tp. Hồ Chí Minh áp dụng Đ. 14 [xem thêm, BLDS2015_Dieu999]. Câu sau [{A}]."
    after = drop_citations(before, {"BLDS2015_Dieu999"})
    assert after == f"Tại Tp. Hồ Chí Minh áp dụng Đ. 14 [xem thêm]. Câu sau [{A}]."
    assert lost_sentences(before, after) == [0]

    # Khi số câu thay đổi giữa before và after, chỉ số câu mất trích dẫn vẫn bám đúng câu trong after
    before_shifted = f"Mở đầu. [BLDS2015_Dieu999]\nCâu giữ nguyên không trích dẫn. Câu mất [BLDS2015_Dieu998]."
    after_shifted = "Mở đầu.\nCâu giữ nguyên không trích dẫn. Câu mất."
    assert lost_sentences(before_shifted, after_shifted) == [4]
    assert label_sentences(after_shifted, lost_sentences(before_shifted, after_shifted)) == (
        f"Mở đầu.\nCâu giữ nguyên không trích dẫn. Câu mất {NO_BASIS}."
    )
