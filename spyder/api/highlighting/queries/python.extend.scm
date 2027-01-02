; A string that is not closed runs to the end of its line, and of the lines
; that a final backslash continues it on. With triple quotes it runs to the
; end of the text.

((ERROR (string_start) @string)
 (#set! extend "line"))

((ERROR (string_start) @string)
 (#match? @string "(\"\"\"|''')$")
 (#set! extend "text"))
