from types import SimpleNamespace

import pytest

from application.data_access.fact_queries import (
    get_dataset_fields,
    get_fact_query,
    get_search_facts_query,
)

FACT_HASH = "a" * 64


def entity_model(
    name="Abbotswood Shaw", prefix="ancient-woodland", reference="1481207"
):
    return SimpleNamespace(name=name, prefix=prefix, reference=reference)


def provenance_document(facts=None, statements=None):
    return {
        "entity": 1,
        "dataset": "ancient-woodland",
        "facts": facts if facts is not None else [],
        "statements": statements if statements is not None else [],
        "resources": [],
        "endpoints": [],
    }


def fact_row(value, field="end-date", **overrides):
    return {"fact": FACT_HASH, "field": field, "value": value, **overrides}


@pytest.fixture
def mock_provenance(mocker):
    return mocker.patch("application.data_access.fact_queries.get_entity_provenance")


@pytest.fixture(autouse=True)
def mock_entity_identity(mocker):
    mocker.patch(
        "application.data_access.fact_queries.get_entity_query",
        return_value=(entity_model(), None, None),
    )


@pytest.mark.parametrize("value", ["", "2026-10-15", "0"])
def test_fact_values_are_preserved(mock_provenance, value):
    mock_provenance.return_value = provenance_document(facts=[fact_row(value)])

    fact = get_fact_query(FACT_HASH, "ancient-woodland", entity=1)

    assert fact is not None
    assert fact.value == value
    assert fact.reference_entity is None


def test_zero_reference_entity_is_preserved(mock_provenance):
    mock_provenance.return_value = provenance_document(
        facts=[fact_row("", **{"reference-entity": 0})]
    )

    fact = get_fact_query(FACT_HASH, "ancient-woodland", entity=1)

    assert fact is not None
    assert fact.reference_entity == 0


def test_null_fact_value_is_preserved(mock_provenance):
    """A superseded geometry fact keeps its statements but has a null value."""
    mock_provenance.return_value = provenance_document(facts=[fact_row(None)])

    fact = get_fact_query(FACT_HASH, "ancient-woodland", entity=1)

    assert fact is not None
    assert fact.value is None


def test_fact_not_found_in_document_returns_none(mock_provenance):
    mock_provenance.return_value = provenance_document(facts=[])

    assert get_fact_query(FACT_HASH, "ancient-woodland", entity=1) is None


def test_fact_not_found_when_dataset_does_not_match_document(mock_provenance):
    mock_provenance.return_value = provenance_document(facts=[fact_row("")])

    assert get_fact_query(FACT_HASH, "wrong-dataset", entity=1) is None


def test_fact_not_found_when_document_has_no_dataset_key(mock_provenance):
    """A malformed document can't confirm a dataset match, so it's treated as not found."""
    document = provenance_document(facts=[fact_row("")])
    del document["dataset"]
    mock_provenance.return_value = document

    assert get_fact_query(FACT_HASH, "ancient-woodland", entity=1) is None


def test_search_facts_not_found_when_dataset_does_not_match_document(mock_provenance):
    mock_provenance.return_value = provenance_document(facts=[fact_row("")])

    assert get_search_facts_query({"entity": 1, "dataset": "wrong-dataset"}) is None


def test_no_provenance_document_returns_none(mock_provenance):
    mock_provenance.return_value = None

    assert get_fact_query(FACT_HASH, "ancient-woodland", entity=1) is None
    assert get_search_facts_query({"entity": 1, "dataset": "ancient-woodland"}) is None


def test_fact_resources_and_dates_derived_from_statements(mock_provenance):
    mock_provenance.return_value = provenance_document(
        facts=[fact_row("Example building", field="name")],
        statements=[
            {"fact": FACT_HASH, "resource": "older", "entry-date": "2021-05-26"},
            {"fact": FACT_HASH, "resource": "newer", "entry-date": "2022-03-23"},
        ],
    )

    fact = get_fact_query(FACT_HASH, "ancient-woodland", entity=1)

    assert fact is not None
    assert str(fact.earliest_entry_date) == "2021-05-26"
    assert str(fact.latest_entry_date) == "2022-03-23"
    assert fact.latest_resource == "newer"


def test_search_facts_includes_null_value_facts(mock_provenance):
    """A superseded geometry fact (null value) must not be dropped from the list."""
    mock_provenance.return_value = provenance_document(
        facts=[
            fact_row("Example building", field="name", fact="b" * 64),
            fact_row(None, field="geometry", fact="c" * 64),
        ]
    )

    facts = get_search_facts_query({"entity": 1, "dataset": "ancient-woodland"})

    assert facts is not None
    assert [(fact.field, fact.value) for fact in facts] == [
        ("name", "Example building"),
        ("geometry", None),
    ]


def test_search_facts_skips_unbuildable_rows_without_dropping_others(mock_provenance):
    """One malformed fact row must not take the rest of the entity's facts down with it."""
    malformed_row = {"fact": "d" * 64}  # missing required "field"/"value" keys
    mock_provenance.return_value = provenance_document(
        facts=[
            fact_row("Example building", field="name", fact="b" * 64),
            malformed_row,
        ]
    )

    facts = get_search_facts_query({"entity": 1, "dataset": "ancient-woodland"})

    assert facts is not None
    assert [(fact.field, fact.value) for fact in facts] == [
        ("name", "Example building")
    ]


def test_search_facts_filters_by_requested_fields(mock_provenance):
    mock_provenance.return_value = provenance_document(
        facts=[
            fact_row("Example building", field="name", fact="b" * 64),
            fact_row("", field="end-date"),
        ]
    )

    facts = get_search_facts_query(
        {"entity": 1, "dataset": "ancient-woodland", "field": ["name"]}
    )

    assert facts is not None
    assert [(fact.field, fact.value) for fact in facts] == [
        ("name", "Example building")
    ]


def test_search_facts_returns_all_fields_when_none_requested(mock_provenance):
    mock_provenance.return_value = provenance_document(
        facts=[
            fact_row("Example building", field="name", fact="b" * 64),
            fact_row("", field="end-date"),
        ]
    )

    facts = get_search_facts_query({"entity": 1, "dataset": "ancient-woodland"})

    assert facts is not None
    assert [(fact.field, fact.value) for fact in facts] == [
        ("name", "Example building"),
        ("end-date", ""),
    ]


def test_get_dataset_fields_dedupes_fields_from_document(mock_provenance):
    mock_provenance.return_value = provenance_document(
        facts=[
            fact_row("a", field="name", fact="b" * 64),
            fact_row("b", field="name", fact="c" * 64),
            fact_row("", field="end-date"),
        ]
    )

    fields = get_dataset_fields(entity=1)

    assert fields is not None
    assert sorted(field.field for field in fields) == ["end-date", "name"]


def test_get_dataset_fields_returns_none_without_document(mock_provenance):
    mock_provenance.return_value = None

    assert get_dataset_fields(entity=1) is None
