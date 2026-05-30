import builtins
import json
from pathlib import Path

import pytest

from app.services.chunking import chunk_pages
from app.services.parsing import (
    ParsedDocument,
    ParsedElement,
    _bbox_overlaps_any_table,
    _merge_continued_tables,
    _restore_pdf_text_block,
    _restore_pdf_text_elements,
    parse_pdf,
)
from app.services.storage import StorageService


def sample_pages(include_image=False, repeat_header=False, long_body=False, two_images=False):
    elements = [
        {"type": "text", "text": "XX规划项目书", "bbox": [0, 0, 100, 20]},
        {"type": "text", "text": "第一章 项目背景", "bbox": [10, 80, 400, 110]},
        {
            "type": "text",
            "text": "本项目位于中心城区，规划目标包括完善公共服务设施。",
            "bbox": [10, 130, 500, 180],
        },
        {
            "type": "table",
            "caption": "表 1-1 用地指标表",
            "rows": [["用地", "面积"], ["居住", "12公顷"]],
            "bbox": [10, 200, 500, 350],
        },
        {"type": "text", "text": "图 1-1 区位分析图", "bbox": [10, 360, 500, 390]},
    ]
    if include_image:
        if two_images:
            elements.append(
                {
                    "type": "image",
                    "bbox": [20, 20, 480, 200],
                    "image_path": "extracted/figures/file-1_p1_1.png",
                }
            )
        elements.append(
            {
                "type": "image",
                "bbox": [20, 395, 480, 640],
                "image_path": "extracted/figures/file-1_p1_2.png"
                if two_images
                else "extracted/figures/file-1_p1_1.png",
            }
        )
    if long_body:
        elements.insert(
            3,
            {
                "type": "text",
                "text": "\n\n".join(
                    [
                        "更新单元需要统筹慢行系统、公共空间和社区服务网络。",
                        "规划实施应分阶段推进，优先保障居民日常生活需求。",
                        "后续建设需要结合街道治理机制开展动态评估。",
                    ]
                ),
                "bbox": [10, 181, 500, 199],
            },
        )

    pages = [{"page": 1, "elements": elements}]
    if repeat_header:
        pages.append(
            {
                "page": 2,
                "elements": [
                    {"type": "text", "text": "XX规划项目书", "bbox": [0, 0, 100, 20]},
                    {"type": "text", "text": "2", "bbox": [250, 780, 260, 800]},
                    {
                        "type": "text",
                        "text": "第二章 规划策略",
                        "bbox": [10, 80, 400, 110],
                    },
                    {
                        "type": "text",
                        "text": "策略包括优化道路断面与增加街角公共空间。",
                        "bbox": [10, 130, 500, 180],
                    },
                ],
            }
        )
    return pages


def objects_of_type(chunks, object_type):
    return [chunk for chunk in chunks if chunk["object_type"] == object_type]


def test_heading_lines_update_heading_path():
    chunks = chunk_pages("project-1", "file-1", sample_pages())

    paragraph = next(
        chunk
        for chunk in objects_of_type(chunks, "paragraph_chunk")
        if "公共服务设施" in chunk["display_text"]
    )

    assert paragraph["heading_path"] == ["第一章 项目背景"]
    assert paragraph["embedding_text"].startswith("第一章 项目背景\n")


def test_inline_heading_block_preserves_heading_path_and_chunks_body():
    sample_elements = sample_pages()[0]["elements"]
    heading = sample_elements[1]["text"]
    body = sample_elements[2]["text"]
    pages = [
        {
            "page": 1,
            "elements": [
                {
                    "type": "text",
                    "text": f"{heading}\n{body}",
                    "bbox": [10, 80, 500, 180],
                }
            ],
        }
    ]

    chunks = chunk_pages("project-1", "file-1", pages)

    parents = objects_of_type(chunks, "parent_chunk")
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert len(parents) == 1
    assert len(paragraphs) == 1
    assert parents[0]["display_text"] == body
    assert paragraphs[0]["display_text"] == body
    assert paragraphs[0]["heading_path"] == [heading]
    assert paragraphs[0]["embedding_text"] == f"{heading}\n{body}"


