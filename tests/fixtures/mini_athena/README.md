Synthetic test fixture in Athena's tab-separated format; this is not Athena data.
Download the real vocabulary from https://athena.ohdsi.org.

- Concept ids at or above 2000000000 and every name marked (FIXTURE) are made up,
  including the UB-04 and Condition Status rows (only their vocabulary ids and the
  UB-04 codes are real).
- Concepts 0, 8507, 8532, 9201, 32817, 201826 and 320128 use their real OMOP ids,
  names, domains and standard flags so that the OHDSI foreign keys can be applied
  in tests; their other fields are simplified.
- VOCABULARY, DOMAIN, CONCEPT_CLASS and RELATIONSHIP hold only the rows those
  concepts need, with simplified names and concept ids of 0.
