"""Offline verification tests for the HL7 → FHIR → OMOP engine."""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from hl7_parser import component, field, parse_message, parse_ts, repetitions, split_feed, unescape
from to_fhir import build_canonical, to_fhir
from to_omop import EHR_TYPE_CONCEPT_ID, build_omop, load_concept_map

sys.path.insert(0, str(HERE / "hl7_feed"))
from generate_feed import seg as build_seg

A01 = "\r".join([
    build_seg("MSH", {3: "EHR", 4: "HOSP", 5: "ENGINE", 6: "HOSP",
                      7: "20250101120000", 9: "ADT^A01", 10: "T001", 11: "P", 12: "2.5.1"}),
    build_seg("EVN", {1: "A01", 2: "20250101120000"}),
    build_seg("PID", {1: 1, 3: "MRN000001^^^HOSP^MR", 5: "DOE^JOHN", 7: "19800512", 8: "M"}),
    build_seg("PV1", {1: 1, 2: "I", 3: "CARD^101^1", 19: "V000001", 44: "20250101120000"}),
    build_seg("DG1", {1: 1, 3: "E11^Type 2 diabetes mellitus^I10", 6: "A"})])
ORU_UNKNOWN = ("MSH|^~\\&|EHR|HOSP|ENGINE|HOSP|20250102100000||ORU^R01|T002|P|2.5.1\r"
               "PID|1||MRN000001^^^HOSP^MR||DOE^JOHN||19800512|M\r"
               "OBR|1||ORD1|LAB^Laboratory panel^L|||20250102100000\r"
               "OBX|1|NM|XYZ-999^Local assay X^LN||42||1-10|N|||F|||20250102100000")
A03_EARLY = "\r".join([
    build_seg("MSH", {3: "EHR", 4: "HOSP", 5: "ENGINE", 6: "HOSP",
                      7: "20241231120000", 9: "ADT^A03", 10: "T003", 11: "P", 12: "2.5.1"}),
    build_seg("EVN", {1: "A03", 2: "20241231120000"}),
    build_seg("PID", {1: 1, 3: "MRN000001^^^HOSP^MR", 5: "DOE^JOHN", 7: "19800512", 8: "M"}),
    build_seg("PV1", {1: 1, 2: "I", 19: "V000001", 44: "20250101120000", 45: "20241231120000"})])
NO_PID = ("MSH|^~\\&|EHR|HOSP|ENGINE|HOSP|20250101120000||ADT^A01|T004|P|2.5.1\r"
          "EVN|A01|20250101120000")

FEED = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])


@pytest.fixture(scope="module")
def canonical():
    return build_canonical(FEED)


@pytest.fixture(scope="module")
def fhir(canonical):
    patients, encounters, labs, conditions, log, stats = canonical
    return to_fhir(patients, encounters, labs, conditions)


@pytest.fixture(scope="module")
def omop(canonical):
    patients, encounters, labs, conditions, log, stats = canonical
    return build_omop(patients, encounters, labs, conditions, load_concept_map())


@pytest.fixture(scope="module")
def summary():
    return json.loads((HERE / "summary.json").read_text())


def first_observation(bundles):
    return [e["resource"] for e in bundles["MRN000001"]["entry"]
            if e["resource"]["resourceType"] == "Observation"][0]


def test_01_parser_reads_msh_9_message_type():
    assert field(parse_message(A01), "MSH", 9) == "ADT^A01"


def test_02_parser_reads_pid_3_mrn():
    assert component(field(parse_message(A01), "PID", 3), 0) == "MRN000001"


def test_03_parser_reads_pv1_19_visit_number():
    assert field(parse_message(A01), "PV1", 19) == "V000001"


def test_04_hl7_timestamp_parsing():
    assert parse_ts("20250101120000") == datetime(2025, 1, 1, 12, 0, 0)


def test_05_feed_splitting():
    assert len(split_feed(A01 + "\r" + NO_PID)) == 2


