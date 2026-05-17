{{/*
    qa_freshness_sla

    Monitors source freshness against configured SLAs.
    Checks the max timestamp in each source table and compares
    against the expected update frequency.
*/}}

{{ config(
    materialized='table',
    tags=['quality', 'freshness']
) }}

{% set sla_hours = var('freshness_sla_hours', 24) %}

with sources_to_monitor as (

    -- Add your source tables and their timestamp columns here
    select 'RAW' as database_name, 'PUBLIC' as schema_name,
           table_name, 'LOADED_AT' as timestamp_column,
           {{ sla_hours }} as sla_hours
    from {{ target.database }}.information_schema.tables
    where table_schema = 'PUBLIC'
      and table_type = 'BASE TABLE'

),

freshness_checks as (

    select
        database_name,
        schema_name,
        table_name,
        timestamp_column,
        sla_hours,
        current_timestamp() as checked_at,
        -- Note: actual max timestamp would be computed dynamically
        -- by the agent using sf_freshness_check. This model stores results.
        null as latest_record_timestamp,
        null as hours_since_update,
        'PENDING' as sla_status
    from sources_to_monitor

)

select * from freshness_checks
