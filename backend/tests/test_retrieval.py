from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import RagSettings
from app.db import Base, enable_sqlite_foreign_keys
from app.models import KnowledgeObject, Project, ProjectFile
from app.services.retrieval import RetrievalService


class FakeEmbeddingClient:
    async def embed_texts(self, texts):
        assert texts == ["query"]
        return [[0.1, 0.2, 0.3]]


class FakeAnyEmbeddingClient:
    async def embed_texts(self, texts):
        assert len(texts) == 1
        return [[0.1, 0.2, 0.3]]


class FakeVectorStore:
    def __init__(self, hits):
        self.hits = hits
        self.searches = []

    def search(self, project_id, query_vector, top_k):
        self.searches.append(
            {"project_id": project_id, "query_vector": query_vector, "top_k": top_k}
        )
        return self.hits


def make_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )()


def add_object(session, **kwargs):
    obj = KnowledgeObject(**kwargs)
    session.add(obj)
    session.flush()
    return obj


def hit(object_id, score, **payload):
    base_payload = {"object_id": str(object_id), **payload}
    return SimpleNamespace(score=score, payload=base_payload)


def seed_retrieval_objects(session):
    project = Project(name="Planning project")
    session.add(project)
    session.flush()
    file = ProjectFile(
        project_id=project.id,
        filename="plan.pdf",
        path="plan.pdf",
        file_type="pdf",
        status="ready",
    )
    session.add(file)
    session.flush()

    table_05 = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="table_object",
        display_text="Table 5 Land use indicators\n| use | area |",
        embedding_text="land use indicators",
        page_start=12,
        page_end=12,
        heading_path=["Chapter 3", "3.2 Land use layout"],
        object_metadata={"caption": "Table 5 Land use indicators", "rows": 3},
    )
    table_05_title = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="table_vector",
        display_text="Table 5 Land use indicators",
        embedding_text="Table 5 Land use indicators",
        page_start=12,
        page_end=12,
        heading_path=["Chapter 3", "3.2 Land use layout"],
        target_object_id=table_05.id,
        object_metadata={"vector_kind": "title"},
    )
    table_05_schema = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="table_vector",
        display_text="use area",
        embedding_text="use area",
        page_start=12,
        page_end=12,
        heading_path=["Chapter 3", "3.2 Land use layout"],
        target_object_id=table_05.id,
        object_metadata={"vector_kind": "schema"},
    )

    table_08 = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="table_object",
        display_text="Table 8 Public facility configuration\n| facility | grade |",
        embedding_text="public facility configuration",
        page_start=18,
        page_end=18,
        heading_path=["Chapter 4", "4.1 Public facilities"],
        object_metadata={"caption": "Table 8 Public facility configuration"},
    )
    table_08_title = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="table_vector",
        display_text="Table 8 Public facility configuration",
        embedding_text="Table 8 Public facility configuration",
        page_start=18,
        page_end=18,
        heading_path=["Chapter 4", "4.1 Public facilities"],
        target_object_id=table_08.id,
        object_metadata={"vector_kind": "title"},
    )

    section_3_2 = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="parent_chunk",
        display_text="3.2 Land use layout requirements.",
        embedding_text="land use layout requirements walking system",
        page_start=10,
        page_end=11,
        heading_path=["Chapter 3", "3.2 Land use layout"],
        object_metadata={"level": 2},
    )
    child_01 = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="child_chunk",
        display_text="Residential land should improve the walking system.",
        embedding_text="walking system",
        page_start=11,
        page_end=11,
        heading_path=["Chapter 3", "3.2 Land use layout"],
        parent_id=section_3_2.id,
        object_metadata={"page": 11},
    )

    figure_02 = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="figure_object",
        display_text="Figure 2 Public facility layout diagram",
        embedding_text="public facility layout diagram",
        page_start=15,
        page_end=15,
        heading_path=["Chapter 4", "4.1 Public facilities"],
        object_metadata={},
    )
    figure_02_caption = add_object(
        session,
        project_id=project.id,
        file_id=file.id,
        object_type="figure_caption",
        display_text="Figure 2 Public facility layout diagram",
        embedding_text="Figure 2 Public facility layout diagram",
        page_start=15,
        page_end=15,
        heading_path=["Chapter 4", "4.1 Public facilities"],
        target_object_id=figure_02.id,
        object_metadata={
            "caption": "Figure 2 Public facility layout diagram",
            "caption_role": "figure",
        },
    )

    session.commit()
    return {
        "project": project,
        "file": file,
        "table_05": table_05,
        "table_05_title": table_05_title,
        "table_05_schema": table_05_schema,
        "table_08": table_08,
        "table_08_title": table_08_title,
        "section_3_2": section_3_2,
        "child_01": child_01,
        "figure_02": figure_02,
        "figure_02_caption": figure_02_caption,
    }


