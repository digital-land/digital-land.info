import logging

from fastapi.exceptions import HTTPException, RequestValidationError

from unittest.mock import MagicMock
from pydantic import BaseModel
import pytest
from application.routers.fact import (
    _convert_model_to_dict,
    get_fact,
    search_facts,
    validate_fact_dataset_query_filters,
    validate_fact_query_filters,
)
from application.core.models import (
    DatasetFieldModel,
    EntityModel,
    FactModel,
    DatasetModel,
)
from application.search.filters import (
    FactDatasetQueryFilters,
    FactQueryFilters,
    FactPathParams,
)
from starlette.datastructures import QueryParams


class EmptyModel(BaseModel):
    pass


@pytest.mark.parametrize(
    "validator", [validate_fact_dataset_query_filters, validate_fact_query_filters]
)
def test_fact_validation_passes_database_and_redis(mocker, validator):
    names = mocker.patch(
        "application.routers.fact.get_dataset_names", return_value=["listed-building"]
    )
    request = MagicMock()
    request.query_params = QueryParams(dataset="listed-building", entity="1")
    session, redis = MagicMock(), MagicMock()
    result = validator(request, session=session, redis=redis)
    assert result.dataset == "listed-building"
    db = names.call_args.args[0]
    assert db.session is session
    assert db.redis is redis


def test_convert_model_to_dict_single_model():
    model = EmptyModel()
    result = _convert_model_to_dict(model)
    assert result == {}


def test_convert_model_to_dict_list_of_model():
    models = [EmptyModel(), EmptyModel(), EmptyModel()]
    result = _convert_model_to_dict(models)
    assert result == [{}, {}, {}]


def test_convert_model_handles_empty_list():
    models = []
    result = _convert_model_to_dict(models)
    assert result == []


def test_convert_model_handles_none():
    models = None
    result = _convert_model_to_dict(models)
    assert result == []


# create fixture that represents the fact models returned by get_fact_query
@pytest.fixture
def query_params(mocker):
    # need to mock validation so dataset isn't queried
    mocker.patch(
        "application.search.validators.get_dataset_names",
        return_value=["ancient-woodland"],
    )
    output = FactDatasetQueryFilters(dataset="ancient-woodland")
    return output


@pytest.fixture
def path_params(mocker):
    # need to mock validation so dataset isn't queried
    output = FactPathParams(
        fact="180b185fbe277e7ae6d0da63b57eb46549d21fd6424e9890c4cd73f9490dde93"
    )
    return output


def test_get_fact_no_fact_returned_for_html(mocker, query_params, path_params):
    mocker.patch("application.routers.fact.get_fact_query", return_value=None)
    mocker.patch("application.routers.fact.get_dataset_query", return_value=None)
    request = MagicMock()
    request.query_params = QueryParams(entity="1")
    try:
        get_fact(
            request=request,
            path_params=path_params,
            query_filters=query_params,
            extension=None,
            session=MagicMock(),
            redis=MagicMock(),
        )
        assert False, "Expected HTTPException to be raised"
    except HTTPException:
        assert True


def test_get_fact_no_facts_returned_for_json(mocker, query_params, path_params):
    mocker.patch("application.routers.fact.get_fact_query", return_value=None)
    request = MagicMock()
    request.query_params = QueryParams(entity="1")
    extension = MagicMock()
    extension.value = "json"
    try:
        get_fact(
            request=request,
            path_params=path_params,
            query_filters=query_params,
            extension=extension,
            session=MagicMock(),
            redis=MagicMock(),
        )
        assert False, "Expected HTTPException to be raised"
    except HTTPException:
        assert True


def test_get_fact_no_entity_in_request_returns_404(mocker, query_params, path_params):
    """
    The provenance document is keyed by entity, so a request for a fact with
    no entity query param (e.g. a link published before this param existed)
    can't be resolved, and is treated the same as "not found".
    """
    get_fact_query_mock = mocker.patch("application.routers.fact.get_fact_query")
    request = MagicMock()
    request.query_params = QueryParams()
    with pytest.raises(HTTPException) as exc_info:
        get_fact(
            request=request,
            path_params=path_params,
            query_filters=query_params,
            extension=None,
            session=MagicMock(),
            redis=MagicMock(),
        )
    assert exc_info.value.status_code == 404
    get_fact_query_mock.assert_not_called()


def test_get_fact_geojson_extension_is_rejected(mocker, query_params, path_params):
    get_fact_query_mock = mocker.patch("application.routers.fact.get_fact_query")
    request = MagicMock()
    request.query_params = QueryParams(entity="1")
    extension = MagicMock()
    extension.value = "geojson"
    with pytest.raises(HTTPException) as exc_info:
        get_fact(
            request=request,
            path_params=path_params,
            query_filters=query_params,
            extension=extension,
            session=MagicMock(),
            redis=MagicMock(),
        )
    assert exc_info.value.status_code == 406
    get_fact_query_mock.assert_not_called()


