-- Each cell in seeds/spot_checks.csv must equal, in the newest snapshot, what
-- OpenSTAT's JSON API gave for the same release (ADR 11, 29). The JSON comes by a
-- separate path from our CSV parsing, so a mismatch is a parsing bug. A row with
-- no openstat_value means ingest couldn't fetch the cell: read its "Spot check not
-- fetched." warning (a relabelled cell is fixed in the seed; the next run retries).
with staged as (
    select table_id, released_at, geolocation, commodity, month, price as value
    from {{ ref('stg_psa__retail_prices') }}
    where snapshot_rank = 1
    union all
    select table_id, released_at, geolocation, commodity, month, price
    from {{ ref('stg_psa__farmgate_prices') }}
    where snapshot_rank = 1
    union all
    select table_id, released_at, geolocation, commodity, month, price
    from {{ ref('stg_psa__wholesale_prices') }}
    where snapshot_rank = 1
    union all
    select table_id, released_at, geolocation, commodity, month, cpi
    from {{ ref('stg_psa__cpi') }}
)

select
    cells.*,
    staged.released_at,
    staged.value as staged_value,
    openstat.value as openstat_value
from {{ ref('spot_checks') }} as cells
left join staged
    on cells.table_id = staged.table_id
    and lower(cells.geolocation) = lower(staged.geolocation)
    and cells.commodity = staged.commodity
    and cells.month = staged.month
left join {{ ref('stg_psa__spot_checks') }} as openstat
    on cells.table_id = openstat.table_id
    and lower(cells.geolocation) = lower(openstat.geolocation)
    and cells.commodity = openstat.commodity
    and cells.month = openstat.month
    and staged.released_at = openstat.released_at
where staged.value is null
    or openstat.value is null
    or abs(staged.value - openstat.value) > 1e-9