def test_decimal_amount_line_does_not_become_heading():
    pages = [
        {
            "page": 1,
            "elements": [
                {"type": "text", "text": "2.3 评估结果", "bbox": [10, 80, 400, 110]},
                {
                    "type": "text",
                    "text": "5732.76 万元编制经费，经费落实压力较大。",
                    "bbox": [10, 130, 500, 180],
                },
                {
                    "type": "text",
                    "text": "后续内容仍应归属于评估结果。",
                    "bbox": [10, 190, 500, 230],
                },
            ],
        }
    ]

    chunks = chunk_pages("project-1", "file-1", pages)
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert [paragraph["heading_path"] for paragraph in paragraphs] == [
        ["2.3 评估结果"],
        ["2.3 评估结果"],
    ]
    assert paragraphs[0]["display_text"].startswith("5732.76 万元")


def test_repeated_header_and_footer_lines_are_removed_from_embedding_content():
    chunks = chunk_pages("project-1", "file-1", sample_pages(repeat_header=True))

    embedding_text = "\n".join(chunk["embedding_text"] for chunk in chunks)

    assert "XX规划项目书" not in embedding_text
    assert "\n2\n" not in f"\n{embedding_text}\n"


def test_cover_and_table_of_contents_do_not_create_chunks_or_heading_noise():
    pages = [
        {
            "page": 1,
            "elements": [
                {"type": "text", "text": "榆林市市级村庄规划编制摸底调查报告", "bbox": [110, 138, 485, 160]},
                {"type": "text", "text": "榆林市自然资源和规划局西北大学榆林市村庄规划编制监督评估课题组", "bbox": [137, 594, 458, 642]},
                {"type": "text", "text": "2024 年12月", "bbox": [251, 684, 343, 707]},
            ],
        },
        {
            "page": 3,
            "elements": [
                {"type": "text", "text": "引言", "bbox": [281, 79, 313, 95]},
                {
                    "type": "text",
                    "text": "为贯彻相关通知精神，及时纠正村庄规划编制中存在的问题。",
                    "bbox": [90, 126, 521, 160],
                },
                {"type": "text", "text": "I", "bbox": [295, 763, 299, 779]},
            ],
        },
        {
            "page": 5,
            "elements": [
                {"type": "text", "text": "目录", "bbox": [282, 80, 312, 95]},
                {
                    "type": "text",
                    "text": "一、总体概况............................................... 1\n二、编制流程规范性核查........................... 5\n2.1 评估方法.......................................... 5",
                    "bbox": [90, 105, 504, 779],
                },
            ],
        },
        {
            "page": 7,
            "elements": [
                {"type": "text", "text": "一、总体概况", "bbox": [247, 79, 347, 95]},
                {
                    "type": "text",
                    "text": "榆林市辖2 个区、9 个县，代管1 个县级市，共155 个乡镇。",
                    "bbox": [122, 108, 505, 129],
                },
            ],
        },
    ]

    chunks = chunk_pages("project-1", "file-1", pages)
    paragraph_texts = [
        chunk["display_text"]
        for chunk in objects_of_type(chunks, "paragraph_chunk")
    ]
    all_text = "\n".join(paragraph_texts)

    assert "榆林市市级村庄规划编制摸底调查报告" not in all_text
    assert "榆林市自然资源和规划局" not in all_text
    assert "2024 年12月" not in all_text
    assert "目录" not in all_text
    assert "................................" not in all_text
    assert "I" not in paragraph_texts
    assert "引言" not in paragraph_texts
    assert paragraph_texts == [
        "为贯彻相关通知精神，及时纠正村庄规划编制中存在的问题。",
        "榆林市辖2 个区、9 个县，代管1 个县级市，共155 个乡镇。",
    ]
    assert objects_of_type(chunks, "paragraph_chunk")[-1]["heading_path"] == ["一、总体概况"]


def test_long_section_creates_one_parent_and_multiple_paragraph_children():
    chunks = chunk_pages(
        "project-1",
        "file-1",
        sample_pages(long_body=True),
        parent_chunk_max_chars=40,
        child_chunk_size=34,
        child_chunk_overlap=5,
    )

    parents = objects_of_type(chunks, "parent_chunk")
    children = objects_of_type(chunks, "paragraph_chunk")
    parent_ids = {parent["id"] for parent in parents}

    assert len(parents) > 1
    assert all(parent["display_text"] for parent in parents)
    assert all(len(parent["display_text"]) <= 40 for parent in parents)
    assert all(parent["embedding_text"] == "" for parent in parents)
    assert len(children) > 1
    assert all(child["parent_id"] in parent_ids for child in children)
    assert all(child["heading_path"] == ["第一章 项目背景"] for child in children)