def test_06_duplicate_control_id_skipped(canonical):
    assert canonical[5]["duplicates_skipped"] == 1


def test_07_message_without_pid_rejected(canonical):
    assert canonical[5]["rejected"] == 1


def test_08_out_of_order_discharge_repaired(canonical):
    assert canonical[5]["repairs"] == 1


def test_09_unknown_lab_code_flagged(canonical):
    assert canonical[5]["unknown_lab_codes"] == 1


def test_10_unknown_lab_preserved(canonical):
    labs = canonical[2]
    assert len(labs) == 1 and labs[0]["code"] == "XYZ-999"


def test_11_repaired_discharge_equals_admit(canonical):
    encounters = canonical[1]
    assert encounters["V000001"]["discharge"] == encounters["V000001"]["admit"]


def test_12_fhir_validation_clean_on_fixtures(fhir):
    assert fhir[2] == []


def test_13_unknown_code_uses_local_coding_system_in_fhir(fhir):
    obs = first_observation(fhir[0])
    assert obs["code"]["coding"][0]["system"].endswith("local-lab-codes")


def test_14_unknown_code_maps_to_concept_0_never_invented(omop):
    assert omop["measurement"][0]["measurement_concept_id"] == 0


def test_15_source_code_preserved_in_omop(omop):
    assert omop["measurement"][0]["measurement_source_value"] == "XYZ-999"


def test_16_e11_maps_to_verified_t2dm_concept(omop):
    assert omop["condition_occurrence"][0]["condition_concept_id"] == 201826


def test_17_male_gender_concept(omop):
    assert omop["person"][0]["gender_concept_id"] == 8507


def test_18_round_trip_reconciliation_exact(summary):
    r = summary["reconciliation"]
    assert r["fhir_equals_canonical"] and r["omop_equals_canonical"]


def test_19_message_accounting_closes(summary):
    r = summary["reconciliation"]
    assert r["hl7_messages_in_feed"] == r["processed"] + r["duplicates_skipped"] + r["rejected"]


def test_20_all_dq_checks_within_thresholds(summary):
    assert all(c["passed"] for c in summary["dq_checks"])


def test_21_sqlite_measurement_count_matches(summary):
    con = sqlite3.connect(HERE / "omop" / "omop.db")
    n = con.execute("SELECT COUNT(*) FROM measurement").fetchone()[0]
    con.close()
    assert n == summary["reconciliation"]["omop_rows"]["measurement"]


# --- Regression tests for fixes made on 2026-12-20 ---------------------------

@pytest.mark.parametrize("raw, expected", [
    ("19471108", datetime(1947, 11, 8)),   # was parsed as 1947-01-01
    ("20010715", datetime(2001, 7, 15)),
    ("19800512", datetime(1980, 5, 12)),
])
def test_22_date_only_values_parse_to_the_same_calendar_date(raw, expected):
    assert parse_ts(raw) == expected


def test_23_explicit_utc_offset_is_honoured():
    assert parse_ts("20250318170000+0200") == datetime(2025, 3, 18, 15, 0, 0)


def test_24_feed_birth_dates_match_pid_7():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    patients = build_canonical(feed)[0]
    for text in split_feed(feed):
        seg = parse_message(text)
        mrn = component(field(seg, "PID", 3), 0)
        raw = field(seg, "PID", 7)
        if mrn in patients and len(raw) == 8 and patients[mrn]["birth_date"]:
            assert patients[mrn]["birth_date"] == f"{raw[:4]}-{raw[4:6]}-{raw[6:]}", mrn


def test_25_msh_inside_a_field_does_not_split_a_message():
    note = ORU_UNKNOWN + "\rNTE|1||Sample relabelled per MSH protocol"
    assert len(split_feed(note)) == 1


def test_26_no_null_values_in_fhir_json():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    bundles = to_fhir(*build_canonical(feed)[:4])[0]

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                assert v is not None, "FHIR JSON must not contain null"
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    for b in bundles.values():
        walk(b)