def test_retrieval_groups_hits_scores_and_backfills_complete_contexts():
    session = make_session()
    ids = seed_retrieval_objects(session)
    hits = [
        hit(
            ids["table_05_title"].id,
            0.82,
            target_object_id=str(ids["table_05"].id),
            object_type="table_vector",
            vector_type="title",
        ),
        hit(
            ids["table_05_schema"].id,
            0.76,
            target_object_id=str(ids["table_05"].id),
            object_type="table_vector",
            vector_type="schema",
        ),
        hit(
            ids["table_08_title"].id,
            0.84,
            target_object_id=str(ids["table_08"].id),
            object_type="table_vector",
            vector_type="title",
        ),
        hit(
            ids["child_01"].id,
            0.79,
            parent_id=str(ids["section_3_2"].id),
            object_type="child_chunk",
        ),
    ]
    vector_store = FakeVectorStore(hits)
    service = RetrievalService(
        session=session,
        embedding_client=FakeEmbeddingClient(),
        vector_store=vector_store,
        rag_settings=RagSettings(retrieval_top_k=4, final_top_k=3),
        metadata_bonus_fn=lambda obj, group: 0.08
        if obj.object_type == "table_object"
        else 0,
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="query")

    assert vector_store.searches == [
        {
            "project_id": str(ids["project"].id),
            "query_vector": [0.1, 0.2, 0.3],
            "top_k": 4,
        }
    ]
    table_group = next(
        group for group in result.grouped_results if group.object_id == ids["table_05"].id
    )
    assert {raw.object_id for raw in table_group.hits} == {
        ids["table_05_title"].id,
        ids["table_05_schema"].id,
    }
    assert table_group.group_key == f"target:{ids['table_05'].id}"
    assert table_group.max_score == 0.82
    assert table_group.average_score == 0.79
    assert table_group.hit_count == 2
    assert table_group.metadata_bonus >= 0.08

    paragraph_group = next(
        group
        for group in result.grouped_results
        if group.object_id == ids["section_3_2"].id
    )
    assert paragraph_group.group_key == f"parent:{ids['section_3_2'].id}"
    assert [raw.object_id for raw in paragraph_group.hits] == [ids["child_01"].id]

    ranked_ids = [context.object_id for context in result.final_contexts]
    assert ranked_ids == [ids["table_05"].id, ids["table_08"].id, ids["child_01"].id]
    assert result.final_contexts[0].display_text.startswith("Table 5")
    assert result.final_contexts[2].display_text.startswith("Residential land")
    assert result.sources[0].caption == "Table 5 Land use indicators"
    assert result.sources[0].display_text.startswith("Table 5")
    assert result.sources[0].file_name == "plan.pdf"
    assert result.sources[0].page == 12
    assert result.sources[0].heading_path == ["Chapter 3", "3.2 Land use layout"]
    assert result.sources[0].object_type == "table_object"


