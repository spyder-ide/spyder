; Highlights for Python. A later pattern wins over an earlier one that
; captures the same node, and a nested node wins over its ancestors.

["(" ")" "[" "]" "{" "}" "," "." ":" ";"] @punctuation

; ---- Names by convention
((identifier) @type
 (#match? @type "^_*[A-Z][A-Za-z0-9_]*[a-z][A-Za-z0-9_]*$"))

((identifier) @constant
 (#match? @constant "^_*[A-Z][A-Z0-9_]*$"))

((identifier) @builtin
 (#any-of? @builtin
  "ArithmeticError" "AssertionError" "AttributeError" "BaseException"
  "BaseExceptionGroup" "BlockingIOError" "BrokenPipeError" "BufferError"
  "BytesWarning" "ChildProcessError" "ConnectionAbortedError"
  "ConnectionError" "ConnectionRefusedError" "ConnectionResetError"
  "DeprecationWarning" "EOFError" "EncodingWarning" "EnvironmentError"
  "Exception" "ExceptionGroup" "FileExistsError" "FileNotFoundError"
  "FloatingPointError" "FutureWarning" "GeneratorExit" "IOError"
  "ImportError" "ImportWarning" "IndentationError" "IndexError"
  "InterruptedError" "IsADirectoryError" "KeyError" "KeyboardInterrupt"
  "LookupError" "MemoryError" "ModuleNotFoundError" "NameError"
  "NotADirectoryError" "NotImplemented" "NotImplementedError" "OSError"
  "OverflowError" "PendingDeprecationWarning" "PermissionError"
  "ProcessLookupError" "RecursionError" "ReferenceError" "ResourceWarning"
  "RuntimeError" "RuntimeWarning" "StopAsyncIteration" "StopIteration"
  "SyntaxError" "SyntaxWarning" "SystemError" "SystemExit" "TabError"
  "TimeoutError" "TypeError" "UnboundLocalError" "UnicodeDecodeError"
  "UnicodeEncodeError" "UnicodeError" "UnicodeTranslateError"
  "UnicodeWarning" "UserWarning" "ValueError" "Warning" "ZeroDivisionError"
  "__build_class__" "__debug__" "__doc__" "__import__" "__loader__"
  "__name__" "__package__" "__spec__" "abs" "aiter" "all" "anext" "any"
  "ascii" "bin" "bool" "breakpoint" "bytearray" "bytes" "callable" "chr"
  "classmethod" "compile" "complex" "copyright" "credits" "delattr" "dict"
  "dir" "divmod" "enumerate" "eval" "exec" "exit" "filter" "float" "format"
  "frozenset" "getattr" "globals" "hasattr" "hash" "help" "hex" "id" "input"
  "int" "isinstance" "issubclass" "iter" "len" "license" "list" "locals"
  "map" "max" "memoryview" "min" "next" "object" "oct" "open" "ord" "pow"
  "print" "property" "quit" "range" "repr" "reversed" "round" "set"
  "setattr" "slice" "sorted" "staticmethod" "str" "sum" "super" "tuple"
  "type" "vars" "zip"))

((identifier) @instance
 (#any-of? @instance "self" "cls"))

; ---- Attributes and calls
(attribute attribute: (identifier) @property)

((attribute attribute: (identifier) @constant)
 (#match? @constant "^_*[A-Z][A-Z0-9_]*$"))

(call function: (identifier) @function)
(call function: (attribute attribute: (identifier) @function))

((call function: (identifier) @type)
 (#match? @type "^_*[A-Z][A-Za-z0-9_]*[a-z][A-Za-z0-9_]*$"))

((call function: (attribute attribute: (identifier) @type))
 (#match? @type "^_*[A-Z][A-Za-z0-9_]*[a-z][A-Za-z0-9_]*$"))

((call function: (identifier) @builtin)
 (#any-of? @builtin
  "__import__" "abs" "aiter" "all" "anext" "any" "ascii" "bin" "bool"
  "breakpoint" "bytearray" "bytes" "callable" "chr" "classmethod" "compile"
  "complex" "delattr" "dict" "dir" "divmod" "enumerate" "eval" "exec"
  "filter" "float" "format" "frozenset" "getattr" "globals" "hasattr" "hash"
  "help" "hex" "id" "input" "int" "isinstance" "issubclass" "iter" "len"
  "list" "locals" "map" "max" "memoryview" "min" "next" "object" "oct"
  "open" "ord" "pow" "print" "property" "range" "repr" "reversed" "round"
  "set" "setattr" "slice" "sorted" "staticmethod" "str" "sum" "super"
  "tuple" "type" "vars" "zip"))

; ---- Types
(type (identifier) @type)
(type (generic_type (identifier) @type))
(class_definition
  superclasses: (argument_list (identifier) @type))

((type (identifier) @builtin)
 (#any-of? @builtin
  "bool" "bytearray" "bytes" "complex" "dict" "float" "frozenset" "int"
  "list" "memoryview" "object" "range" "set" "slice" "str" "tuple" "type"))

; ---- Parameters and arguments
(parameters (identifier) @parameter)
(parameters (default_parameter name: (identifier) @parameter))
(parameters (typed_parameter . (identifier) @parameter))
(parameters (typed_default_parameter name: (identifier) @parameter))
(parameters (list_splat_pattern (identifier) @parameter))
(parameters (dictionary_splat_pattern (identifier) @parameter))
(parameters (typed_parameter (list_splat_pattern (identifier) @parameter)))
(parameters
  (typed_parameter (dictionary_splat_pattern (identifier) @parameter)))
(lambda_parameters (identifier) @parameter)
(lambda_parameters (default_parameter name: (identifier) @parameter))
(lambda_parameters (list_splat_pattern (identifier) @parameter))
(lambda_parameters (dictionary_splat_pattern (identifier) @parameter))
(keyword_argument name: (identifier) @parameter)

((parameters (identifier) @instance)
 (#any-of? @instance "self" "cls"))

; ---- Imports
(import_statement name: (dotted_name (identifier) @namespace))
(import_statement
  name: (aliased_import name: (dotted_name (identifier) @namespace)))
(import_statement
  name: (aliased_import alias: (identifier) @namespace))
(import_from_statement module_name: (dotted_name (identifier) @namespace))
(import_from_statement
  module_name: (relative_import (dotted_name (identifier) @namespace)))

; ---- Definitions
(function_definition name: (identifier) @definition)
(class_definition name: (identifier) @definition)

; ---- Decorators
(decorator) @decorator
(decorator (identifier) @decorator)
(decorator (attribute attribute: (identifier) @decorator))
(decorator (call function: (identifier) @decorator))
(decorator
  (call function: (attribute attribute: (identifier) @decorator)))

; ---- Literals
[(true) (false) (none) (ellipsis)] @constant
[(integer) (float)] @number
(comment) @comment
[(string) (docstring)] @string
(escape_sequence) @escape
(interpolation) @embedded
(interpolation ["{" "}"] @escape)
(type_conversion) @escape

; ---- Keywords and operators
[
  "and" "as" "assert" "async" "await" "break" "case" "class" "continue"
  "def" "del" "elif" "else" "except" "except*" "exec" "finally" "for" "from"
  "global" "if" "import" "in" "is" "is not" "lambda" "lazy" "match"
  "nonlocal" "not" "not in" "or" "pass" "print" "raise" "return" "try"
  "type" "while" "with" "yield"
] @keyword

[
  "-" "-=" "!=" "*" "**" "**=" "*=" "/" "//" "//=" "/=" "&" "&=" "%" "%="
  "^" "^=" "+" "->" "+=" "<" "<<" "<<=" "<=" "<>" "=" ":=" "==" ">" ">="
  ">>" ">>=" "|" "|=" "~" "@" "@="
] @operator

; The "@" of a decorator is not the matrix multiplication operator.
(decorator "@" @decorator)
