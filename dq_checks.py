"""OMOP-style data-quality checks (Achilles-inspired) + example cohort SQL."""
import sqlite3
from pathlib import Path

HERE = Path(__file__).parent


def run_checks(db_path=HERE / "omop" / "omop.db"):
    con = sqlite3.connect(db_path)
    q = lambda sql: con.execute(sql).fetchone()[0]
    checks = []

    def add(name, failures, total, threshold_pct=0.0):
        pct = round(100 * failures / total, 2) if total else 0.0
        checks.append({"check": name, "failures": int(failures), "total": int(total),
                       "failure_pct": pct, "passed": pct <= threshold_pct})

    n_meas = q("SELECT COUNT(*) FROM measurement")
    n_visit = q("SELECT COUNT(*) FROM visit_occurrence")
    n_cond = q("SELECT COUNT(*) FROM condition_occurrence")
    n_person = q("SELECT COUNT(*) FROM person")
    add("measurement.person_id FK orphans",
        q("SELECT COUNT(*) FROM measurement m LEFT JOIN person p "
          "ON m.person_id=p.person_id WHERE p.person_id IS NULL"), n_meas)
    add("visit_occurrence.person_id FK orphans",
        q("SELECT COUNT(*) FROM visit_occurrence v LEFT JOIN person p "
          "ON v.person_id=p.person_id WHERE p.person_id IS NULL"), n_visit)
    add("condition_occurrence.person_id FK orphans",
        q("SELECT COUNT(*) FROM condition_occurrence c LEFT JOIN person p "
          "ON c.person_id=p.person_id WHERE p.person_id IS NULL"), n_cond)
    add("visit end before start",
        q("SELECT COUNT(*) FROM visit_occurrence "
          "WHERE visit_end_date != '' AND visit_end_date < visit_start_date"), n_visit)
    add("measurement outside observation period",
        q("SELECT COUNT(*) FROM measurement m JOIN observation_period o "
          "ON m.person_id=o.person_id WHERE m.measurement_date < o.observation_period_start_date "
          "OR m.measurement_date > o.observation_period_end_date"), n_meas)
    add("measurement concept_id = 0 (unmapped)",
        q("SELECT COUNT(*) FROM measurement WHERE measurement_concept_id='0'"),
        n_meas, threshold_pct=5.0)
    add("condition concept_id = 0 (unmapped)",
        q("SELECT COUNT(*) FROM condition_occurrence WHERE condition_concept_id='0'"),
        n_cond, threshold_pct=30.0)
    add("person without year_of_birth",
        q("SELECT COUNT(*) FROM person WHERE year_of_birth=''"), n_person,
        threshold_pct=2.0)
    add("person gender_concept_id = 0",
        q("SELECT COUNT(*) FROM person WHERE gender_concept_id='0'"), n_person,
        threshold_pct=2.0)
    add("measurement value missing",
        q("SELECT COUNT(*) FROM measurement WHERE value_as_number=''"), n_meas)
    add("implausible HbA1c (>20 or <2)",
        q("SELECT COUNT(*) FROM measurement WHERE measurement_concept_id='3004410' "
          "AND (CAST(value_as_number AS REAL) > 20 OR CAST(value_as_number AS REAL) < 2)"),
        q("SELECT COUNT(*) FROM measurement WHERE measurement_concept_id='3004410'"))
    coverage = {
        "measurement_concept_coverage_pct": round(100 * (
            1 - q("SELECT COUNT(*) FROM measurement WHERE measurement_concept_id='0'") / n_meas), 2),
        "condition_concept_coverage_pct": round(100 * (
            1 - q("SELECT COUNT(*) FROM condition_occurrence WHERE condition_concept_id='0'") / n_cond), 2),
    }
    cohorts = {
        "diabetics_hba1c_gt8": q(
            "SELECT COUNT(DISTINCT p.person_id) FROM person p "
            "JOIN condition_occurrence c ON c.person_id=p.person_id "
            "AND c.condition_concept_id='201826' "
            "JOIN measurement m ON m.person_id=p.person_id "
            "AND m.measurement_concept_id='3004410' "
            "AND CAST(m.value_as_number AS REAL) > 8"),
        "diabetics_total": q(
            "SELECT COUNT(DISTINCT person_id) FROM condition_occurrence "
            "WHERE condition_concept_id='201826'"),
        "creatinine_gt_1_5": q(
            "SELECT COUNT(DISTINCT person_id) FROM measurement "
            "WHERE measurement_concept_id='3016723' "
            "AND CAST(value_as_number AS REAL) > 1.5"),
        "persons_with_inpatient_visit": q(
            "SELECT COUNT(DISTINCT person_id) FROM visit_occurrence "
            "WHERE visit_concept_id='9201'"),
    }
    con.close()
    return checks, coverage, cohorts
