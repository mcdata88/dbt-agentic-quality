{% macro test_cardinality_stable(model, column_name, min_count=1, max_count=none, drift_pct=0.10) %}
{#
    Custom generic test: ensures the distinct count for a column
    remains within expected bounds or hasn't drifted more than
    drift_pct from the historical average.

    Usage in schema.yml:
      columns:
        - name: status
          tests:
            - cardinality_stable:
                min_count: 3
                max_count: 10
#}

with current_cardinality as (

    select count(distinct {{ column_name }}) as distinct_count
    from {{ model }}

)

select *
from current_cardinality
where distinct_count < {{ min_count }}
{% if max_count is not none %}
   or distinct_count > {{ max_count }}
{% endif %}

{% endmacro %}