@pytest.fixture
def single_fact_model():
    output = FactModel(
        fact="180b185fbe277e7ae6d0da63b57eb46549d21fd6424e9890c4cd73f9490dde93",
        entity=110000000,
        reference_entity=None,
        field="name",
        value="Abbotswood Shaw",
        entity_name="Abbotswood Shaw",
        entity_prefix="ancient-woodland",
        entity_reference="1481207",
        earliest_entry_date="2021-05-26",
        latest_entry_date="2022-03-23",
        latest_resource="80709f042768e421a82f4aaa523f34b837e77af71b4c8afcd7f4f05938e9e98b",
        resources=(
            "["
            '{"resource":"80709f042768e421a82f4aaa523f34b837e77af71b4c8afcd7f4f05938e9e98b","entry_date":"2022-03-23"},'
            '{"resource":"87a4898736b177e886dc0722c3403b12989a563c272a6c55a70be1e4a307f94c","entry_date":"2021-12-01"},'
            '{"resource":"89632d544d34d2745cbfc2ec034fbdae2a74c235ea07acd67d920c4cebddc3c0","entry_date":"2021-05-26"}'
            "]"
        ),
    )
    return output


def test_get_fact_fact_returned_for_html(
    mocker, single_fact_model, query_params, path_params
):
    session = MagicMock()

    def fetch_fact(*args, **kwargs):
        dataset_lookup.assert_called_once_with(session, query_params.dataset)
        session.__exit__.assert_called_once_with(None, None, None)
        return single_fact_model

    mocker.patch("application.routers.fact.get_fact_query", side_effect=fetch_fact)
    dataset_model = DatasetModel(name="Ancient Woodland", dataset="ancient-woodland")
    dataset_lookup = mocker.patch(
        "application.routers.fact.get_dataset_query", return_value=dataset_model
    )
    request = MagicMock()
    request.query_params = QueryParams(entity="110000000")
    result = get_fact(
        request=request,
        path_params=path_params,
        query_filters=query_params,
        extension=None,
        session=session,
        redis=MagicMock(),
    )
    # check response code and response type are correct
    assert (
        result.status_code == 200
    ), f"result status code should be 200 not {result.status_code}"
    try:
        result.template.render(result.context)
    except Exception:
        logging.warning(f"context: {result.context}")
        assert False, "template unable to render, missing variable(s) from context"


def test_get_fact_fact_returned_for_json(
    mocker, single_fact_model, query_params, path_params
):
    mocker.patch(
        "application.routers.fact.get_fact_query", return_value=single_fact_model
    )
    request = MagicMock()
    request.query_params = QueryParams(entity="110000000")
    extension = MagicMock()
    extension.value = "json"
    result = get_fact(
        request=request,
        path_params=path_params,
        query_filters=query_params,
        extension=extension,
        session=MagicMock(),
        redis=MagicMock(),
    )
    assert isinstance(
        result, dict
    ), f"{type(result)} is expected to be a python dictionary"


@pytest.fixture
def multiple_fact_models(mocker):
    model_1 = FactModel(
        fact="180b185fbe277e7ae6d0da63b57eb46549d21fd6424e9890c4cd73f9490dde93",
        entity=110000000,
        reference_entity=None,
        field="name",
        value="Abbotswood Shaw",
        entity_name="Abbotswood Shaw",
        entity_prefix="ancient-woodland",
        entity_reference="1481207",
        earliest_entry_date="2021-05-26",
        latest_entry_date="2022-03-23",
        latest_resource="80709f042768e421a82f4aaa523f34b837e77af71b4c8afcd7f4f05938e9e98b",
        resources=(
            "["
            '{"resource":"80709f042768e421a82f4aaa523f34b837e77af71b4c8afcd7f4f05938e9e98b","entry_date":"2022-03-23"},'
            '{"resource":"87a4898736b177e886dc0722c3403b12989a563c272a6c55a70be1e4a307f94c","entry_date":"2021-12-01"},'
            '{"resource":"89632d544d34d2745cbfc2ec034fbdae2a74c235ea07acd67d920c4cebddc3c0","entry_date":"2021-05-26"}'
            "]"
        ),
    )

    model_2 = FactModel(
        fact="180b185fbe277e7ae6d0da63b57eb46549d21fd6424e9890c4cd73f9490dde93",
        entity=110000000,
        reference_entity=None,
        field="reference",
        value="1481207",
        entity_name="Abbotswood Shaw",
        entity_prefix="ancient-woodland",
        entity_reference="1481207",
        earliest_entry_date="2021-05-26",
        latest_entry_date="2022-03-23",
        latest_resource="80709f042768e421a82f4aaa523f34b837e77af71b4c8afcd7f4f05938e9e98b",
        resources=(
            "["
            '{"resource":"80709f042768e421a82f4aaa523f34b837e77af71b4c8afcd7f4f05938e9e98b","entry_date":"2022-03-23"},'
            '{"resource":"87a4898736b177e886dc0722c3403b12989a563c272a6c55a70be1e4a307f94c","entry_date":"2021-12-01"},'
            '{"resource":"89632d544d34d2745cbfc2ec034fbdae2a74c235ea07acd67d920c4cebddc3c0","entry_date":"2021-05-26"}'
            "]"
        ),
    )
    return [model_1, model_2]


