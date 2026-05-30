from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import repositories
from app.db import get_session
from app.models import KnowledgeObject
from app.schemas import LinkedObjectSummary, ObjectDetail


router = APIRouter(prefix="/objects", tags=["objects"])


def _linked_summary(obj: KnowledgeObject | None) -> LinkedObjectSummary | None:
    if obj is None:
        return None
    return LinkedObjectSummary(
        id=obj.id,
        object_type=obj.object_type,
        display_text=obj.display_text,
    )


@router.get("/{object_id}", response_model=ObjectDetail)
def get_object(
    object_id: int,
    session: Session = Depends(get_session),
) -> ObjectDetail:
    obj = repositories.fetch_object_detail(session, object_id)
    if obj is None:
        raise HTTPException(status_code=404, detail="Object not found")

    linked_parent = None
    if obj.parent_id is not None:
        linked_parent = repositories.fetch_project_object(
            session, obj.project_id, obj.parent_id
        )

    linked_target = None
    if obj.target_object_id is not None:
        linked_target = repositories.fetch_project_object(
            session, obj.project_id, obj.target_object_id
        )

    return ObjectDetail(
        id=obj.id,
        object_type=obj.object_type,
        display_text=obj.display_text,
        embedding_text=obj.embedding_text,
        page_start=obj.page_start,
        page_end=obj.page_end,
        heading_path=obj.heading_path,
        parent_id=linked_parent.id if linked_parent is not None else None,
        target_object_id=linked_target.id if linked_target is not None else None,
        metadata=obj.object_metadata,
        linked_parent=_linked_summary(linked_parent),
        linked_target=_linked_summary(linked_target),
    )
