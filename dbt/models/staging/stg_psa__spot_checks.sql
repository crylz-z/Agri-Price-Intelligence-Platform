-- The cells of seeds/spot_checks.csv as OpenSTAT's JSON API gave them, one file per
-- table and release, written by src/etl/spot_checks.py at ingest (ADR 29).
select
    "table" as table_id,
    strptime(regexp_extract(filename, 'updated=(\w+)\.csv', 1), '%Y%m%dT%H%M%S')
        as released_at,
    geolocation,
    commodity,
    month::date as month,
    cast(value as double) as value
from read_csv(
    '{{ lake_root() }}/spot/table=*/updated=*.csv',
    header = true,
    all_varchar = true,
    hive_partitioning = true,
    filename = true
)
