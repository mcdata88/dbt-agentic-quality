{{/*
    stg_example__orders

    Placeholder staging model demonstrating the project's conventions.
    Replace with your actual source staging models.
*/}}

with source as (

    select * from {{ source('example', 'orders') }}

),

renamed as (

    select
        id as order_id,
        customer_id,
        status as order_status,
        amount::number(12, 2) as order_amount,
        created_at::timestamp_ntz as created_at,
        updated_at::timestamp_ntz as updated_at
    from source

)

select * from renamed
