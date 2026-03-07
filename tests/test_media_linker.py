from src.utils.media_linker import link_media, _build_label_maps


def _make_page(pn, text, images=None, tables=None):
    return {
        "page_number": pn,
        "text": text,
        "images": images or [],
        "tables": tables or [],
    }


def test_figure_linked_correctly():
    pages = [
        _make_page(
            3,
            "Figure 1 shows the positions of spectral lines.\n0 1 . 3\nDiscuss Figure 1.",
            images=[{"image_index": 1, "bbox": [91, 175, 489, 357]}],
        )
    ]
    q = type(
        "Q",
        (),
        {
            "question_number": 1,
            "sub_question_number": 3,
            "question_text": "Discuss, with reference to Figure 1, the evidence.",
            "evidence_start": "Discuss with reference",
            "evidence_end": "the evidence",
            "page_numbers": [3],
        },
    )()
    results = link_media([q], pages)
    assert len(results[0].image_refs) == 1
    assert results[0].image_refs[0].page_number == 3
    assert results[0].image_refs[0].image_index == 1


def test_missing_figure_emits_review():
    pages = [_make_page(3, "See Figure 99 for details.", images=[])]
    q = type(
        "Q",
        (),
        {
            "question_number": 1,
            "sub_question_number": None,
            "question_text": "Refer to Figure 99.",
            "evidence_start": "Refer to Figure",
            "evidence_end": "Figure 99",
            "page_numbers": [3],
        },
    )()
    results = link_media([q], pages)
    assert results[0].image_refs == []
    assert any(r["review_type"] == "missing_figure_ref" for r in results[0].review_items)


def test_no_spurious_links_without_figure_mention():
    pages = [
        _make_page(
            5,
            "0 2 . 1\nState the change of quark character.",
            images=[{"image_index": 1, "bbox": [135, 292, 446, 448]}],
        )
    ]
    q = type(
        "Q",
        (),
        {
            "question_number": 2,
            "sub_question_number": 1,
            "question_text": "State the change of quark character in decay.",
            "evidence_start": "State the change",
            "evidence_end": "in decay",
            "page_numbers": [5],
        },
    )()
    results = link_media([q], pages)
    assert results[0].image_refs == []


def test_table_linked_by_label():
    pages = [
        _make_page(
            6,
            "Table 1 contains data for three gamma photons.\n0 2 . 4\nDeduce using Table 1.",
            tables=[
                {
                    "table_index": 3,
                    "bbox": [188, 324, 394, 439],
                    "table_rows": [["Gamma photon", "Photon energy / J"]],
                }
            ],
        )
    ]
    q = type(
        "Q",
        (),
        {
            "question_number": 2,
            "sub_question_number": 4,
            "question_text": "Deduce which photon, using Table 1.",
            "evidence_start": "Deduce which photon",
            "evidence_end": "using Table 1",
            "page_numbers": [6],
        },
    )()
    results = link_media([q], pages)
    assert len(results[0].table_refs) == 1
    assert results[0].table_refs[0].table_index == 3