@pytest.fixture
def multiple_dataset_field_models():
    output = [
        DatasetFieldModel(field="geometry"),
        DatasetFieldModel(field="name"),
        DatasetFieldModel(field="reference"),
    ]
    return output


@pytest.fixture
def single_entity_model():
    output = EntityModel(
        entity=11000000,
        entry_date="2022-03-23",
        name="Abbotswood Shaw",
        reference="1481207",
        dataset="ancient-woodland",
        prefix="ancient-woodland",
    )
    return output


@pytest.fixture
def search_query_parameters(mocker):
    # need to mock validation so dataset isn't queried
    def return_value(cls, dataset: str):
        return dataset

    mocker.patch(
        "application.search.validators.get_dataset_names",
        return_value=["ancient-woodland"],
    )
    output = FactQueryFilters(
        dataset="ancient-woodland", entity=110000000, field=["name", "reference"]
    )
    return output


def test_search_facts_no_facts_returned_html(
    mocker, search_query_parameters, multiple_dataset_field_models, single_entity_model
):
    mocker.patch("application.routers.fact.get_search_facts_query", return_value=[])
    mocker.patch(
        "application.routers.fact.get_dataset_fields",
        return_value=multiple_dataset_field_models,
    )
    mocker.patch(
        "application.routers.fact.get_entity_query",
        return_value=(single_entity_model, None, None),
    )
    request = MagicMock()
    result = search_facts(
        request=request,
        query_filters=search_query_parameters,
        extension=None,
        redis=MagicMock(),
    )
    # check response code and response type are correct
    assert (
        result.status_code == 200
    ), f"result status code should be 200 not {result.status_code}"
    try:
        result.template.render(result.context)
    except Exception:
        logging.warning(f"context: {result.context}")
        assert False, "template unable to render, missing variable(s) from context"


def test_search_facts_no_facts_returned_json(
    mocker, search_query_parameters, multiple_dataset_field_models, single_entity_model
):
    mocker.patch("application.routers.fact.get_search_facts_query", return_value=[])
    mocker.patch(
        "application.routers.fact.get_dataset_fields",
        return_value=multiple_dataset_field_models,
    )
    mocker.patch(
        "application.routers.fact.get_entity_query",
        return_value=(single_entity_model, None, None),
    )

    request = MagicMock()
    extension = MagicMock()
    extension.value = "json"
    result = search_facts(
        request=request,
        query_filters=search_query_parameters,
        extension=extension,
        redis=MagicMock(),
    )
    # check response code and response type are correct
    assert isinstance(result, list), f"{type(result)} is expected to be a python list"


def test_search_facts_multiple_facts_returned_html(
    mocker, multiple_fact_models, search_query_parameters, multiple_dataset_field_models
):
    mocker.patch(
        "application.routers.fact.get_search_facts_query",
        return_value=multiple_fact_models,
    )
    mocker.patch(
        "application.routers.fact.get_dataset_fields",
        return_value=multiple_dataset_field_models,
    )
    get_entity_query_mock = MagicMock()
    get_entity_query_mock.return_value = (None, None, None)
    mocker.patch("application.routers.fact.get_entity_query", get_entity_query_mock)
    request = MagicMock()
    result = search_facts(
        request=request,
        query_filters=search_query_parameters,
        extension=None,
        redis=MagicMock(),
    )
    # check response code and response type are correct
    assert (
        result.status_code == 200
    ), f"result status code should be 200 not {result.status_code}"
    get_entity_query_mock.assert_not_called()
    try:
        result.template.render(result.context)
    except Exception:
        logging.warning(f"context: {result.context}")
        assert False, "template unable to render, missing variable(s) from context"


def test_search_facts_multiple_facts_returned_json(
    mocker, multiple_fact_models, search_query_parameters, multiple_dataset_field_models
):
    mocker.patch("application.routers.fact.get_search_facts_query", return_value=[])
    mocker.patch(
        "application.routers.fact.get_dataset_fields",
        return_value=multiple_dataset_field_models,
    )
    get_entity_query_mock = MagicMock()
    get_entity_query_mock.return_value = (None, None, None)
    mocker.patch("application.routers.fact.get_entity_query", get_entity_query_mock)
    request = MagicMock()
    extension = MagicMock()
    extension.value = "json"
    result = search_facts(
        request=request,
        query_filters=search_query_parameters,
        extension=extension,
        redis=MagicMock(),
    )
    # check get_entity_query isn;t being called
    get_entity_query_mock.assert_not_called()
    assert isinstance(result, list), f"{type(result)} is expected to be a python list"


def test_validate_fact_dataset_query_filters_rejects_a_retired_dataset(mocker):
    mocker.patch(
        "application.routers.fact.get_dataset_names",
        return_value=["design-code-characteristic"],
    )
    request = MagicMock()
    request.query_params = QueryParams(dataset="design-code-category")

    with pytest.raises(RequestValidationError) as exc_info:
        validate_fact_dataset_query_filters(
            request=request,
            session=MagicMock(),
        )

    assert "Requested datasets do not exist: design-code-category." in str(
        exc_info.value
    )
