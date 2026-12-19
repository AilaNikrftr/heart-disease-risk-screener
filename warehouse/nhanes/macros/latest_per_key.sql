{#
  Keep the newest copy of each key from an append-only bronze table.
  Bronze gets a new batch on every load, so a re-delivered file leaves
  duplicates; the latest load wins, and batch id breaks ties.
#}
{% macro latest_per_key(relation, key='seqn') %}
    select * exclude (_row_num)
    from (
        select
            *,
            row_number() over (
                partition by {{ key }}
                order by _loaded_at desc, _batch_id desc
            ) as _row_num
        from {{ relation }}
    )
    where _row_num = 1
{% endmacro %}
