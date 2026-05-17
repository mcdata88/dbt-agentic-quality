{% macro profile_table(relation) %}
{#
    Generates a profiling query for a given relation.
    Returns column-level statistics: null count, distinct count,
    min, max, avg (for numerics).

    Usage:
      dbt run-operation profile_table --args '{"relation": "ref(\"fct_orders\")"}'
#}

{% set columns = adapter.get_columns_in_relation(relation) %}

select
    '{{ relation }}' as profiled_table,
    current_timestamp() as profiled_at,
    count(*) as total_rows,
    {% for col in columns %}
    -- {{ col.name }}
    sum(iff("{{ col.name }}" is null, 1, 0)) as "null_count__{{ col.name }}",
    count(distinct "{{ col.name }}") as "distinct_count__{{ col.name }}",
    {% if col.is_number() %}
    min("{{ col.name }}") as "min__{{ col.name }}",
    max("{{ col.name }}") as "max__{{ col.name }}",
    avg("{{ col.name }}") as "avg__{{ col.name }}",
    stddev("{{ col.name }}") as "stddev__{{ col.name }}",
    {% endif %}
    {% endfor %}
    1 as _dummy  -- trailing comma guard

{% endmacro %}
