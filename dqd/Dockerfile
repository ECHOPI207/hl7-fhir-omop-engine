# OHDSI Data Quality Dashboard v2.9.1 with the PostgreSQL JDBC driver.
FROM rocker/r-ver:4.4.2
RUN apt-get update \
 && apt-get install -y --no-install-recommends default-jdk-headless libxml2-dev libssl-dev libcurl4-openssl-dev \
 && R CMD javareconf \
 && rm -rf /var/lib/apt/lists/*
RUN Rscript -e 'install.packages(c("remotes", "DatabaseConnector", "SqlRender", "ParallelLogger", "dplyr", "jsonlite", "rJava", "plyr", "stringr", "rlang", "tidyselect", "readr", "magrittr"))'
RUN Rscript -e 'remotes::install_url("https://github.com/OHDSI/DataQualityDashboard/archive/refs/tags/v2.9.1.tar.gz", upgrade = "never")' \
 && Rscript -e 'library(DataQualityDashboard)'
ENV JDBC_FOLDER=/opt/jdbc
RUN mkdir -p /opt/jdbc && Rscript -e 'DatabaseConnector::downloadJdbcDrivers("postgresql", pathToDriver = "/opt/jdbc")'
WORKDIR /app
COPY run_dqd.R /app/dqd/run_dqd.R
CMD ["Rscript", "dqd/run_dqd.R"]