def test_retrieval_prioritizes_problem_heading_and_narrative_chunks_over_tables():
    session = make_session()
    ids = seed_retrieval_objects(session)
    problem_parent = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="parent_chunk",
        display_text="主要存在以下问题：第一，编制技术统筹不足。",
        embedding_text="存在问题 编制技术统筹不足",
        page_start=53,
        page_end=53,
        heading_path=["六、存在问题及建议"],
        object_metadata={},
    )
    problem_child = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="paragraph_chunk",
        display_text="第一，编制技术统筹不足。一是编制需求标准模糊。",
        embedding_text="六、存在问题及建议\n第一，编制技术统筹不足。一是编制需求标准模糊。",
        page_start=53,
        page_end=53,
        heading_path=["六、存在问题及建议"],
        parent_id=problem_parent.id,
        object_metadata={"page": 53},
    )
    session.commit()

    hits = [
        hit(
            ids["table_05_title"].id,
            0.62,
            target_object_id=str(ids["table_05"].id),
            object_type="table_vector",
            vector_type="title",
        ),
        hit(
            ids["table_05_schema"].id,
            0.61,
            target_object_id=str(ids["table_05"].id),
            object_type="table_vector",
            vector_type="schema",
        ),
        hit(
            problem_child.id,
            0.58,
            parent_id=str(problem_parent.id),
            object_type="paragraph_chunk",
        ),
    ]
    service = RetrievalService(
        session=session,
        embedding_client=FakeAnyEmbeddingClient(),
        vector_store=FakeVectorStore(hits),
        rag_settings=RagSettings(retrieval_top_k=3, final_top_k=2),
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="这些村庄都存在什么问题？")

    assert [context.object_id for context in result.final_contexts] == [
        problem_child.id,
        ids["table_05"].id,
    ]
    assert result.final_contexts[0].display_text.startswith("第一，编制技术统筹不足")


def test_retrieval_expands_multiple_child_hits_from_same_parent_into_contexts():
    session = make_session()
    ids = seed_retrieval_objects(session)
    problem_parent = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="parent_chunk",
        display_text="主要存在以下问题。",
        embedding_text="存在问题",
        page_start=53,
        page_end=56,
        heading_path=["六、存在问题及建议"],
        object_metadata={},
    )
    first_problem = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="paragraph_chunk",
        display_text="第一，编制技术统筹不足。",
        embedding_text="六、存在问题及建议\n第一，编制技术统筹不足。",
        page_start=53,
        page_end=53,
        heading_path=["六、存在问题及建议"],
        parent_id=problem_parent.id,
        object_metadata={"page": 53},
    )
    second_problem = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="paragraph_chunk",
        display_text="第二，各主体协同不畅。",
        embedding_text="六、存在问题及建议\n第二，各主体协同不畅。",
        page_start=54,
        page_end=54,
        heading_path=["六、存在问题及建议"],
        parent_id=problem_parent.id,
        object_metadata={"page": 54},
    )
    session.commit()

    service = RetrievalService(
        session=session,
        embedding_client=FakeAnyEmbeddingClient(),
        vector_store=FakeVectorStore(
            [
                hit(
                    first_problem.id,
                    0.69,
                    parent_id=str(problem_parent.id),
                    object_type="paragraph_chunk",
                    page_start="53",
                ),
                hit(
                    second_problem.id,
                    0.71,
                    parent_id=str(problem_parent.id),
                    object_type="paragraph_chunk",
                    page_start="54",
                ),
            ]
        ),
        rag_settings=RagSettings(retrieval_top_k=2, final_top_k=2),
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="有哪些问题？")

    assert [context.object_id for context in result.final_contexts] == [
        first_problem.id,
        second_problem.id,
    ]
    assert [source.object_id for source in result.sources] == [
        first_problem.id,
        second_problem.id,
    ]


def test_retrieval_backfills_figure_caption_hits_to_figure_context():
    session = make_session()
    ids = seed_retrieval_objects(session)
    hits = [
        hit(
            ids["figure_02_caption"].id,
            0.88,
            target_object_id=str(ids["figure_02"].id),
            object_type="figure_caption",
        )
    ]
    service = RetrievalService(
        session=session,
        embedding_client=FakeEmbeddingClient(),
        vector_store=FakeVectorStore(hits),
        rag_settings=RagSettings(retrieval_top_k=2, final_top_k=1),
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="query")

    assert [context.object_id for context in result.final_contexts] == [ids["figure_02"].id]
    assert result.final_contexts[0].object_type == "figure_object"
    assert result.final_contexts[0].caption == "Figure 2 Public facility layout diagram"
    assert result.sources[0].object_id == ids["figure_02"].id
    assert result.sources[0].object_type == "figure_object"
    assert result.sources[0].caption == "Figure 2 Public facility layout diagram"


