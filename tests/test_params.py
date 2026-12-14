import dataclasses

import pytest

from truenas_installer.params import parse


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Child:
    netmask: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Parent:
    name: str
    child: Child | None
    children: list[Child] = dataclasses.field(default_factory=list)


def test__parse__valid():
    assert parse(Parent, {"name": "a", "child": None, "children": [{"netmask": 24}]}) == Parent(
        name="a", child=None, children=[Child(netmask=24)],
    )


@pytest.mark.parametrize("value,error", [
    ([], "params must be an object"),
    ({"child": None}, "params.name is required"),
    ({"name": "a", "child": None, "extra": 1}, "params.extra is not a known field"),
    ({"name": 1, "child": None}, "params.name must be of type str"),
    ({"name": "a", "child": {"netmask": True}}, "params.child.netmask must be of type int"),
    ({"name": "a", "child": None, "children": None}, "params.children must be a list"),
    ({"name": "a", "child": None, "children": [{}]}, r"params.children\[0\].netmask is required"),
])
def test__parse__invalid(value, error):
    with pytest.raises(ValueError, match=error):
        parse(Parent, value)
