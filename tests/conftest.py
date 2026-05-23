"""Shared test fixtures (LLD §13/§15): a controlled DB and a scripted FakeLLM."""

from __future__ import annotations

import sqlite3

import pytest

from nl2sql.llm.base import LLMClient

# Known fixture rows across all three departments, so tests can assert that the
# department guardrail isolates exactly one. Counts: Sales=2, Marketing=1, Engineering=3.
_EMPLOYEES = [
    # (EmployeeId, Name, Department, Role, EmploymentStartDate, SalaryAmount, YearlyBonusAmount)
    (1, "Alice Sales", "Sales", "Account Executive", "2022-01-10", 80000.0, 5000.0),
    (2, "Bob Sales", "Sales", "Sales Rep", "2024-03-01", 60000.0, 2000.0),
    (3, "Carol Mktg", "Marketing", "Marketer", "2021-06-15", 70000.0, 3000.0),
    (4, "Dan Eng", "Engineering", "Software Engineer", "2023-09-20", 120000.0, 10000.0),
    (5, "Eve Eng", "Engineering", "Senior Engineer", "2020-02-02", 150000.0, 15000.0),
    (6, "Frank Eng", "Engineering", "Software Engineer", "2024-11-11", 110000.0, None),
]
_CERTIFICATIONS = [
    # (CertificationId, EmployeeId, CertificationName, DateAchieved)
    (1, 1, "Salesforce Admin", "2022-05-01"),
    (2, 4, "AWS Solutions Architect", "2023-10-01"),
    (3, 5, "AWS Developer", "2021-01-01"),
]
_BENEFITS = [
    # (BenefitId, EmployeeId, BenefitsPackage, RemainingBalance)
    (1, 1, "Gold", 1000.0),
    (2, 3, "Silver", 500.0),
    (3, 4, "Gold", 2000.0),
    (4, 5, "Platinum", 3000.0),
]

# Per-department employee counts derived from the fixture above.
DEPT_EMPLOYEE_COUNTS = {"Sales": 2, "Marketing": 1, "Engineering": 3}


@pytest.fixture
def temp_db(tmp_path) -> str:
    """Build a SQLite file with known rows across all departments; return its path."""
    path = tmp_path / "test_employees.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE Employee (
            EmployeeId INTEGER PRIMARY KEY,
            Name TEXT NOT NULL,
            Department TEXT NOT NULL,
            Role TEXT NOT NULL,
            EmploymentStartDate TEXT NOT NULL,
            SalaryAmount REAL NOT NULL,
            YearlyBonusAmount REAL
        );
        CREATE TABLE Certification (
            CertificationId INTEGER PRIMARY KEY,
            EmployeeId INTEGER NOT NULL REFERENCES Employee(EmployeeId),
            CertificationName TEXT NOT NULL,
            DateAchieved TEXT NOT NULL
        );
        CREATE TABLE Benefits (
            BenefitId INTEGER PRIMARY KEY,
            EmployeeId INTEGER NOT NULL REFERENCES Employee(EmployeeId),
            BenefitsPackage TEXT NOT NULL,
            RemainingBalance REAL NOT NULL
        );
        """
    )
    conn.executemany("INSERT INTO Employee VALUES (?,?,?,?,?,?,?)", _EMPLOYEES)
    conn.executemany("INSERT INTO Certification VALUES (?,?,?,?)", _CERTIFICATIONS)
    conn.executemany("INSERT INTO Benefits VALUES (?,?,?,?)", _BENEFITS)
    conn.commit()
    conn.close()
    return str(path)


class FakeLLM(LLMClient):
    """An ``LLMClient`` returning scripted responses in order, recording prompts."""

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []  # (system_prompt, user_prompt) per call

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        if not self._responses:
            raise AssertionError("FakeLLM ran out of scripted responses")
        return self._responses.pop(0)


@pytest.fixture
def fake_llm_factory():
    """Return a builder so each test scripts its own FakeLLM responses."""
    return FakeLLM