def test_retrieval_skips_invalid_cross_project_groups_and_keeps_lower_ranked_valid_groups():
    session = make_session()
    ids = seed_retrieval_objects(session)

    other_project = Project(name="Other project")
    session.add(other_project)
    session.flush()
    other_file = ProjectFile(
        project_id=other_project.id,
        filename="other.pdf",
        path="other.pdf",
        file_type="pdf",
        status="ready",
    )
    session.add(other_file)
    session.flush()
    foreign_table = add_object(
        session,
        project_id=other_project.id,
        file_id=other_file.id,
        object_type="table_object",
        display_text="Cross-project table",
        embedding_text="Cross-project table",
        page_start=1,
        page_end=1,
        heading_path=["Other"],
        object_metadata={"caption": "Cross-project table"},
    )
    foreign_parent = add_object(
        session,
        project_id=other_project.id,
        file_id=other_file.id,
        object_type="parent_chunk",
        display_text="Cross-project section",
        embedding_text="Cross-project section",
        page_start=2,
        page_end=2,
        heading_path=["Other"],
        object_metadata={},
    )
    session.commit()

    hits = [
        hit(
            ids["table_08_title"].id,
            0.98,
            target_object_id=str(foreign_table.id),
            object_type="table_vector",
            vector_type="title",
        ),
        hit(
            ids["child_01"].id,
            0.97,
            parent_id=str(foreign_parent.id),
            object_type="child_chunk",
        ),
        hit(
            ids["table_05_title"].id,
            0.81,
            target_object_id=str(ids["table_05"].id),
            object_type="table_vector",
            vector_type="title",
        ),
        hit(
            ids["table_05_schema"].id,
            0.79,
            target_object_id=str(ids["table_05"].id),
            object_type="table_vector",
            vector_type="schema",
        ),
        hit(
            ids["table_08_title"].id,
            0.77,
            target_object_id=str(ids["table_08"].id),
            object_type="table_vector",
            vector_type="title",
        ),
    ]
    service = RetrievalService(
        session=session,
        embedding_client=FakeEmbeddingClient(),
        vector_store=FakeVectorStore(hits),
        rag_settings=RagSettings(retrieval_top_k=5, final_top_k=2),
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="query")

    assert [context.object_id for context in result.final_contexts] == [
        ids["table_05"].id,
        ids["table_08"].id,
    ]


def test_retrieval_adds_keyword_candidates_and_reranks_specific_text_over_generic_problem_heading():
    session = make_session()
    ids = seed_retrieval_objects(session)
    generic_parent = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="parent_chunk",
        display_text="主要存在以下问题。",
        embedding_text="存在问题",
        page_start=53,
        page_end=53,
        heading_path=["存在问题及建议"],
        object_metadata={},
    )
    generic_child = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="paragraph_chunk",
        display_text="第一，统筹不足。",
        embedding_text="存在问题 统筹不足",
        page_start=53,
        page_end=53,
        heading_path=["存在问题及建议"],
        parent_id=generic_parent.id,
        object_metadata={},
    )
    specific_parent = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="parent_chunk",
        display_text="招标和项目委托方面存在瑕疵。",
        embedding_text="招标 项目委托 瑕疵",
        page_start=14,
        page_end=14,
        heading_path=["编制流程规范性核查", "评估结果"],
        object_metadata={},
    )
    specific_child = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="paragraph_chunk",
        display_text="招标和项目委托已启动规划编制的村庄中53.28%的村庄在委托方面存在瑕疵。",
        embedding_text="招标和项目委托 委托方面存在瑕疵",
        page_start=14,
        page_end=14,
        heading_path=["编制流程规范性核查", "评估结果"],
        parent_id=specific_parent.id,
        object_metadata={},
    )
    session.commit()

    service = RetrievalService(
        session=session,
        embedding_client=FakeAnyEmbeddingClient(),
        vector_store=FakeVectorStore(
            [
                hit(
                    generic_child.id,
                    0.74,
                    parent_id=str(generic_parent.id),
                    object_type="paragraph_chunk",
                    page_start="53",
                )
            ]
        ),
        rag_settings=RagSettings(retrieval_top_k=1, final_top_k=2),
    )

    result = service.retrieve(
        project_id=str(ids["project"].id),
        question="招标和项目委托方面存在什么问题？",
    )

    assert result.final_contexts[0].object_id == specific_child.id