def test_cross_page_paragraph_fragments_are_joined_when_sentence_continues():
    pages = [
        {
            "page": 1,
            "elements": [
                {"type": "text", "text": "1.1 Project Background", "bbox": [10, 80, 400, 110]},
                {
                    "type": "text",
                    "text": "全市共1282 个村庄已启动规划编制，其中127 个村庄为2024 年计划编制村、",
                    "bbox": [90, 700, 505, 753],
                },
            ],
        },
        {
            "page": 2,
            "elements": [
                {
                    "type": "text",
                    "text": "100 个村庄为控规统筹型村庄、1458 个村庄为“通则式”规划管理村庄。",
                    "bbox": [90, 76, 505, 129],
                }
            ],
        },
    ]

    chunks = chunk_pages("project-1", "file-1", pages)
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert len(paragraphs) == 1
    assert paragraphs[0]["display_text"] == (
        "全市共1282 个村庄已启动规划编制，其中127 个村庄为2024 年计划编制村、"
        "100 个村庄为控规统筹型村庄、1458 个村庄为“通则式”规划管理村庄。"
    )
    assert paragraphs[0]["page_start"] == 1
    assert paragraphs[0]["page_end"] == 2


def test_inline_numbered_items_split_into_complete_child_chunks_across_pages():
    pages = [
        {
            "page": 1,
            "elements": [
                {"type": "text", "text": "2.3 评估结果", "bbox": [90, 76, 178, 98]},
                {
                    "type": "text",
                    "text": (
                        "（1）乡村规划编制委员会9 个县、市（区）成立领导小组。 "
                        "（2）年度实用性村庄规划编制实施方案12 个县、市（区）均制定任务分解表。 "
                        "（3）业务培训9 个县、市（区）召开培训会，会上解"
                    ),
                    "bbox": [90, 107, 521, 751],
                },
            ],
        },
        {
            "page": 2,
            "elements": [
                {
                    "type": "text",
                    "text": (
                        "读了村庄规划相关政策内容。"
                        "（4）招标和项目委托已启动规划编制的村庄中46.72%的村庄签订合同。"
                    ),
                    "bbox": [90, 79, 513, 595],
                },
            ],
        },
    ]

    chunks = chunk_pages("project-1", "file-1", pages)
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert [paragraph["display_text"] for paragraph in paragraphs] == [
        "（1）乡村规划编制委员会9 个县、市（区）成立领导小组。",
        "（2）年度实用性村庄规划编制实施方案12 个县、市（区）均制定任务分解表。",
        "（3）业务培训9 个县、市（区）召开培训会，会上解读了村庄规划相关政策内容。",
        "（4）招标和项目委托已启动规划编制的村庄中46.72%的村庄签订合同。",
    ]
    assert paragraphs[2]["page_start"] == 1
    assert paragraphs[2]["page_end"] == 2
    assert all(paragraph["heading_path"] == ["2.3 评估结果"] for paragraph in paragraphs)


def test_problem_section_splits_by_chinese_ordinal_semantic_items():
    pages = [
        {
            "page": 53,
            "elements": [
                {"type": "text", "text": "六、存在问题及建议", "bbox": [90, 76, 178, 98]},
                {
                    "type": "text",
                    "text": (
                        "综上所述，全市村庄规划编制工作有待继续推进，主要存在以下问题："
                        "第一，编制技术统筹不足。一是编制需求标准模糊。二是村庄规划编制底数基数不明确。"
                        "第二，各主体协同不畅。一是县局和乡镇难以各司其职。二是乡镇无法有效统筹和指导编制。"
                        "第三，编制单位重视不够，投入不足。一是调研不够深入。"
                        "第四，村（村民）参与度偏低。一是参与意识不强。"
                    ),
                    "bbox": [90, 107, 521, 751],
                },
            ],
        }
    ]

    chunks = chunk_pages(
        "project-1",
        "file-1",
        pages,
        parent_chunk_max_chars=5000,
        child_chunk_size=5000,
    )
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert [paragraph["display_text"] for paragraph in paragraphs] == [
        "综上所述，全市村庄规划编制工作有待继续推进，主要存在以下问题：",
        "第一，编制技术统筹不足。一是编制需求标准模糊。二是村庄规划编制底数基数不明确。",
        "第二，各主体协同不畅。一是县局和乡镇难以各司其职。二是乡镇无法有效统筹和指导编制。",
        "第三，编制单位重视不够，投入不足。一是调研不够深入。",
        "第四，村（村民）参与度偏低。一是参与意识不强。",
    ]
    assert all(paragraph["heading_path"] == ["六、存在问题及建议"] for paragraph in paragraphs)