def test_27_open_encounter_has_no_period_end(fhir):
    for b in fhir[0].values():
        for e in b["entry"]:
            r = e["resource"]
            if r["resourceType"] == "Encounter" and r["status"] == "in-progress":
                assert "end" not in r["period"]


def test_28_omop_v54_type_concepts(omop):
    assert {r["visit_type_concept_id"] for r in omop["visit_occurrence"]} == {EHR_TYPE_CONCEPT_ID}
    assert {r["measurement_type_concept_id"] for r in omop["measurement"]} == {EHR_TYPE_CONCEPT_ID}
    assert {r["condition_type_concept_id"] for r in omop["condition_occurrence"]} == {EHR_TYPE_CONCEPT_ID}


def test_29_every_bundle_entry_has_a_full_url(fhir):
    for b in fhir[0].values():
        for e in b["entry"]:
            r = e["resource"]
            assert e["fullUrl"].endswith(f"/{r['resourceType']}/{r['id']}")


def test_30_loinc_display_is_the_official_name():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    bundles = to_fhir(*build_canonical(feed)[:4])[0]
    names = {k: v["source_name"] for (voc, k), v in load_concept_map().items() if voc == "LOINC"}
    for b in bundles.values():
        for e in b["entry"]:
            r = e["resource"]
            if r["resourceType"] == "Observation":
                c = r["code"]["coding"][0]
                if c["system"] == "http://loinc.org":
                    assert c["display"] == names[c["code"]]


# --- HL7 v2 parser and message types --------------------------------------

def hl7(*segments):
    return "\r".join(segments)


MSH = "MSH|^~\\&|EHR|HOSP|ENGINE|HOSP|{ts}||{type}|{cid}|P|2.5.1"


def test_31_separators_are_read_from_msh():
    msg = "MSH#$~\\&#EHR#HOSP#ENGINE#HOSP#20250101120000##ADT$A01#X1#P#2.5.1\rPID#1##MRN000777$$$HOSP$MR##DOE$JANE##19900101#F"
    seg = parse_message(msg)
    assert field(seg, "MSH", 9) == "ADT^A01"
    assert component(field(seg, "PID", 3), 0) == "MRN000777"
    assert component(field(seg, "PID", 5), 1) == "JANE"


def test_32_escape_sequences_are_decoded():
    assert unescape("O\\S\\BRIEN") == "O^BRIEN"
    assert unescape("A\\F\\B\\T\\C\\R\\D\\E\\E") == "A|B&C~D\\E"
    assert unescape("caf\\XE9\\") == "caf\u00e9"
    seg = parse_message("PID|1||MRN1^^^HOSP^MR||O\\S\\BRIEN^ANN")
    assert component(field(seg, "PID", 5), 0) == "O^BRIEN"


def test_33_field_repetitions():
    seg = parse_message("PID|1||MRN1^^^HOSP^MR~ALT9^^^OTHER^MR")
    assert component(field(seg, "PID", 3), 0) == "MRN1"
    assert [component(r, 0) for r in repetitions(seg, "PID", 3)] == ["MRN1", "ALT9"]


def test_34_a08_updates_demographics():
    a08 = hl7(MSH.format(ts="20250102090000", type="ADT^A08", cid="U1"),
              "EVN|A08|20250102090000",
              "PID|1||MRN000001^^^HOSP^MR||DOE^JONATHAN||19800513|M")
    patients, *_, stats = build_canonical(A01 + "\r" + a08)
    assert patients["MRN000001"]["given"] == "JONATHAN"
    assert patients["MRN000001"]["birth_date"] == "1980-05-13"
    assert stats["demographic_updates"] == 1


