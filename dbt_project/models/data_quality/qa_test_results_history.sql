{{/*
    qa_test_results_history

    Captures dbt test results over time. Fed by the agents after each
    test run, enabling trend analysis on test pass/fail rates.
*/}}

{{ config(
    materialized='incremental',
    unique_key='result_id',
    tags=['quality', 'monitoring']
) }}

with source as (

    select * from {{ source('quality_metadata', 'dbt_test_results') }}

),

final as (

    select
        {{ dbt_utils.generate_surrogate_key(['test_unique_id', 'executed_at']) }} as result_id,
        test_unique_id,
        test_name,
        model_name,
        column_name,
        test_type,
        status,           -- 'pass', 'fail', 'warn', 'error'
        failures,         -- count of failing rows
        execution_time_ms,
        executed_at,
        target_name,
        -- Derived fields
        iff(status = 'pass', 1, 0) as is_passing,
        iff(status = 'fail', 1, 0) as is_failing,
        iff(status = 'warn', 1, 0) as is_warning,
        current_timestamp() as loaded_at
    from source

)

select * from final

{% if is_incremental() %}
where executed_at > (select max(executed_at) from {{ this }})
{% endif %}