def test_problem_section_splits_after_cross_page_fragment_merge():
    pages = [
        {
            "page": 53,
            "elements": [
                {"type": "text", "text": "六、存在问题及建议", "bbox": [90, 76, 178, 98]},
                {
                    "type": "text",
                    "text": (
                        "综上所述，全市村庄规划编制工作有待继续推进，主要存在以下问题："
                        "第一，编制技术统筹不足。一是编制需求标准模糊。"
                    ),
                    "bbox": [90, 107, 521, 751],
                },
            ],
        },
        {
            "page": 54,
            "elements": [
                {
                    "type": "text",
                    "text": (
                        "第二，各主体协同不畅。一是县局和乡镇难以各司其职。"
                        "第三，编制单位重视不够，投入不足。一是调研不够深入。"
                        "第四，村（村民）参与度偏低。一是参与意识不强。"
                    ),
                    "bbox": [90, 80, 521, 751],
                },
            ],
        },
    ]

    chunks = chunk_pages(
        "project-1",
        "file-1",
        pages,
        parent_chunk_max_chars=5000,
        child_chunk_size=5000,
    )
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert [paragraph["display_text"] for paragraph in paragraphs] == [
        "综上所述，全市村庄规划编制工作有待继续推进，主要存在以下问题：",
        "第一，编制技术统筹不足。一是编制需求标准模糊。",
        "第二，各主体协同不畅。一是县局和乡镇难以各司其职。",
        "第三，编制单位重视不够，投入不足。一是调研不够深入。",
        "第四，村（村民）参与度偏低。一是参与意识不强。",
    ]
    assert paragraphs[1]["page_start"] == 53
    assert paragraphs[1]["page_end"] == 53
    assert paragraphs[2]["page_start"] == 54


def test_continued_table_sorts_by_start_page_bbox_before_chunking():
    parsed = ParsedDocument(
        file_id="file-1",
        filename="sample.pdf",
        page_count=2,
        elements=[
            ParsedElement(page=1, element_type="text", text="4.1 编制分类指导建议及认定标准"),
            ParsedElement(
                page=1,
                element_type="text",
                text="（7）控规统筹：指纳入城镇控规统筹编制的村庄，认",
                bbox=[90, 700, 521, 753],
            ),
            ParsedElement(
                page=2,
                element_type="table",
                rows=[["县区", "编制进度"], ["全市", "197"]],
                bbox=[84.6, 72.24, 499.31, 757.75],
                metadata={
                    "page_start": 2,
                    "page_end": 2,
                    "page_bboxes": {2: [[84.6, 501.24, 499.31, 757.75]]},
                    "continued_table": True,
                },
            ),
            ParsedElement(
                page=2,
                element_type="text",
                text="定依据为各县市区提供的“控规统筹”村庄数量及名单。",
                bbox=[90, 79, 505, 189],
            ),
        ],
    )

    chunks = chunk_pages("project-1", "file-1", parsed)
    paragraphs = objects_of_type(chunks, "paragraph_chunk")

    assert paragraphs[0]["display_text"] == (
        "（7）控规统筹：指纳入城镇控规统筹编制的村庄，"
        "认定依据为各县市区提供的“控规统筹”村庄数量及名单。"
    )
    assert paragraphs[0]["page_start"] == 1
    assert paragraphs[0]["page_end"] == 2


def test_table_creates_table_object_and_vector_entries_with_export_metadata(tmp_path):
    storage = StorageService(tmp_path / "projects")

    chunks = chunk_pages(
        "project-1", "file-1", sample_pages(), storage_service=storage
    )

    table = objects_of_type(chunks, "table_object")[0]
    vectors = objects_of_type(chunks, "table_vector")
    vector_kinds = {vector["metadata"]["vector_kind"] for vector in vectors}

    assert "| 用地 | 面积 |" in table["display_text"]
    assert vector_kinds == {"title", "schema", "summary", "context"}
    assert all(vector["target_object_id"] == table["id"] for vector in vectors)
    assert table["metadata"]["table_markdown_path"].endswith(".md")
    assert table["metadata"]["table_json_path"].endswith(".json")
    assert "extracted/tables/" in table["metadata"]["table_markdown_path"].replace("\\", "/")
    assert "extracted/tables/" in table["metadata"]["table_json_path"].replace("\\", "/")
    assert table["metadata"]["caption"] == "表 1-1 用地指标表"
    assert table["metadata"]["heading_path"] == ["第一章 项目背景"]
    markdown_path = Path(table["metadata"]["table_markdown_path"])
    json_path = Path(table["metadata"]["table_json_path"])
    assert markdown_path.exists()
    assert json_path.exists()
    assert "| 用地 | 面积 |" in markdown_path.read_text(encoding="utf-8")
    assert json.loads(json_path.read_text(encoding="utf-8")) == {
        "rows": [["用地", "面积"], ["居住", "12公顷"]]
    }


