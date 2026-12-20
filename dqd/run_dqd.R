# Run the OHDSI Data Quality Dashboard on the OMOP CDM v5.4 schema loaded by
# omop_postgres.py, and write the results JSON plus a short summary.
#
#   Rscript dqd/run_dqd.R
#
# Connection settings come from the environment (defaults suit the CI job):
#   PGHOST PGPORT PGDATABASE PGUSER PGPASSWORD  CDM_SCHEMA  DQD_OUTPUT  JDBC_FOLDER

library(DatabaseConnector)
library(DataQualityDashboard)

env <- function(name, default) {
  value <- Sys.getenv(name)
  if (value == "") default else value
}

jdbc_folder <- env("JDBC_FOLDER", file.path(getwd(), "jdbc"))
dir.create(jdbc_folder, showWarnings = FALSE, recursive = TRUE)
if (length(list.files(jdbc_folder, pattern = "postgresql.*\\.jar$")) == 0) {
  downloadJdbcDrivers("postgresql", pathToDriver = jdbc_folder)
}

connection_details <- createConnectionDetails(
  dbms = "postgresql",
  server = paste0(env("PGHOST", "localhost"), "/", env("PGDATABASE", "omop")),
  port = as.integer(env("PGPORT", "5432")),
  user = env("PGUSER", "postgres"),
  password = env("PGPASSWORD", "postgres"),
  pathToDriver = jdbc_folder
)

schema <- env("CDM_SCHEMA", "cdm")
output_folder <- env("DQD_OUTPUT", "dqd/output")
dir.create(output_folder, showWarnings = FALSE, recursive = TRUE)

result <- executeDqChecks(
  connectionDetails = connection_details,
  cdmDatabaseSchema = schema,
  resultsDatabaseSchema = schema,
  vocabDatabaseSchema = schema,
  cdmSourceName = "hl7-fhir-omop-engine",
  cdmVersion = "5.4",
  numThreads = 1,
  outputFolder = output_folder,
  outputFile = "dqd_results.json",
  writeToTable = FALSE,
  checkLevels = c("TABLE", "FIELD", "CONCEPT"),
  tablesToExclude = c("CONCEPT", "VOCABULARY", "CONCEPT_ANCESTOR", "CONCEPT_RELATIONSHIP",
                      "CONCEPT_CLASS", "CONCEPT_SYNONYM", "RELATIONSHIP", "DOMAIN",
                      "DRUG_STRENGTH")
)

overview <- result$Overview
cat("\nDQD overview\n")
print(as.data.frame(overview))

checks <- result$CheckResults
failed <- checks[checks$failed == 1, c("checkName", "cdmTableName", "cdmFieldName",
                                       "conceptId", "numViolatedRows", "pctViolatedRows")]
cat("\nFailed checks:", nrow(failed), "\n")
if (nrow(failed) > 0) print(failed, row.names = FALSE)
errors <- checks[!is.na(checks$error) & checks$error != "", c("checkName", "cdmTableName", "error")]
cat("\nChecks that could not run:", nrow(errors), "\n")
if (nrow(errors) > 0) print(head(errors, 20), row.names = FALSE)