def test_retrieval_expands_table_context_with_neighboring_paragraph_for_mixed_questions():
    session = make_session()
    ids = seed_retrieval_objects(session)
    paragraph = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="paragraph_chunk",
        display_text="村庄规划编制进度方面，全市共1282个村庄已启动规划编制。",
        embedding_text="村庄规划编制进度 全市 已启动规划编制",
        page_start=7,
        page_end=8,
        heading_path=["总体概况"],
        object_metadata={},
    )
    table = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="table_object",
        display_text="表1 各县市区村庄规划编制进度自主上报表",
        embedding_text="村庄规划编制进度 自主上报表",
        page_start=8,
        page_end=8,
        heading_path=["总体概况"],
        object_metadata={"caption": "表1 各县市区村庄规划编制进度自主上报表"},
    )
    table_vector = add_object(
        session,
        project_id=ids["project"].id,
        file_id=ids["file"].id,
        object_type="table_vector",
        display_text="表1 各县市区村庄规划编制进度自主上报表",
        embedding_text="表1 各县市区村庄规划编制进度自主上报表",
        page_start=8,
        page_end=8,
        heading_path=["总体概况"],
        target_object_id=table.id,
        object_metadata={},
    )
    session.commit()

    service = RetrievalService(
        session=session,
        embedding_client=FakeAnyEmbeddingClient(),
        vector_store=FakeVectorStore(
            [
                hit(
                    table_vector.id,
                    0.83,
                    target_object_id=str(table.id),
                    object_type="table_vector",
                    vector_type="title",
                )
            ]
        ),
        rag_settings=RagSettings(retrieval_top_k=1, final_top_k=3),
    )

    result = service.retrieve(
        project_id=str(ids["project"].id),
        question="全市村庄规划编制进度自主上报情况是什么？",
    )

    assert {context.object_id for context in result.final_contexts[:2]} == {
        table.id,
        paragraph.id,
    }


def test_retrieval_deduplicates_final_contexts_from_repeated_table_hits():
    session = make_session()
    ids = seed_retrieval_objects(session)
    service = RetrievalService(
        session=session,
        embedding_client=FakeAnyEmbeddingClient(),
        vector_store=FakeVectorStore(
            [
                hit(
                    ids["table_05_title"].id,
                    0.9,
                    target_object_id=str(ids["table_05"].id),
                    object_type="table_vector",
                    vector_type="title",
                ),
                hit(
                    ids["table_05_schema"].id,
                    0.88,
                    target_object_id=str(ids["table_05"].id),
                    object_type="table_vector",
                    vector_type="schema",
                ),
                hit(ids["table_05"].id, 0.86, object_type="table_object"),
            ]
        ),
        rag_settings=RagSettings(retrieval_top_k=3, final_top_k=4),
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="表5是什么？")

    object_ids = [context.object_id for context in result.final_contexts]
    assert object_ids.count(ids["table_05"].id) == 1


def test_retrieval_returns_no_contexts_when_all_hits_are_below_evidence_threshold():
    session = make_session()
    ids = seed_retrieval_objects(session)
    service = RetrievalService(
        session=session,
        embedding_client=FakeAnyEmbeddingClient(),
        vector_store=FakeVectorStore(
            [
                hit(
                    ids["table_05_title"].id,
                    0.05,
                    target_object_id=str(ids["table_05"].id),
                    object_type="table_vector",
                    vector_type="title",
                )
            ]
        ),
        rag_settings=RagSettings(retrieval_top_k=1, final_top_k=2),
    )

    result = service.retrieve(project_id=str(ids["project"].id), question="火星基地建设有什么要求？")

    assert result.final_contexts == []
    assert result.sources == []
