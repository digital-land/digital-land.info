import json
import logging

from typing import List, Optional

import redis

from application.core.models import FactModel, DatasetFieldModel
from application.data_access.entity_provenance_queries import get_entity_provenance
from application.data_access.entity_queries import get_entity_query

logger = logging.getLogger(__name__)


def _entity_identity(entity: int):
    entity_model, _, _ = get_entity_query(entity)
    if entity_model is None:
        return None, None, None
    return entity_model.name, entity_model.prefix, entity_model.reference


def _fact_statements(
    document: dict,
    fact: str,
) -> List[dict]:
    """Statements asserting this fact, newest entry-date first."""
    statements = [s for s in document.get("statements", []) if s.get("fact") == fact]
    statements.sort(key=lambda s: s.get("entry-date") or "", reverse=True)
    return statements


def _latest_entry_date(statements: List[dict]) -> Optional[str]:
    entry_dates = [s["entry-date"] for s in statements if s.get("entry-date")]
    return max(entry_dates) if entry_dates else None


def get_dataset_fields(
    entity: int,
    redis_client: Optional[redis.Redis] = None,
) -> Optional[List[DatasetFieldModel]]:
    document = get_entity_provenance(redis_client, entity)
    if document is None:
        return None

    try:
        fields = sorted({f["field"] for f in document.get("facts", [])})
        return [DatasetFieldModel(field=field) for field in fields]
    except Exception as e:
        logger.warning(e)
        return None


def get_fact_query(
    fact: str,
    dataset: str,
    entity: int,
    redis_client: Optional[redis.Redis] = None,
) -> Optional[FactModel]:
    document = get_entity_provenance(redis_client, entity)
    if document is None:
        return None

    if document.get("dataset") != dataset:
        return None

    fact_row = next(
        (f for f in document.get("facts", []) if f.get("fact") == fact), None
    )
    if fact_row is None:
        return None

    statements = _fact_statements(document, fact)
    entry_dates = [s["entry-date"] for s in statements if s.get("entry-date")]
    resources = [
        {"resource": s.get("resource"), "entry_date": s.get("entry-date")}
        for s in statements
    ]
    entity_name, entity_prefix, entity_reference = _entity_identity(entity)

    try:
        return FactModel(
            fact=fact_row["fact"],
            entity=entity,
            reference_entity=fact_row.get("reference-entity"),
            field=fact_row["field"],
            value=fact_row["value"],
            entity_name=entity_name,
            entity_prefix=entity_prefix,
            entity_reference=entity_reference,
            earliest_entry_date=min(entry_dates) if entry_dates else None,
            latest_entry_date=max(entry_dates) if entry_dates else None,
            latest_resource=statements[0].get("resource") if statements else None,
            resources=json.dumps(resources),
        )
    except Exception as e:
        logger.warning(e)
        return None


def get_search_facts_query(
    query_params: dict,
    redis_client: Optional[redis.Redis] = None,
) -> Optional[List[FactModel]]:
    """
    Retrieve all facts for a single entity, optionally filtered to a list of fields.
    """
    entity = query_params["entity"]
    document = get_entity_provenance(redis_client, entity)
    if document is None:
        return None

    if document.get("dataset") != query_params.get("dataset"):
        return None

    fact_rows = document.get("facts", [])
    requested_fields = query_params.get("field")
    if requested_fields:
        fact_rows = [f for f in fact_rows if f.get("field") in requested_fields]

    entity_name, entity_prefix, entity_reference = (
        _entity_identity(entity) if fact_rows else (None, None, None)
    )

    facts = []
    for fact_row in fact_rows:
        try:
            facts.append(
                FactModel(
                    fact=fact_row["fact"],
                    entity=entity,
                    reference_entity=fact_row.get("reference-entity"),
                    field=fact_row["field"],
                    value=fact_row["value"],
                    entity_name=entity_name,
                    entity_prefix=entity_prefix,
                    entity_reference=entity_reference,
                    latest_entry_date=_latest_entry_date(
                        _fact_statements(document, fact_row["fact"])
                    ),
                )
            )
        except Exception as e:
            logger.warning(e)
    return facts
