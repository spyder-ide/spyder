; Highlights for TOML.

["[" "]" "[[" "]]" "{" "}" "," "."] @punctuation

[(bare_key) (quoted_key)] @property
(table [(bare_key) (quoted_key) (dotted_key)] @type)
(table (dotted_key [(bare_key) (quoted_key)] @type))
(table_array_element [(bare_key) (quoted_key) (dotted_key)] @type)
(table_array_element (dotted_key [(bare_key) (quoted_key)] @type))

(string) @string
(escape_sequence) @escape
[(integer) (float)] @number
(boolean) @constant
[
  (offset_date_time) (local_date_time) (local_date) (local_time)
] @number
(comment) @comment

"=" @operator
