"""Unit tests for prompt.py (LLD §15)."""

from nl2sql.utils.prompt import build_system_prompt

SCHEMA = (
    "v_employee(EmployeeId INTEGER, Name TEXT, Department TEXT)\n"
    "v_certification(CertificationId INTEGER, Department TEXT)\n"
    "v_benefits(BenefitId INTEGER, Department TEXT)"
)


def test_system_prompt_contains_all_view_names_and_no_sql():
    prompt = build_system_prompt(SCHEMA)
    for view in ("v_employee", "v_certification", "v_benefits"):
        assert view in prompt
    assert "NO_SQL" in prompt


def test_system_prompt_does_not_mention_base_tables():
    # The schema block embeds only views; the rules text must not name base tables.
    # (We exclude the embedded schema, whose column names like "EmployeeId" legitimately
    # contain these substrings.)
    rules = build_system_prompt(SCHEMA).split(SCHEMA, 1)[1]
    for base in ("Employee", "Certification", "Benefits"):
        assert base not in rules