def test_35_a40_merges_two_mrns():
    second = A01.replace("MRN000001", "MRN000099").replace("T001", "T099").replace("V000001", "V000099")
    a40 = hl7(MSH.format(ts="20250103090000", type="ADT^A40", cid="M1"),
              "EVN|A40|20250103090000",
              "PID|1||MRN000001^^^HOSP^MR||DOE^JOHN||19800512|M",
              "MRG|MRN000099^^^HOSP^MR")
    patients, encounters, labs, conditions, log, stats = build_canonical(hl7(A01, second, a40))
    assert "MRN000099" not in patients
    assert {e["mrn"] for e in encounters.values()} == {"MRN000001"}
    assert stats["patient_merges"] == 1


def test_36_corrected_result_replaces_the_original():
    base = ("MSH|^~\\&|EHR|HOSP|ENGINE|HOSP|20250102100000||ORU^R01|{cid}|P|2.5.1\r"
            "PID|1||MRN000001^^^HOSP^MR||DOE^JOHN||19800512|M\r"
            "OBR|1||ORD1|LAB^Laboratory panel^L|||20250102100000\r"
            "OBX|1|NM|2345-7^Glucose^LN||{value}|mg/dL|70-99|N|||{status}|||20250102100000")
    feed = hl7(A01, base.format(cid="R1", value="250", status="F"),
               base.format(cid="R2", value="125", status="C"))
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert len(labs) == 1 and labs[0]["value"] == 125.0 and labs[0]["status"] == "C"
    assert stats["corrected_results"] == 1
    obs = first_observation(to_fhir(patients, encounters, labs, conditions)[0])
    assert obs["status"] == "corrected"


def test_37_nte_note_attaches_to_its_result():
    oru = ORU_UNKNOWN + "\rNTE|1||Haemolysed sample, repeat advised per MSH protocol"
    patients, encounters, labs, conditions, log, stats = build_canonical(hl7(A01, oru))
    assert labs[0]["notes"] == ["Haemolysed sample, repeat advised per MSH protocol"]
    obs = first_observation(to_fhir(patients, encounters, labs, conditions)[0])
    assert obs["note"][0]["text"].startswith("Haemolysed")


# --- MLLP transport and ACKs ------------------------------------------------

def _round_trip(messages):
    import asyncio

    from mllp import MLLPServer, send

    async def go():
        server = MLLPServer()
        port = await server.start("127.0.0.1", 0)
        try:
            return await send(messages, "127.0.0.1", port)
        finally:
            server.server.close()
            await server.server.wait_closed()
    return [ack for ack, _ in asyncio.run(go())]


def test_38_mllp_framing_round_trip():
    from mllp import frame, unframe
    msgs, rest = unframe(frame(A01) + frame(NO_PID) + b"\x0bpartial")
    assert msgs == [A01, NO_PID] and rest == b"\x0bpartial"


def test_39_mllp_receiver_acks_aa_ae_ar():
    acks = _round_trip([A01, NO_PID, "not an HL7 message"])
    codes = [field(parse_message(a), "MSA", 1) for a in acks]
    assert codes == ["AA", "AE", "AR"]
    assert field(parse_message(acks[0]), "MSA", 2) == "T001"
    assert field(parse_message(acks[0]), "MSH", 9) == "ACK^A01^ACK"
    assert "PID" in field(parse_message(acks[1]), "ERR", 8)


def test_40_whole_feed_over_mllp_gets_one_ack_per_message():
    feed = split_feed((HERE / "hl7_feed" / "feed.hl7").read_text())
    acks = _round_trip(feed)
    assert len(acks) == len(feed)
    assert all(field(parse_message(a), "MSA", 1) in ("AA", "AE") for a in acks)


# --- Idempotent ingestion ledger and dead-letter queue ----------------------

_open_ledgers = []


def request_close(ledger):
    _open_ledgers.append(ledger)


@pytest.fixture(autouse=True)
def _close_ledgers():
    yield
    while _open_ledgers:
        _open_ledgers.pop().close()


def test_41_ingesting_the_feed_twice_changes_nothing():
    from ingest import Ledger
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    ledger = Ledger()
    request_close(ledger)
    ledger.ingest_feed(feed)
    first = ledger.counts()
    ledger.ingest_feed(feed)
    second = ledger.counts()
    assert first["accepted"] == second["accepted"] == 763
    assert first["dead_letter_pending"] == second["dead_letter_pending"] == 2
    assert second["duplicates"] == first["duplicates"] + len(split_feed(feed))


