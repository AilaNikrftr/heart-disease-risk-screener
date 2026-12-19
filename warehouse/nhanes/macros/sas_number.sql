{#
  SAS XPORT files can't store an exact 0.0 in some fields, so pandas and
  DuckDB read them back as 5.397605e-79. Snap those values to a real 0.
#}
{% macro sas_number(column) -%}
    case when abs({{ column }}) < 1e-70 then 0.0 else {{ column }} end
{%- endmacro %}

{# NHANES yes/no questionnaire code: 1 yes, 2 no, 7 refused, 9 don't know. #}
{% macro yes_no(column) -%}
    case {{ column }} when 1 then 1 when 2 then 0 end
{%- endmacro %}
