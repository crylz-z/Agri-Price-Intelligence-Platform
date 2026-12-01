{{ config(severity='warn') }}

-- A farmgate price above retail can be real (a month of glut at retail, a shortage
-- at the farm, or rice stored for months), so this only warns. It watches the rows
-- the dashboard shows, each staple's latest national month, so a hit is news;
-- regional history holds about 180 such months (2018 unit mismatches, typhoons).
select month, geo_code, staple, farmgate_equivalent, retail_price, farmer_share
from {{ ref('int_farmer_share') }}
where geo_level = 'national'
    and is_latest
    and (farmer_share <= 0 or farmer_share > 1)