def test_table_caption_line_attaches_to_next_table_without_paragraph_chunk():
    pages = [
        {
            "page": 1,
            "elements": [
                {"type": "text", "text": "一、总体概况", "bbox": [10, 80, 400, 110]},
                {
                    "type": "text",
                    "text": "表1 各县、市（区）村庄规划编制进度自主上报表单位：个",
                    "bbox": [120, 390, 500, 410],
                },
                {
                    "type": "table",
                    "rows": [["区县", "已批复"], ["全市", "217"]],
                    "bbox": [80, 420, 520, 700],
                },
            ],
        }
    ]

    chunks = chunk_pages("project-1", "file-1", pages)
    paragraphs = objects_of_type(chunks, "paragraph_chunk")
    table = objects_of_type(chunks, "table_object")[0]
    title_vector = next(
        vector
        for vector in objects_of_type(chunks, "table_vector")
        if vector["metadata"]["vector_kind"] == "title"
    )

    assert not any("表1 各县" in paragraph["display_text"] for paragraph in paragraphs)
    assert table["metadata"]["caption"] == "表1 各县、市（区）村庄规划编制进度自主上报表单位：个"
    assert "表1 各县" in table["embedding_text"]
    assert title_vector["display_text"] == "表1 各县、市（区）村庄规划编制进度自主上报表单位：个"


def test_table_preserves_parsed_export_metadata_without_storage_context():
    parsed = ParsedDocument(
        file_id="file-1",
        filename="sample.pdf",
        page_count=1,
        elements=[
            ParsedElement(page=1, element_type="text", text="第一章 项目背景"),
            ParsedElement(
                page=1,
                element_type="table",
                caption="表 1-2 管控要求",
                rows=[["指标", "要求"], ["强度", "适中"]],
                metadata={
                    "table_markdown_path": "data/projects/project-1/extracted/tables/t1.md",
                    "table_json_path": "data/projects/project-1/extracted/tables/t1.json",
                },
            ),
        ],
    )

    chunks = chunk_pages("project-1", "file-1", parsed)

    table = objects_of_type(chunks, "table_object")[0]
    assert table["metadata"]["table_markdown_path"].endswith("t1.md")
    assert table["metadata"]["table_json_path"].endswith("t1.json")


def test_continued_pdf_tables_are_merged_before_chunking():
    records = [
        {
            "page": 32,
            "page_height": 800.0,
            "bbox": [80.0, 500.0, 500.0, 760.0],
            "rows": [
                ["县区", "编制进度", "已批复"],
                ["靖边县", "自主上报", "0"],
            ],
        },
        {
            "page": 33,
            "page_height": 800.0,
            "bbox": [80.0, 70.0, 500.0, 280.0],
            "rows": [
                ["", "监督评估", "0"],
                ["绥德县", "自主上报", "10"],
            ],
        },
    ]

    merged = _merge_continued_tables(records)

    assert len(merged) == 1
    assert merged[0]["page_start"] == 32
    assert merged[0]["page_end"] == 33
    assert merged[0]["pages"] == [32, 33]
    assert merged[0]["rows"] == [
        ["县区", "编制进度", "已批复"],
        ["靖边县", "自主上报", "0"],
        ["", "监督评估", "0"],
        ["绥德县", "自主上报", "10"],
    ]
    assert set(merged[0]["page_bboxes"]) == {32, 33}