def test_42_accepted_messages_give_the_same_canonical_model():
    from ingest import Ledger
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    ledger = Ledger()
    request_close(ledger)
    ledger.ingest_feed(feed)
    a, b = build_canonical(ledger.accepted_feed()), build_canonical(feed)
    assert [len(x) for x in a[:4]] == [len(x) for x in b[:4]]


def test_43_control_id_reuse_goes_to_the_dlq():
    from ingest import Ledger
    ledger = Ledger()
    request_close(ledger)
    assert ledger.ingest(A01) == ("AA", "accepted")
    changed = A01.replace("DOE^JOHN", "DOE^JANE")
    assert ledger.ingest(changed) == ("AE", "dead_letter")
    assert ledger.counts()["dead_letter_pending"] == 1


def test_44_replay_dlq_after_a_fix():
    from ingest import Ledger
    from mllp import default_handler
    ledger = Ledger()
    request_close(ledger)
    no_pid = NO_PID.replace("T004", "T404")
    assert ledger.ingest(no_pid)[1] == "dead_letter"
    assert ledger.replay_dlq() == 0                       # still bad: stays queued
    assert ledger.replay_dlq(handler=lambda m: ("AA", "")) == 1   # e.g. a rule change
    assert ledger.counts()["dead_letter_pending"] == 0
    ledger.handler = default_handler


# --- OMOP CDM v5.4 tables and vocabulary ------------------------------------

def test_45_omop_tables_are_typed_and_enforce_required_fields():
    con = sqlite3.connect(HERE / "omop" / "omop.db")
    cols = {r[1]: (r[2], r[3]) for r in con.execute("PRAGMA table_info(measurement)")}
    assert cols["value_as_number"] == ("REAL", 0) and cols["measurement_date"] == ("TEXT", 1)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO person (person_id, gender_concept_id, race_concept_id,"
                    " ethnicity_concept_id) VALUES (999999, 0, 0, 0)")   # no year_of_birth
    with pytest.raises(sqlite3.Error):
        con.execute("INSERT INTO measurement (measurement_id, person_id, measurement_concept_id,"
                    " measurement_date, measurement_type_concept_id, value_as_number)"
                    " VALUES (999999, 1, 0, '2025-01-01', 32817, 'high')")   # STRICT: text in REAL
    con.rollback()
    con.close()


def test_46_visit_columns_use_cdm_v54_names(omop):
    row = omop["visit_occurrence"][0]
    assert {"admitted_from_concept_id", "discharged_to_concept_id"} <= set(row)
    assert not {"admitting_source_concept_id", "discharge_to_concept_id"} & set(row)


def test_47_person_without_birth_year_is_excluded_and_counted(summary):
    excluded = summary["reconciliation"]["omop_excluded"]
    assert len(excluded["persons"]) == 2
    assert summary["reconciliation"]["omop_rows"]["person"] == 203 - 2
    assert summary["reconciliation"]["omop_equals_canonical"]


def test_48_open_visit_ends_at_extraction_date():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    p, e, l, c, *_ = build_canonical(feed)
    tables = build_omop(p, e, l, c, load_concept_map())
    open_visits = {v for v, enc in e.items() if not enc["discharge"]}
    ends = {r["visit_end_date"] for r in tables["visit_occurrence"]
            if r["visit_source_value"] in open_visits}
    assert ends == {tables.excluded["extraction_date"]}


def test_49_athena_vocabulary_follows_maps_to():
    from vocab import AthenaVocabulary
    vocab = AthenaVocabulary(HERE / "tests" / "fixtures" / "mini_athena")
    assert vocab.source("ICD10CM", "E11") == 2000000001
    assert vocab.standard("ICD10CM", "E11") == [201826]
    assert vocab.standard("ICD10CM", "N18") == [2000000010, 2000000011]   # one-to-many
    assert vocab.standard("LOINC", "2345-7") == [2000000004]               # already standard
    assert vocab.standard("ICD10CM", "K35") == [0]                         # not in vocabulary


