{{/*
    fct_orders

    Example fact table demonstrating quality-tested marts model.
    Replace with your actual business logic.
*/}}

with orders as (

    select * from {{ ref('stg_example__orders') }}

),

final as (

    select
        order_id,
        customer_id,
        order_status,
        order_amount,

        -- Quality-monitored metrics
        case
            when order_amount < 0 then 'negative'
            when order_amount = 0 then 'zero'
            when order_amount <= 100 then 'small'
            when order_amount <= 1000 then 'medium'
            else 'large'
        end as order_size_bucket,

        created_at,
        updated_at,
        datediff('day', created_at, updated_at) as days_to_fulfill
    from orders

)

select * from final
