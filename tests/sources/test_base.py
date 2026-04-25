import json

import boto3
import pytest
from moto import mock_aws

from user360.sources.base import Source, load_secret


def test_source_is_abstract():
    with pytest.raises(TypeError):
        Source({})


def test_subclass_must_set_class_attrs():
    class Bad(Source):
        def fetch_all(self): yield from []
        def fetch_one(self, email): yield from []
        def transform(self, raw): return {}
    with pytest.raises(NotImplementedError):
        Bad({})


def test_subclass_with_attrs_instantiates():
    class Good(Source):
        source_name = "test"
        table_name = "users"
        def fetch_all(self): yield from []
        def fetch_one(self, email): yield from []
        def transform(self, raw): return {}
    s = Good({"k": "v"})
    assert s.secret == {"k": "v"}


@mock_aws
def test_load_secret_returns_parsed_json():
    sm = boto3.client("secretsmanager", region_name="us-east-1")
    sm.create_secret(Name="user360/okta", SecretString=json.dumps({"domain": "example.okta.com", "token": "t"}))
    out = load_secret("user360/okta")
    assert out == {"domain": "example.okta.com", "token": "t"}
