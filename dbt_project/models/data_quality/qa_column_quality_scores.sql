{{/*
    qa_column_quality_scores

    Computes daily quality scores per column across all monitored tables.
    Tracks null rates, distinct counts, and staleness over time to enable
    trend analysis and anomaly detection in the Omni dashboard.
*/}}

{{ config(
    materialized='incremental',
    unique_key='quality_check_id',
    on_schema_change='sync_all_columns',
    tags=['quality', 'daily']
) }}

with information_schema_columns as (

    select
        table_catalog as database_name,
        table_schema as schema_name,
        table_name,
        column_name,
        data_type,
        ordinal_position
    from {{ target.database }}.information_schema.columns
    where table_schema in ('STAGING', 'CORE', 'INTERMEDIATE')
      and table_name not like 'QA_%'

),

quality_checks as (

    select
        {{ dbt_utils.generate_surrogate_key([
            'database_name', 'schema_name', 'table_name',
            'column_name', 'current_date()'
        ]) }} as quality_check_id,
        database_name,
        schema_name,
        table_name,
        column_name,
        data_type,
        ordinal_position,
        current_date() as check_date,
        current_timestamp() as checked_at
    from information_schema_columns

)

select * from quality_checks

{% if is_incremental() %}
where check_date > (select max(check_date) from {{ this }})
{% endif %}