def test_50_one_to_many_mapping_gives_one_condition_row_per_target():
    from vocab import AthenaVocabulary
    vocab = AthenaVocabulary(HERE / "tests" / "fixtures" / "mini_athena")
    a01 = A01.replace("E11^Type 2 diabetes mellitus^I10", "N18^Chronic kidney disease^I10")
    p, e, l, c, *_ = build_canonical(a01)
    rows = build_omop(p, e, l, c, vocab)["condition_occurrence"]
    assert [r["condition_concept_id"] for r in rows] == [2000000010, 2000000011]
    assert {r["condition_source_concept_id"] for r in rows} == {2000000003}


def test_ledger_file_uses_wal_and_waits_for_a_busy_writer(tmp_path):
    import sqlite3
    import threading
    import time

    from ingest import BUSY_TIMEOUT_MS, Ledger
    db = tmp_path / "ledger.db"
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    first = feed.split("MSH|")[1]
    with Ledger(db) as ledger:
        assert ledger.con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert ledger.con.execute("PRAGMA busy_timeout").fetchone()[0] == BUSY_TIMEOUT_MS

        # Another process holds the write lock for a moment; ingest waits instead of failing.
        other = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
        other.execute("BEGIN IMMEDIATE")
        release = threading.Timer(0.3, lambda: other.execute("COMMIT"))
        release.start()
        started = time.monotonic()
        code, status = ledger.ingest("MSH|" + first)
        release.join()
        other.close()
        assert time.monotonic() - started >= 0.25
        assert status in {"accepted", "dead_letter"}


def test_two_ledgers_on_one_file_store_a_message_once(tmp_path):
    from ingest import Ledger
    db = tmp_path / "ledger.db"
    message = "MSH|" + (HERE / "hl7_feed" / "feed.hl7").read_text().split("MSH|")[1]
    with Ledger(db) as a, Ledger(db) as b:
        results = [a.ingest(message), b.ingest(message)]
        assert a.counts()["accepted"] + a.counts()["dead_letter_pending"] == 1
    assert results[1] in {("AA", "duplicate"), ("AE", "duplicate")}


def test_admit_source_discharge_disposition_and_diagnosis_type_reach_omop():
    from to_fhir import build_canonical
    from to_omop import build_omop
    from vocab import AthenaVocabulary
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    p, e, l, c, _log, _stats = build_canonical(feed)
    tables = build_omop(p, e, l, c, AthenaVocabulary(HERE / "tests" / "fixtures" / "mini_athena"))
    visits = tables["visit_occurrence"]
    assert all(v["admitted_from_source_value"] in {"1", "2", "4"} for v in visits)
    assert all(v["admitted_from_concept_id"] in {2000000020, 2000000021, 2000000022} for v in visits)
    closed = [v for v in visits if v["discharged_to_source_value"]]
    assert closed and all(v["discharged_to_concept_id"] in {2000000020, 2000000023, 2000000024}
                          for v in closed)
    assert {r["condition_status_concept_id"] for r in tables["condition_occurrence"]} == {2000000030}


def test_encounter_carries_admit_source_and_discharge_disposition():
    from to_fhir import build_canonical, to_fhir
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    p, e, l, c, _log, _stats = build_canonical(feed)
    bundles, _counts, _problems = to_fhir(p, e, l, c)
    encs = [x["resource"] for b in bundles.values() for x in b["entry"]
            if x["resource"]["resourceType"] == "Encounter"]
    assert all("admitSource" in enc["hospitalization"] for enc in encs)
    finished = [enc for enc in encs if enc["status"] == "finished"]
    assert finished and all("dischargeDisposition" in enc["hospitalization"] for enc in finished)