def test_cross_page_table_chunk_uses_full_page_range():
    parsed = ParsedDocument(
        file_id="file-1",
        filename="sample.pdf",
        page_count=2,
        elements=[
            ParsedElement(page=1, element_type="text", text="第一章 项目背景"),
            ParsedElement(
                page=1,
                element_type="table",
                rows=[["县区", "编制进度"], ["靖边县", "自主上报"], ["", "监督评估"]],
                metadata={
                    "page_start": 1,
                    "page_end": 2,
                    "pages": [1, 2],
                    "continued_table": True,
                    "page_bboxes": {1: [[80, 500, 500, 760]], 2: [[80, 70, 500, 280]]},
                },
            ),
        ],
    )

    chunks = chunk_pages("project-1", "file-1", parsed)
    table = objects_of_type(chunks, "table_object")[0]
    vectors = objects_of_type(chunks, "table_vector")

    assert table["page_start"] == 1
    assert table["page_end"] == 2
    assert table["metadata"]["continued_table"] is True
    assert table["metadata"]["pages"] == [1, 2]
    assert all(vector["page_start"] == 1 and vector["page_end"] == 2 for vector in vectors)


def test_markdown_table_cells_escape_pipes_and_newlines_when_exported(tmp_path):
    storage = StorageService(tmp_path / "projects")
    pages = [
        {
            "page": 1,
            "elements": [
                {"type": "text", "text": "第一章 项目背景", "bbox": [10, 80, 400, 110]},
                {
                    "type": "table",
                    "caption": "表 1-3 复杂单元格",
                    "rows": [["名称", "说明"], ["A|B", "第一行\n第二行"]],
                    "bbox": [10, 200, 500, 350],
                },
            ],
        }
    ]

    chunks = chunk_pages("project-1", "file-1", pages, storage_service=storage)

    table = objects_of_type(chunks, "table_object")[0]
    markdown_path = Path(table["metadata"]["table_markdown_path"])
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "| A\\|B | 第一行<br>第二行 |" in table["display_text"]
    assert "| A\\|B | 第一行<br>第二行 |" in markdown


def test_figure_caption_uses_page_and_heading_metadata_and_links_image():
    chunks = chunk_pages(
        "project-1", "file-1", sample_pages(include_image=True, two_images=True)
    )

    figures = objects_of_type(chunks, "figure_object")
    caption = objects_of_type(chunks, "figure_caption")[0]
    linked_figure = next(
        figure for figure in figures if figure["id"] == caption["target_object_id"]
    )

    assert len(figures) == 2
    assert linked_figure["metadata"]["image_path"].startswith("extracted/figures/")
    assert linked_figure["metadata"]["image_path"].endswith("file-1_p1_2.png")
    assert linked_figure["metadata"]["bbox"] == [20, 395, 480, 640]
    assert linked_figure["metadata"]["page"] == 1
    assert linked_figure["metadata"]["image_exported"] is False
    assert linked_figure["metadata"]["image_placeholder"] is True
    assert caption["display_text"] == "图 1-1 区位分析图"
    assert caption["page_start"] == 1
    assert caption["heading_path"] == ["第一章 项目背景"]
    assert caption["metadata"]["page"] == 1
    assert caption["metadata"]["heading_path"] == ["第一章 项目背景"]
    assert caption["target_object_id"] == linked_figure["id"]


def test_english_figure_caption_links_to_figure_object():
    pages = [
        {
            "page": 1,
            "elements": [
                {
                    "type": "text",
                    "text": "1.1 Project Background",
                    "bbox": [10, 80, 400, 110],
                },
                {
                    "type": "text",
                    "text": "Planning goals include public service facilities.",
                    "bbox": [10, 130, 500, 180],
                },
                {
                    "type": "text",
                    "text": "Figure 1-1 Site Diagram",
                    "bbox": [10, 360, 500, 390],
                },
                {
                    "type": "image",
                    "bbox": [20, 395, 480, 640],
                    "image_path": "extracted/figures/file-1_p1_1.png",
                },
            ],
        }
    ]

    chunks = chunk_pages("project-1", "file-1", pages)

    caption = objects_of_type(chunks, "figure_caption")[0]
    figure = objects_of_type(chunks, "figure_object")[0]
    assert caption["display_text"] == "Figure 1-1 Site Diagram"
    assert caption["heading_path"] == ["1.1 Project Background"]
    assert caption["target_object_id"] == figure["id"]


