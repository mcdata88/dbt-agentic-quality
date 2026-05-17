{% macro test_null_rate_below_threshold(model, column_name, threshold=0.05) %}
{#
    Custom generic test: ensures the null rate for a column
    stays below a configurable threshold.

    Usage in schema.yml:
      columns:
        - name: my_column
          tests:
            - null_rate_below_threshold:
                threshold: 0.05
#}

with validation as (

    select
        count(*) as total_rows,
        sum(iff({{ column_name }} is null, 1, 0)) as null_count,
        round(null_count::float / nullif(total_rows, 0), 4) as null_rate
    from {{ model }}

)

select *
from validation
where null_rate > {{ threshold }}

{% endmacro %}
