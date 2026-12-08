; Highlights for free-form Fortran.

["(" ")" "," "::" ":"] @punctuation

(call_expression . (identifier) @function)
(subroutine_call subroutine: (identifier) @function)
(keyword_argument name: (identifier) @parameter)
(parameters (identifier) @parameter)

(program_statement (name) @definition)
(module_statement (name) @definition)
(subroutine_statement name: (name) @definition)
(function_statement name: (name) @definition)
(end_program_statement (name) @definition)
(end_module_statement (name) @definition)
(end_subroutine_statement (name) @definition)
(end_function_statement (name) @definition)

(module_name) @namespace
(intrinsic_type) @builtin
(type_name) @type
(type_qualifier) @keyword
(derived_type_member_expression (type_member) @property)

(number_literal) @number
(string_literal) @string
[(boolean_literal) (null_literal) (nil_literal) (none)] @constant
(comment) @comment

[
  "abstract" "all" "allocatable" "allocate" "assign" "assignment"
  "associate" "asynchronous" "attributes" "automatic" "backspace" "bind"
  "block" "blockdata" "byte" "call" "case" "change" "character" "class"
  "classis" "classof" "close" "codimension" "common" "complex" "concurrent"
  "constant" "contains" "contiguous" "continue" "critical" "cycle" "data"
  "deallocate" "default" "deferred" "defined" "device" "dimension" "do"
  "double" "doublecomplex" "doubleprecision" "elemental" "else" "elseif"
  "elsewhere" "endassociate" "endblock" "endblockdata" "endcritical" "enddo"
  "endenum" "endenumeration" "endfile" "endforall" "endfunction" "endif"
  "endinterface" "endmodule" "endprocedure" "endprogram" "endselect"
  "endsubmodule" "endsubroutine" "endteam" "endtype" "endwhere" "entry"
  "enum" "enumeration" "enumerator" "equivalence" "error" "event" "exit"
  "extends" "external" "fail" "family" "final" "flush" "fmt" "forall" "form"
  "format" "formatted" "function" "generic" "global" "go" "goto"
  "grid_global" "host" "if" "image" "images" "implicit" "import" "impure"
  "in" "include" "initial" "inout" "inquire" "integer" "intent" "interface"
  "intrinsic" "is" "kind" "len" "local" "local_init" "lock" "logical"
  "managed" "memory" "module" "namelist" "non_intrinsic" "non_overridable"
  "non_recursive" "none" "nopass" "notify" "null" "nullify" "only" "open"
  "operator" "optional" "out" "parameter" "pass" "pause" "pinned" "pointer"
  "post" "precision" "print" "private" "procedure" "program" "property"
  "protected" "public" "pure" "quiet" "rank" "read" "real" "recursive"
  "reduce" "result" "return" "rewind" "save" "select" "selectcase"
  "selectrank" "selecttype" "sequence" "shared" "simple" "static" "stop"
  "submodule" "subroutine" "sync" "target" "team" "texture" "then" "to"
  "type" "typeis" "typeof" "unformatted" "unit" "unlock" "use" "value"
  "volatile" "wait" "where" "while" "write" "end"
] @keyword

[
  "=" "==" "/=" "<" "<=" ">" ">=" "+" "-" "*" "**" "/" "//" "=>" "%"
  ".and." ".or." ".not." ".eqv." ".neqv." ".eq." ".ne." ".lt." ".le." ".gt."
  ".ge."
] @operator

[
  (preproc_include) (preproc_def) (preproc_function_def) (preproc_call)
] @magic