def test_parse_pdf_raises_clear_error_when_pymupdf_is_unavailable(monkeypatch, tmp_path):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "fitz":
            raise ImportError("fitz unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(RuntimeError, match="PyMuPDF"):
        parse_pdf("project-1", "file-1", "sample.pdf", tmp_path / "sample.pdf")


def test_pdf_text_bbox_inside_table_bbox_is_detected_as_table_overlap():
    table_bboxes = [[10.0, 100.0, 500.0, 300.0]]

    assert _bbox_overlaps_any_table([20.0, 120.0, 490.0, 150.0], table_bboxes)
    assert not _bbox_overlaps_any_table([20.0, 320.0, 490.0, 360.0], table_bboxes)


def test_restore_pdf_text_block_merges_soft_wrapped_chinese_lines():
    text = (
        "于学习运用“千万工程”经验提高村庄规划编制质量和实效\n"
        "的通知》精神，及时纠正村庄规划编制中存在的问题，提升规\n"
        "划成果的实用性，助力宜居宜业美丽乡村建设、乡村全面振\n"
        "兴和城乡融合发展。根据《榆林市自然资源和规划局关于开\n"
        "展全市村庄规划编制工作摸底调查和成果收集的通知》要求，\n"
        "2024 年 7 月 31 日至8 月22 日，市局调查组先后赴榆林市各\n"
        "县、市（区），通过调研、座谈、资料收集及实地核查等方\n"
        "式，对村庄规划编制工作进行实地督导和监督评估。"
    )

    restored = _restore_pdf_text_block(text)

    assert "\n" not in restored
    assert "提升规划成果" in restored
    assert "全面振兴和城乡融合发展" in restored
    assert "关于开展全市村庄规划编制工作" in restored
    assert "等方式，对村庄规划编制工作" in restored


def test_restore_pdf_text_block_preserves_blank_paragraph_boundaries_and_headings():
    text = (
        "第一章 项目背景\n"
        "Planning goals include public service\n"
        "facilities and open space.\n"
        "\n"
        "Second paragraph keeps its boundary."
    )

    restored = _restore_pdf_text_block(text)

    assert restored == (
        "第一章 项目背景\n"
        "Planning goals include public service facilities and open space.\n"
        "\n"
        "Second paragraph keeps its boundary."
    )


def test_restore_pdf_text_elements_groups_visual_lines_into_paragraphs():
    elements = [
        ParsedElement(page=1, element_type="text", text="一、总体概况", bbox=[247, 80, 348, 96]),
        ParsedElement(page=1, element_type="text", text="榆林市辖2 个区、9 个县，代管1 个县级市，共155 个", bbox=[122, 108, 505, 129]),
        ParsedElement(page=1, element_type="text", text="乡镇，29 个街道办事处，2967 个行政村。其中，集聚提升", bbox=[90, 139, 505, 160]),
        ParsedElement(page=1, element_type="text", text="类村庄1658 个，城郊融合类村庄332 个。", bbox=[90, 170, 505, 191]),
        ParsedElement(page=1, element_type="text", text="村庄规划编制进度方面，根据各县、市（区）填报的《榆", bbox=[122, 579, 505, 595]),
        ParsedElement(page=1, element_type="text", text="林市村庄规划编制情况统计表》，全市共1282 个村庄已启动。", bbox=[90, 610, 505, 626]),
    ]

    restored = _restore_pdf_text_elements(elements)

    assert [item.text for item in restored] == [
        "一、总体概况",
        "榆林市辖2 个区、9 个县，代管1 个县级市，共155 个乡镇，29 个街道办事处，2967 个行政村。其中，集聚提升类村庄1658 个，城郊融合类村庄332 个。",
        "村庄规划编制进度方面，根据各县、市（区）填报的《榆林市村庄规划编制情况统计表》，全市共1282 个村庄已启动。",
    ]


def test_restore_pdf_text_elements_does_not_split_decimal_amount_as_heading():
    elements = [
        ParsedElement(
            page=1,
            element_type="text",
            text="边县未提供经费下达相关文件材料）。按全市规划编制经费已下达金额的平均单价11.11 万元计算，全市尚待落实",
            bbox=[90, 80, 505, 129],
        ),
        ParsedElement(
            page=1,
            element_type="text",
            text="5732.76 万元编制经费，经费落实压力较大（图6、图7）。",
            bbox=[90, 139, 505, 160],
        ),
    ]

    restored = _restore_pdf_text_elements(elements)

    assert len(restored) == 1
    assert restored[0].text == (
        "边县未提供经费下达相关文件材料）。按全市规划编制经费已下达金额的平均单价11.11 万元计算，全市尚待落实"
        "5732.76 万元编制经费，经费落实压力较大（图6、图7）。"
    )
