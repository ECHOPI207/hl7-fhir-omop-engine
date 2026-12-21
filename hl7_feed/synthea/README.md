# Synthea feed

`feed.hl7` is HL7 v2.5.1 converted by `hl7_feed/synthea_to_hl7.py` from a
Synthea CSV export. Synthea (https://github.com/synthetichealth/synthea, Apache 2.0)
simulates patients from published clinical and population statistics; it is
not this repo's feed generator, and the converter adds no edge cases.

Generated on 2026-12-21 with the Synthea release jar build `42693e9`:

    java -jar synthea-with-dependencies.jar -s 2026 -cs 2026 -p 120 \
      --exporter.csv.export=true --exporter.fhir.export=false Massachusetts
    python hl7_feed/synthea_to_hl7.py output/csv hl7_feed/synthea

Kept: inpatient and emergency encounters, their reason and diagnoses (SNOMED CT),
and their numeric laboratory results (LOINC, UCUM units). All data are synthetic.
