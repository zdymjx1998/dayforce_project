"""Unit tests for department.py (LLD §15)."""

import random

import pytest

from nl2sql.entity.department import Department, select_department


def test_forced_returns_that_department():
    assert select_department(forced="Engineering") is Department.ENGINEERING


def test_invalid_forced_raises_value_error():
    with pytest.raises(ValueError):
        select_department(forced="Legal")


def test_seeded_rng_is_deterministic():
    a = select_department(rng=random.Random(42))
    b = select_department(rng=random.Random(42))
    assert a is b


def test_result_always_within_enum():
    for seed in range(20):
        assert select_department(rng=random.Random(seed)) in set(Department)
